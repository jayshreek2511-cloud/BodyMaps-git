"""Safe, append-only storage helpers for the local P1 stomach pilot."""
from __future__ import annotations

import gzip
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import nibabel as nib
import numpy as np

P1_CORRECTIONS_ROOT = Path(r"D:\PanTS_P1_Corrections")
P1_TARGET_LABEL = 25
MAX_LABELMAP_BYTES = 512 * 1024 * 1024


class CorrectionValidationError(ValueError):
    pass


def decode_gzip_bytes(payload: bytes, expected_size: int, max_size: int = MAX_LABELMAP_BYTES) -> bytes:
    if expected_size <= 0 or expected_size > max_size:
        raise CorrectionValidationError("Invalid or oversized volume dimensions.")
    if not payload.startswith(b"\x1f\x8b"):
        raise CorrectionValidationError("Expected a gzip-compressed label volume.")
    decoder = gzip.GzipFile(fileobj=__import__("io").BytesIO(payload))
    # Read one byte past the expected length to reject both truncation and bombs.
    data = decoder.read(expected_size + 1)
    if len(data) != expected_size:
        raise CorrectionValidationError("Compressed label volume has an invalid decoded size.")
    if decoder.read(1):
        raise CorrectionValidationError("Compressed label volume exceeds its expected size.")
    return data


def decode_baseline_b64(encoded: str | None, shape: tuple[int, int, int]) -> np.ndarray | None:
    if encoded is None:
        return None
    import base64
    if not isinstance(encoded, str) or len(encoded) > (MAX_LABELMAP_BYTES * 4 // 3 + 16):
        raise CorrectionValidationError("Initial segmentation is missing or too large.")
    try:
        compressed = base64.b64decode(encoded, validate=True)
        raw = decode_gzip_bytes(compressed, int(np.prod(shape)))
    except Exception as exc:
        if isinstance(exc, CorrectionValidationError):
            raise
        raise CorrectionValidationError("Initial segmentation is malformed.") from exc
    mask = np.frombuffer(raw, dtype=np.uint8).reshape(shape, order="F")
    if np.any(mask > 1):
        raise CorrectionValidationError("Initial segmentation must be binary.")
    return mask.copy()


def validate_label_geometry(reference_img, dimensions, geometry, atol: float = 1e-4) -> None:
    if not isinstance(dimensions, (list, tuple)) or len(dimensions) != 3:
        raise CorrectionValidationError("Labelmap dimensions are invalid.")
    dims = tuple(int(v) for v in dimensions)
    if any(v <= 0 for v in dims) or dims != tuple(int(v) for v in reference_img.shape[:3]):
        raise CorrectionValidationError("Labelmap dimensions do not match the source grid.")
    if not isinstance(geometry, dict):
        raise CorrectionValidationError("Labelmap geometry metadata is required.")
    try:
        spacing = np.asarray(geometry["spacing"], dtype=np.float64)
        origin = np.asarray(geometry["origin"], dtype=np.float64)
        direction = np.asarray(geometry["direction"], dtype=np.float64)
        geo_dims = tuple(int(v) for v in geometry["dimensions"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CorrectionValidationError("Labelmap geometry metadata is incomplete.") from exc
    if geo_dims != dims or spacing.shape != (3,) or origin.shape != (3,) or direction.shape != (9,):
        raise CorrectionValidationError("Labelmap geometry metadata has invalid dimensions.")
    if not (np.isfinite(spacing).all() and np.isfinite(origin).all() and np.isfinite(direction).all()) or np.any(spacing <= 0):
        raise CorrectionValidationError("Labelmap geometry contains invalid values.")

    # Cornerstone reports LPS coordinates; NIfTI affine maps voxel indices to RAS.
    ras_to_lps = np.diag([-1.0, -1.0, 1.0, 1.0])
    affine_lps = ras_to_lps @ np.asarray(reference_img.affine, dtype=np.float64)
    expected_spacing = np.linalg.norm(affine_lps[:3, :3], axis=0)
    expected_direction = affine_lps[:3, :3] / expected_spacing[np.newaxis, :]
    supplied_direction = direction.reshape((3, 3)).T
    if not np.allclose(spacing, expected_spacing, atol=atol, rtol=0):
        raise CorrectionValidationError("Labelmap voxel spacing does not match the source grid.")
    if not np.allclose(origin, affine_lps[:3, 3], atol=atol, rtol=0):
        raise CorrectionValidationError("Labelmap origin does not match the source grid.")
    if not np.allclose(supplied_direction, expected_direction, atol=atol, rtol=0):
        raise CorrectionValidationError("Labelmap axis directions do not match the source grid.")


def merge_stomach_only(original: np.ndarray, submitted: np.ndarray, target_label: int = P1_TARGET_LABEL) -> np.ndarray:
    original = np.asarray(original)
    submitted = np.asarray(submitted)
    if original.shape != submitted.shape or original.ndim != 3:
        raise CorrectionValidationError("Submitted labelmap shape does not match the source.")
    if not np.isfinite(original).all() or not np.equal(original, np.rint(original)).all():
        raise CorrectionValidationError("Source labelmap contains invalid label values.")
    if not np.isfinite(submitted).all() or not np.equal(submitted, np.rint(submitted)).all():
        raise CorrectionValidationError("Submitted labelmap contains invalid label values.")
    if np.any(submitted < 0) or np.any(submitted > 255):
        raise CorrectionValidationError("Submitted labelmap contains values outside the supported range.")
    changed = original != submitted
    if np.any(changed & ~np.isin(original, (0, target_label))):
        raise CorrectionValidationError("Save would change a neighboring organ label.")
    if np.any(changed & ~np.isin(submitted, (0, target_label))):
        raise CorrectionValidationError("Save contains an unexpected label change.")
    return submitted.astype(np.uint8, copy=True)


def _resolved(path: Path) -> Path:
    return Path(os.path.realpath(os.fspath(path)))


def _is_within(path: Path, parent: Path) -> bool:
    try:
        return os.path.commonpath([str(path).casefold(), str(parent).casefold()]) == str(parent).casefold()
    except ValueError:
        return False


def nifti_gzip_bytes(data: np.ndarray, reference_img) -> bytes:
    """Encode a uint8 mask on the reference NIfTI grid for the viewer response."""
    array = np.asarray(data)
    if array.ndim != 3 or tuple(array.shape) != tuple(reference_img.shape[:3]):
        raise CorrectionValidationError("Mask dimensions do not match the reference grid.")
    header = reference_img.header.copy()
    header.set_data_dtype(np.uint8)
    image = nib.Nifti1Image(array.astype(np.uint8, copy=False), reference_img.affine, header)
    image.header.set_data_dtype(np.uint8)
    return gzip.compress(image.to_bytes(), compresslevel=1)


def save_correction_copy(case_id: str, data: np.ndarray, reference_img, output_root: Path = P1_CORRECTIONS_ROOT, protected_roots=()) -> Path:
    if not re.fullmatch(r"\d{1,8}", str(case_id)):
        raise CorrectionValidationError("Case id must be numeric.")
    root = Path(output_root)
    if root.exists() and (root.is_symlink() or (hasattr(root, "is_junction") and root.is_junction())):
        raise CorrectionValidationError("Correction output root must not be a symlink or junction.")
    root_resolved = _resolved(root)
    expected_root = Path(os.path.abspath(root))
    if root.exists() and str(root_resolved).casefold() != str(expected_root).casefold():
        raise CorrectionValidationError("Correction output root resolves through a redirection.")
    for protected in protected_roots:
        if not protected:
            continue
        protected_resolved = _resolved(Path(protected))
        if (_is_within(root_resolved, protected_resolved)
                or _is_within(protected_resolved, root_resolved)):
            raise CorrectionValidationError("Correction output root overlaps a protected source-data root.")
    if tuple(data.shape) != tuple(reference_img.shape[:3]):
        raise CorrectionValidationError("Correction shape does not match source geometry.")
    root.mkdir(parents=True, exist_ok=True)
    if (root.is_symlink() or (hasattr(root, "is_junction") and root.is_junction())
            or str(_resolved(root)).casefold() != str(Path(os.path.abspath(root))).casefold()):
        raise CorrectionValidationError("Correction output root was redirected during creation.")

    case_dir = root / f"PanTS_{int(case_id):08d}"
    if case_dir.exists() and (case_dir.is_symlink() or (hasattr(case_dir, "is_junction") and case_dir.is_junction())):
        raise CorrectionValidationError("Case output directory must not be a symlink or junction.")
    case_dir.mkdir(parents=True, exist_ok=True)
    if not _is_within(_resolved(case_dir), root_resolved):
        raise CorrectionValidationError("Case output path escapes the correction root.")
    # Exclusive creation plus a random suffix means a save never replaces an older version.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = case_dir / f"combined_labels_p1_{stamp}_{uuid.uuid4().hex}.nii.gz"
    header = reference_img.header.copy()
    header.set_data_dtype(np.uint8)
    image = nib.Nifti1Image(np.asarray(data, dtype=np.uint8), reference_img.affine, header)
    image.header.set_data_dtype(np.uint8)
    payload = gzip.compress(image.to_bytes(), compresslevel=1)
    try:
        with output.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as exc:
        raise CorrectionValidationError("A correction output with this name already exists.") from exc
    return output
