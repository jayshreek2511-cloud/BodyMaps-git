from __future__ import annotations
import csv
import math
import sys
import time
from pathlib import Path

import nibabel as nib
import numpy as np
import scipy.ndimage as ndi
import torch

ROOT = Path(r"D:\PanTS_data")
KEY_CSV = ROOT / "blind_block1001_2000" / "sample_KEY.csv"
CT_DIR = ROOT / "blind_block1001_2000" / "ct"
LABEL_DIR = ROOT / "labels"
OUT = ROOT / "segae_30_case_results_float32.csv"
WRAPPER_DIR = Path(r"C:\Users\PC-019\Desktop\BodyMaps-git\annotation_qa")
CHECKPOINT = ROOT / "segae_weights" / "best_model.pth"
EMBEDDING = ROOT / "segae_repo" / "label_embedding.pkl"
COLON_PAIRS = {
    "B007": "PanTS_00001847", "B009": "PanTS_00001476",
    "B011": "PanTS_00001113", "B018": "PanTS_00001495",
    "B020": "PanTS_00001372", "B021": "PanTS_00001215",
    "B022": "PanTS_00001212", "B023": "PanTS_00001468",
    "B025": "PanTS_00001480", "B026": "PanTS_00001830",
    "B030": "PanTS_00001119", "B032": "PanTS_00001568",
    "B035": "PanTS_00001131", "B036": "PanTS_00001991",
    "B039": "PanTS_00001276", "B041": "PanTS_00001610",
    "B044": "PanTS_00001358", "B045": "PanTS_00001010",
    "B049": "PanTS_00001283", "B050": "PanTS_00001524",
}
FIELDS = [
    "case_id", "organ", "original_score", "shift_15mm_score",
    "top_25pct_z_removed_score", "dilated_5mm_score",
    "seconds_original", "seconds_shift_15mm",
    "seconds_top_25pct_z_removed", "seconds_dilated_5mm",
    "seconds_per_mask", "peak_gpu_memory_mb",
]

def verify_cases():
    with KEY_CSV.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    by_blind = {r["blind_id"]: r for r in rows}
    if len(by_blind) != len(rows):
        raise RuntimeError("Duplicate blind_id in sample_KEY.csv")
    for blind, case in COLON_PAIRS.items():
        row = by_blind.get(blind)
        if row is None or row["case_id"] != case:
            raise RuntimeError(f"Colon mapping mismatch for {blind}: expected {case}, got {None if row is None else row['case_id']}")
    stomach_rows = [r for r in rows if r.get("organ", "").strip().lower() == "stomach"]
    if len(stomach_rows) != 10:
        raise RuntimeError(f"Expected exactly 10 stomach rows, found {len(stomach_rows)}")
    items = [(b, c, "colon") for b, c in COLON_PAIRS.items()]
    items += [(r["blind_id"], r["case_id"], "stomach") for r in stomach_rows]
    if len(items) != 30 or len({case for _, case, _ in items}) != 30:
        raise RuntimeError("Expected 30 unique case-organ inputs")
    for blind, case, organ in items:
        ct = CT_DIR / f"{blind}.nii.gz"
        mask = LABEL_DIR / case / "segmentations" / f"{organ}.nii.gz"
        if not ct.is_file() or not mask.is_file():
            raise FileNotFoundError(f"Missing input for {case} {organ}: CT={ct.is_file()}, mask={mask.is_file()}")
        ci = nib.as_closest_canonical(nib.load(str(ct)))
        mi = nib.as_closest_canonical(nib.load(str(mask)))
        if ci.shape != mi.shape or not np.allclose(ci.affine, mi.affine, rtol=0, atol=1e-4):
            raise RuntimeError(f"Geometry mismatch for {case} {organ}: CT {ci.shape}, mask {mi.shape}")
    return items

def arrays_for(blind, case, organ):
    ct_img = nib.as_closest_canonical(nib.load(str(CT_DIR / f"{blind}.nii.gz")))
    mask_img = nib.as_closest_canonical(nib.load(str(LABEL_DIR / case / "segmentations" / f"{organ}.nii.gz")))
    if ct_img.shape != mask_img.shape or not np.allclose(ct_img.affine, mask_img.affine, rtol=0, atol=1e-4):
        raise RuntimeError(f"Geometry mismatch for {case} {organ}")
    ct_xyz = ct_img.get_fdata(dtype=np.float32)
    # Explicit float32 binary mask conversion before model preprocessing.
    mask_xyz = (mask_img.get_fdata(dtype=np.float32) > 0).astype(np.float32)
    spacing_xyz = nib.affines.voxel_sizes(ct_img.affine)
    return np.transpose(ct_xyz, (2, 1, 0)), np.transpose(mask_xyz, (2, 1, 0)), spacing_xyz[::-1]

def variants(mask, spacing_zyx):
    base = mask.astype(np.float32, copy=False)
    occupied = np.flatnonzero(np.any(base > 0, axis=(1, 2)))
    if occupied.size == 0:
        raise ValueError("Empty mask")
    # Fixed 15 mm translation along RAS X (the last axis in [Z,Y,X]).
    shifted = ndi.shift(base, shift=(0.0, 0.0, 15.0 / float(spacing_zyx[2])),
                        order=0, mode="constant", cval=0.0, prefilter=False).astype(np.float32)
    # Remove the superior-most quarter of the occupied axial slice extent.
    z0, z1 = int(occupied[0]), int(occupied[-1]) + 1
    cut = z0 + int(math.ceil(0.75 * (z1 - z0)))
    top_removed = base.copy()
    top_removed[cut:, :, :] = 0.0
    # Physical 5 mm Euclidean dilation with spacing in the array's ZYX order.
    dilated = (ndi.distance_transform_edt(~(base > 0), sampling=spacing_zyx) <= 5.0).astype(np.float32)
    return [base, shifted, top_removed, dilated]

def batch_scores(wrapper, ct, masks, organ):
    # Same slice selection, mask-bounded crop, HU transform, and resize as wrapper.predict_dice;
    # batch only changes execution grouping, not each slice's inputs or score.
    patches, owners = [], []
    for owner, mask in enumerate(masks):
        indices = wrapper.sample_mask_slices(mask)
        if not indices.size:
            raise ValueError("Empty mask variant")
        for z in indices:
            ct_crop, mask_crop = wrapper._crop_pair(ct[z], mask[z] > 0)
            hu = (np.clip(ct_crop, -200.0, 200.0) + 200.0) / 400.0
            ct_tensor = wrapper.ct_transform(hu.astype(np.float32)).unsqueeze(0)
            mask_tensor = wrapper.mask_transform(mask_crop.astype(np.float32)).unsqueeze(0)
            patches.append(torch.cat((ct_tensor, mask_tensor), dim=1)[0])
            owners.append(owner)
    device = wrapper.device
    embedding = wrapper.embeddings[wrapper.ORGAN_IDS[organ]].reshape(1, 512).to(device)
    values = [[] for _ in masks]
    with torch.inference_mode():
        for start in range(0, len(patches), 4):
            batch = torch.stack(patches[start:start + 4]).to(device)
            emb = embedding.expand(batch.shape[0], -1)
            pred = wrapper.model(batch, emb).reshape(-1).detach().cpu().numpy()
            for owner, value in zip(owners[start:start + 4], pred):
                values[owner].append(float(value))
    return [float(np.clip(np.mean(group), 0.0, 1.0)) for group in values]

def main():
    items = verify_cases()
    sys.path.insert(0, str(WRAPPER_DIR))
    from segae_wrapper import SegAEWrapper, sample_mask_slices, ORGAN_IDS
    print(f"verified_inputs={len(items)}; torch={torch.__version__}; cuda={torch.cuda.is_available()}")
    wrapper = SegAEWrapper(CHECKPOINT, EMBEDDING)
    wrapper.sample_mask_slices = sample_mask_slices
    wrapper.ORGAN_IDS = ORGAN_IDS
    print(f"device={wrapper.device}; checkpoint_missing_keys={len(wrapper.missing_keys)}; unexpected_keys={len(wrapper.unexpected_keys)}")
    done = set()
    if OUT.exists():
        with OUT.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != FIELDS:
                raise RuntimeError("Existing new-output CSV has an unexpected header; refusing to append")
            for row in reader:
                key = (row["case_id"], row["organ"])
                if key in done:
                    raise RuntimeError(f"Duplicate existing result row: {key}")
                done.add(key)
        expected = {(case, organ) for _, case, organ in items}
        if not done <= expected:
            raise RuntimeError("Existing new-output CSV contains rows outside the requested 30")
    mode = "a" if OUT.exists() else "x"
    with OUT.open(mode, newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if mode == "x":
            writer.writeheader()
            f.flush()
        n_done = len(done)
        for blind, case, organ in items:
            if (case, organ) in done:
                print(f"resume: already complete {case} {organ}", flush=True)
                continue
            t0 = time.perf_counter()
            ct, mask, spacing = arrays_for(blind, case, organ)
            masks = variants(mask, spacing)
            if torch.cuda.is_available():
                torch.cuda.reset_peak_memory_stats()
            scores = batch_scores(wrapper, ct, masks, organ)
            elapsed = time.perf_counter() - t0
            peak = torch.cuda.max_memory_allocated() / (1024 ** 2) if torch.cuda.is_available() else 0.0
            row = {
                "case_id": case, "organ": organ,
                "original_score": scores[0], "shift_15mm_score": scores[1],
                "top_25pct_z_removed_score": scores[2], "dilated_5mm_score": scores[3],
                "seconds_original": "", "seconds_shift_15mm": "",
                "seconds_top_25pct_z_removed": "", "seconds_dilated_5mm": "",
                "seconds_per_mask": elapsed, "peak_gpu_memory_mb": peak,
            }
            writer.writerow(row)
            f.flush()
            n_done += 1
            print(f"{n_done}/30 {case} {organ}: original={scores[0]:.6f}, shift15={scores[1]:.6f}, top25removed={scores[2]:.6f}, dilate5={scores[3]:.6f}, seconds={elapsed:.2f}, peak_gpu_MB={peak:.1f}", flush=True)
    print(f"results_csv={OUT}")
    print("Scores are descriptive SegAE outputs, not ground truth.")

if __name__ == "__main__":
    main()

