"""Minimal SegAE wrapper for one CT volume and one binary organ mask.

Slice recipe copied from the repository's segae.py and dataset.py:
select occupied axial z slices; when there are more than 10, select indices
int(n / 10 * i), i=0..9; crop each slice to the mask bounding box with the
repository's effective 20-pixel margin (min_margin=10, then +10), expand the
crop to a square and clip it to image bounds; clip CT to [-200, 200] HU,
resize CT and mask to 256x256, then average the per-slice scalar estimates.
CT normalization is mean=0.5/std=0.25 after mapping the clipped HU window to
[0, 1]; mask normalization is mean=0.5/std=0.5. Spacing is accepted for API
compatibility but does not alter slice choice or preprocessing in the source.
NIfTI inputs are canonicalized to RAS, grid-checked, then transposed to [Z,Y,X].
"""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import io
import math
import pickle
import time
from typing import Mapping

import nibabel as nib
import numpy as np
import torch
from torch import nn
from torchvision import models, transforms

ORGAN_IDS = {"stomach": 7, "colon": 10}
DEFAULT_CHECKPOINT = Path(r"D:\PanTS_data\segae_weights\best_model.pth")
DEFAULT_EMBEDDING = Path(r"D:\PanTS_data\segae_repo\label_embedding.pkl")


class SegAE(nn.Module):
    """SegAE assessment architecture copied minimally from model.py."""
    def __init__(self):
        super().__init__()
        self.net = models.resnet50(weights=None)
        self.conv1 = nn.Conv2d(2, 64, kernel_size=7, stride=2, padding=3)
        self.bn1 = nn.BatchNorm2d(64)
        self.relu = nn.ReLU(inplace=True)
        self.maxpool = nn.MaxPool2d(kernel_size=3, stride=2, padding=1)
        self.fc1 = nn.Linear(2048, 50)
        self.fc2 = nn.Linear(50, 1)
        self.attention1 = nn.Linear(2560, 2048)
        self.attention2 = nn.Linear(2560, 50)
        self.avgpool = nn.AdaptiveAvgPool2d((1, 1))

    def forward(self, x: torch.Tensor, embedding: torch.Tensor) -> torch.Tensor:
        x = self.conv1(x)
        x = self.bn1(x)
        x = self.relu(x)
        x = self.maxpool(x)
        x = self.net.layer1(x)
        x = self.net.layer2(x)
        x = self.net.layer3(x)
        x = self.net.layer4(x)
        x = self.avgpool(x)
        x = torch.flatten(x, 1)
        att1 = self.attention1(torch.cat((x, embedding), dim=1))
        att2 = self.attention2(torch.cat((x, embedding), dim=1))
        x = self.fc1(att1 * x)
        return self.fc2(att2 * x)


def sample_mask_slices(mask_array: np.ndarray) -> np.ndarray:
    """Return occupied axial z indices using the source's <=10 sampling rule."""
    mask = np.asarray(mask_array)
    if mask.ndim != 3:
        raise ValueError(f"mask_array must be 3D [Z,Y,X], got shape {mask.shape}")
    occupied = np.flatnonzero(np.any(mask > 0, axis=(1, 2)))
    if occupied.size > 10:
        occupied = np.asarray([occupied[int(len(occupied) / 10 * i)] for i in range(10)])
    return occupied.astype(np.int64, copy=False)


def _check_arrays(ct_array: np.ndarray, mask_array: np.ndarray, organ: str):
    if organ not in ORGAN_IDS:
        raise ValueError(f"organ must be one of {tuple(ORGAN_IDS)}, got {organ!r}")
    ct = np.asarray(ct_array)
    mask = np.asarray(mask_array)
    if ct.ndim != 3 or mask.ndim != 3:
        raise ValueError(f"CT and mask must both be 3D [Z,Y,X]; got {ct.shape} and {mask.shape}")
    if ct.shape != mask.shape:
        raise ValueError(f"CT/mask shape mismatch: {ct.shape} vs {mask.shape}")
    if not np.issubdtype(ct.dtype, np.number):
        raise ValueError(f"CT must be numeric, got dtype {ct.dtype}")
    return ct.astype(np.float32, copy=False), mask > 0


def _crop_pair(ct_slice: np.ndarray, mask_slice: np.ndarray, min_margin: int = 10):
    rows = np.any(mask_slice, axis=1)
    cols = np.any(mask_slice, axis=0)
    rmin, rmax = np.where(rows)[0][[0, -1]]
    cmin, cmax = np.where(cols)[0][[0, -1]]
    r_margin = min_margin + 10
    c_margin = min_margin + 10
    rmin = max(int(rmin) - r_margin, 0)
    rmax = min(int(rmax) + r_margin, mask_slice.shape[0])
    cmin = max(int(cmin) - c_margin, 0)
    cmax = min(int(cmax) + c_margin, mask_slice.shape[1])
    rlen, clen = rmax - rmin, cmax - cmin
    if rlen > clen:
        diff = rlen - clen
        cmin = max(cmin - diff // 2, 0)
        cmax = min(cmax + diff // 2, mask_slice.shape[1])
    elif clen > rlen:
        diff = clen - rlen
        rmin = max(rmin - diff // 2, 0)
        rmax = min(rmax + diff // 2, mask_slice.shape[0])
    return ct_slice[rmin:rmax, cmin:cmax], mask_slice[rmin:rmax, cmin:cmax]


def _safe_embedding_load(path: Path) -> Mapping:
    try:
        obj = torch.load(path, map_location="cpu", weights_only=True)
        print("embedding_load_mode=torch.load(weights_only=True)")
    except Exception as first_error:
        class RestrictedUnpickler(pickle.Unpickler):
            def find_class(self, module, name):
                if (module, name) == ("collections", "OrderedDict"):
                    return OrderedDict
                if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
                    return torch._utils._rebuild_tensor_v2
                if (module, name) == ("torch._utils", "_rebuild_tensor"):
                    return torch._utils._rebuild_tensor
                if (module, name) == ("torch.storage", "_load_from_bytes"):
                    # Embedded storage is itself loaded only through weights_only=True.
                    def safe_storage_load(data):
                        return torch.load(io.BytesIO(data), map_location="cpu", weights_only=True)
                    return safe_storage_load
                raise pickle.UnpicklingError(f"blocked global {module}.{name}")

            def persistent_load(self, pid):
                raise pickle.UnpicklingError("persistent IDs are not allowed")

        try:
            with path.open("rb") as stream:
                obj = RestrictedUnpickler(stream).load()
            print("embedding_load_mode=restricted_unpickler; allowed OrderedDict and torch tensor rebuild/storage loaders")
        except Exception as exc:
            raise RuntimeError(f"Could not load embeddings safely; weights_only error: {first_error}; restricted error: {exc}") from exc
    if not isinstance(obj, Mapping):
        raise TypeError(f"embedding file must contain a mapping, got {type(obj).__name__}")
    for key, value in obj.items():
        if not isinstance(value, torch.Tensor) or value.numel() != 512:
            raise ValueError(f"invalid embedding entry {key!r}: expected 512-element tensor")
    return obj


class SegAEWrapper:
    def __init__(self, checkpoint_path=DEFAULT_CHECKPOINT, embedding_path=DEFAULT_EMBEDDING, device=None):
        self.checkpoint_path = Path(checkpoint_path)
        self.embedding_path = Path(embedding_path)
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        state = torch.load(self.checkpoint_path, map_location="cpu", weights_only=True)
        if isinstance(state, Mapping):
            for key in ("state_dict", "model_state_dict", "model"):
                if key in state and isinstance(state[key], Mapping):
                    state = state[key]
                    break
        if not isinstance(state, Mapping):
            raise TypeError(f"checkpoint must be a state-dict mapping, got {type(state).__name__}")
        self.model = SegAE()
        incompatible = self.model.load_state_dict(state, strict=False)
        self.missing_keys = list(incompatible.missing_keys)
        self.unexpected_keys = list(incompatible.unexpected_keys)
        print(f"checkpoint_key_match: missing={len(self.missing_keys)} unexpected={len(self.unexpected_keys)}")
        if self.missing_keys or self.unexpected_keys:
            raise RuntimeError(f"checkpoint key mismatch; missing={self.missing_keys}; unexpected={self.unexpected_keys}")
        self.model.to(self.device).eval()
        self.embeddings = _safe_embedding_load(self.embedding_path)
        self.ct_transform = transforms.Compose([
            transforms.ToPILImage(),
            transforms.Resize((256, 256)),
            transforms.ToTensor(),
            transforms.Normalize(mean=[0.5], std=[0.25]),
        ])
        self.mask_transform = transforms.Compose([
            transforms.ToPILImage(),
            transforms.Resize((256, 256)),
            transforms.ToTensor(),
            transforms.Normalize(mean=[0.5], std=[0.5]),
        ])

    def predict_dice(self, ct_array, mask_array, organ, spacing=None) -> float:
        ct, mask = _check_arrays(ct_array, mask_array, organ)
        slice_indices = sample_mask_slices(mask)
        if not slice_indices.size:
            return float("nan")
        class_id = ORGAN_IDS[organ]
        if class_id not in self.embeddings:
            raise KeyError(f"embedding class ID {class_id} is missing")
        embedding = self.embeddings[class_id].reshape(1, 512).to(self.device)
        scores = []
        with torch.inference_mode():
            for z in slice_indices:
                ct_crop, mask_crop = _crop_pair(ct[z], mask[z])
                hu_windowed = (np.clip(ct_crop, -200.0, 200.0) + 200.0) / 400.0
                ct_tensor = self.ct_transform(hu_windowed.astype(np.float32)).unsqueeze(0)
                mask_tensor = self.mask_transform(mask_crop.astype(np.float32)).unsqueeze(0)
                batch = torch.cat((ct_tensor, mask_tensor), dim=1).to(self.device)
                pred = self.model(batch, embedding)
                scores.append(float(pred.reshape(-1)[0].item()))
        return float(np.clip(np.mean(scores), 0.0, 1.0))


def predict_dice(ct_array, mask_array, organ, spacing=None) -> float:
    """Convenience API; empty masks return NaN before loading checkpoint files."""
    ct, mask = _check_arrays(ct_array, mask_array, organ)
    if not np.any(mask):
        return float("nan")
    global _DEFAULT_WRAPPER
    if _DEFAULT_WRAPPER is None:
        _DEFAULT_WRAPPER = SegAEWrapper()
    return _DEFAULT_WRAPPER.predict_dice(ct, mask, organ, spacing=spacing)


_DEFAULT_WRAPPER = None


def predict_dice_nifti(ct_path, mask_path, organ, wrapper=None) -> float:
    """Load aligned NIfTI CT/mask, canonicalize to RAS, then assess the mask."""
    ct_img = nib.as_closest_canonical(nib.load(str(ct_path)))
    mask_img = nib.as_closest_canonical(nib.load(str(mask_path)))
    ct_aff = np.asarray(ct_img.affine, dtype=np.float64)
    mask_aff = np.asarray(mask_img.affine, dtype=np.float64)
    if ct_img.shape != mask_img.shape or not np.allclose(ct_aff, mask_aff, rtol=0, atol=1e-4):
        raise ValueError(f"NIfTI geometry mismatch: CT {ct_img.shape}, mask {mask_img.shape}")
    ct_xyz = ct_img.get_fdata(dtype=np.float32)
    mask_xyz = np.asanyarray(mask_img.dataobj)
    spacing_xyz = nib.affines.voxel_sizes(ct_aff)
    ct_zyx = np.transpose(ct_xyz, (2, 1, 0))
    mask_zyx = np.transpose(mask_xyz, (2, 1, 0))
    if wrapper is None:
        return predict_dice(ct_zyx, mask_zyx, organ, spacing=spacing_xyz[::-1])
    return wrapper.predict_dice(ct_zyx, mask_zyx, organ, spacing=spacing_xyz[::-1])
