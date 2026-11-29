"""Read-only display access to the completed four-case nnInteractive pilot."""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import json

import nibabel as nib
import numpy as np

PILOT_ROOT = Path(r"D:\PanTS_P1_AutoCorrections_v16_nninteractive\complete_run")
APPROVED_PAIRS = {
    ("PanTS_00005444", "stomach"),
    ("PanTS_00002532", "colon"),
    ("PanTS_00003091", "colon"),
    ("PanTS_00000950", "stomach"),
}


class RefinementDemoError(ValueError):
    """An unapproved or invalid local refinement asset was requested."""


@dataclass(frozen=True)
class RefinementAssets:
    case_id: str
    organ: str
    images: dict[str, nib.spatialimages.SpatialImage]
    arrays: dict[str, np.ndarray]
    provenance: dict


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=True).relative_to(root.resolve(strict=True))
        return True
    except (OSError, ValueError):
        return False


def resolve_refinement_assets(
    case_id: str,
    organ: str,
    *,
    site_root: str | Path,
    output_root: str | Path = PILOT_ROOT,
) -> RefinementAssets:
    if (case_id, organ) not in APPROVED_PAIRS:
        raise RefinementDemoError("Only the four completed pilot case-organ pairs are available.")
    root = Path(output_root).resolve(strict=True)
    case_root = root / "cases" / f"{case_id}_{organ}"
    mask_root = case_root / "masks"
    source_paths = {
        "ct": Path(site_root) / "image_only" / case_id / "ct.nii.gz",
        "original": mask_root / "original_panTS.nii.gz",
        "candidate": mask_root / "dartseg_candidate.nii.gz",
        "nninteractive": mask_root / "nninteractive_refined.nii.gz",
    }
    provenance_path = case_root / "provenance_and_prompts.json"
    required = {**source_paths, "provenance": provenance_path}
    for name, path in required.items():
        if not path.is_file() or not _inside(path, root if name != "ct" else Path(site_root)):
            raise RefinementDemoError(f"Required {name} asset is missing or outside its approved folder.")
    try:
        provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
        if provenance.get("package") != "nnInteractive" or provenance.get("package_version") != "2.7.0":
            raise RefinementDemoError("Pilot provenance does not identify nnInteractive 2.7.0.")
        images = {name: nib.as_closest_canonical(nib.load(str(path))) for name, path in source_paths.items()}
    except RefinementDemoError:
        raise
    except Exception as error:
        raise RefinementDemoError("A pilot or viewer CT NIfTI could not be read.") from error
    anchor = images["ct"]
    if len(anchor.shape) != 3:
        raise RefinementDemoError("Viewer CT is not a three-dimensional volume.")
    arrays: dict[str, np.ndarray] = {}
    for name in ("original", "candidate", "nninteractive"):
        image = images[name]
        if len(image.shape) != 3 or image.shape != anchor.shape or not np.allclose(image.affine, anchor.affine, atol=1e-4, rtol=0):
            raise RefinementDemoError(f"{name} mask does not match the displayed CT grid after lossless RAS reorientation.")
        values = np.asanyarray(image.dataobj)
        if not np.isfinite(values).all() or not np.isin(values, (0, 1)).all():
            raise RefinementDemoError(f"{name} mask is not finite binary 0/1 data.")
        arrays[name] = values.astype(np.uint8, copy=False)
    recorded = provenance.get("grid", {})
    if recorded.get("shape_ras") != list(anchor.shape) or not np.allclose(
        np.asarray(recorded.get("affine_ras"), dtype=float), anchor.affine, atol=1e-4, rtol=0
    ):
        raise RefinementDemoError("Saved pilot masks do not match their recorded CT geometry.")
    return RefinementAssets(case_id, organ, images, arrays, provenance)


def refinement_info(assets: RefinementAssets, *, base_url: str) -> dict:
    spacing = nib.affines.voxel_sizes(assets.images["ct"].affine)
    voxel_ml = float(np.prod(spacing) / 1000.0)
    ref = assets.arrays["original"].astype(bool)
    candidate = assets.arrays["candidate"].astype(bool)
    refined = assets.arrays["nninteractive"].astype(bool)
    def dice(a, b):
        denom = int(a.sum() + b.sum())
        return (2.0 * int(np.count_nonzero(a & b)) / denom) if denom else None
    mesh = f"{base_url}/mesh"
    return {
        "case_id": assets.case_id,
        "organ": assets.organ,
        "viewer_segment_id": 26 if assets.organ == "stomach" else 6,
        "published_label_id": 25 if assets.organ == "stomach" else 6,
        "display_url": f"{base_url}/candidate.nii",
        "reference_display_url": f"{base_url}/original.nii",
        "nninteractive_display_url": f"{base_url}/nninteractive.nii",
        "candidate_mesh_url": f"{mesh}/candidate.glb",
        "reference_mesh_url": f"{mesh}/original.glb",
        "nninteractive_mesh_url": f"{mesh}/nninteractive.glb",
        "conflict_mesh_url": None,
        "original_voxels": int(ref.sum()),
        "candidate_voxels": int(candidate.sum()),
        "nninteractive_voxels": int(refined.sum()),
        "original_volume_ml": float(ref.sum() * voxel_ml),
        "candidate_volume_ml": float(candidate.sum() * voxel_ml),
        "nninteractive_volume_ml": float(refined.sum() * voxel_ml),
        "dice_agreement": dice(ref, candidate),
        "nninteractive_dice_agreement": dice(ref, refined),
        "qc_status": "REVIEW_REQUIRED — not anatomically validated",
        "conflict_voxels": 0,
        "conflict_label_counts": {},
        "provenance_sha256": "recorded in the pilot provenance file",
        "geometry_status": "CT and all three masks share the same verified RAS grid; no resampling",
    }


def mask_nifti_bytes(assets: RefinementAssets, kind: str) -> bytes:
    if kind not in {"original", "candidate", "nninteractive"}:
        raise RefinementDemoError("Unknown refinement mask layer.")
    reference = assets.images[kind]
    header = reference.header.copy()
    header.set_data_dtype(np.uint8)
    image = nib.Nifti1Image(assets.arrays[kind], reference.affine, header=header)
    image.set_data_dtype(np.uint8)
    return image.to_bytes()


def mesh_glb_bytes(assets: RefinementAssets, kind: str) -> bytes | None:
    if kind not in {"original", "candidate", "nninteractive"}:
        raise RefinementDemoError("Unknown refinement mesh layer.")
    from services.mesh_generation import _build_organ_mesh, compute_global_center, mesh_to_glb_bytes
    union = np.logical_or.reduce([assets.arrays[name] > 0 for name in ("original", "candidate", "nninteractive")]).astype(np.uint8)
    center = compute_global_center(union, assets.images["ct"].affine)
    mesh = _build_organ_mesh(assets.arrays[kind], assets.images["ct"].affine, 1, center)
    return None if mesh is None else mesh_to_glb_bytes(mesh)
