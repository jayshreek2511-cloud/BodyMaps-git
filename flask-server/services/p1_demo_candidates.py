"""Local-only, read-only access to the four Phase 6.9 DartSeg candidates."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import threading
import uuid
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import nibabel as nib
import numpy as np
from nibabel.orientations import axcodes2ornt, io_orientation, ornt_transform, apply_orientation

V13_ROOT = Path(r"D:\PanTS_P1_AutoCorrections_v13").resolve()
V14_ROOT = Path(r"D:\PanTS_P1_AutoCorrections_v14").resolve()
V14_MANIFEST = V14_ROOT / "validation" / "provenance_manifest.csv"
MESH_CACHE = Path(r"D:\PanTS_P1_AutoCorrections_v15\candidate_mesh_cache")
ALLOWED_PAIRS = {
    ("PanTS_00000950", "stomach"),
    ("PanTS_00001802", "stomach"),
    ("PanTS_00003049", "colon"),
    ("PanTS_00001026", "colon"),
}
PUBLISHED_IDS = {"colon": 6, "stomach": 25}
VIEWER_IDS = {"colon": 6, "stomach": 26}
_mesh_lock = threading.Lock()


class DemoCandidateError(ValueError):
    """A requested candidate is not in the verified local allowlist."""


@dataclass(frozen=True)
class DemoAssets:
    case_id: str
    organ: str
    ct_path: Path
    reference_path: Path
    combined_path: Path
    candidate_path: Path
    findings_path: Path
    candidate_sha256: str
    manifest_rows: dict[str, dict[str, str]]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=True).relative_to(root.resolve(strict=True))
        return True
    except (OSError, ValueError):
        return False


def _load_manifest_rows(manifest_path: Path) -> dict[tuple[str, str], dict[str, dict[str, str]]]:
    if not manifest_path.is_file():
        raise DemoCandidateError("The v14 provenance manifest is unavailable.")
    result: dict[tuple[str, str], dict[str, dict[str, str]]] = {}
    with manifest_path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            case_id, organ, role = row.get("case_id", ""), row.get("organ", ""), row.get("role", "")
            if (case_id, organ) in ALLOWED_PAIRS and role in {"ct", "reference", "combined", "clean"}:
                result.setdefault((case_id, organ), {})[role] = row
    return result


def _verified_manifest_asset(row: dict[str, str], *, root: Path | None = None) -> Path:
    path = Path(row.get("path", ""))
    if not path.is_file() or (root is not None and not _inside(path, root)):
        raise DemoCandidateError("A provenance file is missing or outside its approved directory.")
    try:
        expected_bytes = int(row["bytes"])
    except (KeyError, TypeError, ValueError) as error:
        raise DemoCandidateError("A provenance row has an invalid byte count.") from error
    if path.stat().st_size != expected_bytes or _sha256(path) != row.get("sha256"):
        raise DemoCandidateError("A source file no longer matches its v14 provenance checksum.")
    return path.resolve(strict=True)


def resolve_assets(
    case_id: str,
    organ: str,
    pants_root: str | Path,
    *,
    manifest_path: str | Path = V14_MANIFEST,
    candidate_root: str | Path = V13_ROOT,
    review_root: str | Path = V14_ROOT,
) -> DemoAssets:
    if (case_id, organ) not in ALLOWED_PAIRS:
        raise DemoCandidateError("Only the four approved case-organ pairs are available in this local demo.")
    rows = _load_manifest_rows(Path(manifest_path)).get((case_id, organ), {})
    if set(rows) != {"ct", "reference", "combined", "clean"}:
        raise DemoCandidateError("The verified v14 provenance rows are incomplete.")
    expected_sources = {
        "ct": Path(r"D:\PanTS_data\dart_candidate_full_2068_v1") / "ct" / case_id / "ct.nii.gz",
        "reference": Path(r"D:\PanTS_data\labels") / case_id / "segmentations" / f"{organ}.nii.gz",
        "combined": Path(r"D:\PanTS_data\labels") / case_id / "combined_labels.nii.gz",
        "clean": Path(candidate_root) / "dart_fresh" / "postprocessed" / case_id / f"{organ}.nii.gz",
    }
    for role, expected in expected_sources.items():
        if Path(rows[role].get("path", "")).resolve() != expected.resolve():
            raise DemoCandidateError("The v14 manifest file path does not match this demo's fixed source layout.")
    ct_original = _verified_manifest_asset(rows["ct"])
    reference_original = _verified_manifest_asset(rows["reference"])
    combined_original = _verified_manifest_asset(rows["combined"])
    candidate = _verified_manifest_asset(rows["clean"], root=Path(candidate_root))
    root = Path(pants_root)
    site_paths = {
        "ct": root / "image_only" / case_id / "ct.nii.gz",
        "reference": root / "mask_only" / case_id / "segmentations" / f"{organ}.nii.gz",
        "combined": root / "mask_only" / case_id / "combined_labels.nii.gz",
    }
    # The site's exact files must be the same sources recorded by v14; geometry-only matches are insufficient.
    for role, original in (("ct", ct_original), ("reference", reference_original), ("combined", combined_original)):
        site_path = site_paths[role]
        if not site_path.is_file() or site_path.stat().st_size != original.stat().st_size or _sha256(site_path) != rows[role].get("sha256"):
            raise DemoCandidateError(f"The site's {role} file does not match the v14 case provenance.")
    findings = Path(review_root) / "cases" / f"{case_id}_{organ}" / "case_findings.json"
    if not findings.is_file():
        raise DemoCandidateError("The v14 case findings are unavailable.")
    return DemoAssets(case_id, organ, site_paths["ct"], site_paths["reference"], site_paths["combined"], candidate, findings, rows["clean"]["sha256"], rows)


def _load_image(path: Path):
    try:
        return nib.load(str(path))
    except Exception as error:
        raise DemoCandidateError(f"A required NIfTI file cannot be read: {path.name}.") from error


def _canonical_grid(img):
    return nib.as_closest_canonical(img)


def _validate_grid(assets: DemoAssets):
    images = {name: _load_image(path) for name, path in (
        ("ct", assets.ct_path), ("reference", assets.reference_path),
        ("combined", assets.combined_path), ("candidate", assets.candidate_path),
    )}
    canonical = {key: _canonical_grid(value) for key, value in images.items()}
    anchor = canonical["ct"]
    for key in ("reference", "combined", "candidate"):
        other = canonical[key]
        if other.shape[:3] != anchor.shape[:3] or not np.allclose(other.affine, anchor.affine, atol=1e-4, rtol=0):
            raise DemoCandidateError(f"The {key} does not occupy the CT's same physical grid after lossless RAS reorientation.")
    candidate_values = np.asanyarray(canonical["candidate"].dataobj)
    if not np.isfinite(candidate_values).all() or not np.isin(candidate_values, (0, 1)).all():
        raise DemoCandidateError("The candidate mask is not binary 0/1 data.")
    reference_values = np.asanyarray(canonical["reference"].dataobj)
    if not np.isfinite(reference_values).all() or not np.isin(reference_values, (0, 1)).all():
        raise DemoCandidateError("The separate reference mask is not binary 0/1 data.")
    return images, canonical, candidate_values.astype(bool, copy=False)


def _conflict_data(assets: DemoAssets):
    images, canonical, candidate = _validate_grid(assets)
    combined = np.asanyarray(canonical["combined"].dataobj)
    target_id = PUBLISHED_IDS[assets.organ]
    conflict = candidate & (combined != 0) & (combined != target_id)
    counts = {str(int(value)): int(count) for value, count in zip(*np.unique(combined[conflict], return_counts=True))}
    # The display map preserves every candidate voxel (value 1 or 2); value 2 marks voxels where
    # the separate candidate overlaps a non-target source label. This is a derived response only.
    display = candidate.astype(np.uint8)
    display[conflict] = 2
    return images["candidate"], display, conflict, counts


def display_nifti_bytes(assets: DemoAssets) -> bytes:
    candidate_img, display, _conflict, _counts = _conflict_data(assets)
    header = candidate_img.header.copy()
    header.set_data_dtype(np.uint8)
    image = nib.Nifti1Image(display, candidate_img.affine, header=header)
    image.set_data_dtype(np.uint8)
    return image.to_bytes()


def reference_display_nifti_bytes(assets: DemoAssets) -> bytes:
    """Return the verified separate-organ reference as a one-label display mask."""
    _images, canonical, _candidate = _validate_grid(assets)
    reference = canonical["reference"]
    values = np.asanyarray(reference.dataobj)
    display = (values > 0).astype(np.uint8)
    header = reference.header.copy()
    header.set_data_dtype(np.uint8)
    image = nib.Nifti1Image(display, reference.affine, header=header)
    image.set_data_dtype(np.uint8)
    return image.to_bytes()


def candidate_info(assets: DemoAssets, *, display_url: str, mesh_base_url: str) -> dict:
    _img, _display, conflict, conflict_counts = _conflict_data(assets)
    findings = json.loads(assets.findings_path.read_text(encoding="utf-8"))
    candidate_voxels = int(findings.get("clean_voxels", int(np.count_nonzero(_display))))
    original_voxels = int(findings.get("reference_voxels", 0))
    def optional_float(value):
        try:
            number = float(value)
            return number if np.isfinite(number) else None
        except (TypeError, ValueError):
            return None
    return {
        "case_id": assets.case_id,
        "organ": assets.organ,
        "viewer_segment_id": VIEWER_IDS[assets.organ],
        "published_label_id": PUBLISHED_IDS[assets.organ],
        "display_url": display_url,
        "reference_display_url": display_url.rsplit("/", 1)[0] + "/reference.nii",
        "candidate_mesh_url": f"{mesh_base_url}/candidate.glb",
        "reference_mesh_url": f"{mesh_base_url}/reference.glb",
        "conflict_mesh_url": f"{mesh_base_url}/conflicts.glb" if np.any(conflict) else None,
        "original_voxels": original_voxels,
        "candidate_voxels": candidate_voxels,
        "original_volume_ml": optional_float(findings.get("reference_mL_if_header_mm")),
        "candidate_volume_ml": optional_float(findings.get("clean_mL_if_header_mm")),
        "dice_agreement": optional_float(findings.get("dice_clean")),
        "qc_status": f"{findings.get('technical_status', findings.get('technical_status_v13', 'NOT_VERIFIED'))} · {findings.get('anatomical_status', 'ANATOMICAL_UNREVIEWED')}",
        "conflict_voxels": int(np.count_nonzero(conflict)),
        "conflict_label_counts": conflict_counts,
        "provenance_sha256": assets.candidate_sha256,
        "geometry_status": "CT/reference/candidate grid matched after lossless RAS axis reorientation; no interpolation",
    }


def _mesh_bytes(assets: DemoAssets, *, which: str) -> bytes | None:
    from services.mesh_generation import _build_organ_mesh, compute_global_center, mesh_to_glb_bytes
    candidate_img, _display, conflict, _counts = _conflict_data(assets)
    combined_img = _load_image(assets.combined_path)
    combined_data = np.asanyarray(combined_img.dataobj)
    center = compute_global_center(combined_data, combined_img.affine)
    if which == "conflicts":
        # Reindex conflict voxels from canonical RAS back to the candidate's native voxel axes only.
        ras_img = nib.as_closest_canonical(_load_image(assets.candidate_path))
        source_ornt = io_orientation(candidate_img.affine)
        ras_ornt = axcodes2ornt(("R", "A", "S"))
        transform = ornt_transform(ras_ornt, source_ornt)
        mask = apply_orientation(conflict.astype(np.uint8), transform)
        mesh_img = candidate_img
    elif which == "reference":
        mesh_img = _load_image(assets.reference_path)
        mask = (np.asanyarray(mesh_img.dataobj) > 0).astype(np.uint8)
    else:
        mesh_img = candidate_img
        mask = (np.asanyarray(candidate_img.dataobj) > 0).astype(np.uint8)
    if tuple(mask.shape) != tuple(mesh_img.shape[:3]):
        raise DemoCandidateError("Candidate surface geometry changed during lossless axis reorientation.")
    if not np.any(mask):
        return None
    points = np.where(mask > 0)
    starts = np.maximum(np.array([axis.min() for axis in points]) - 1, 0)
    stops = np.minimum(np.array([axis.max() + 2 for axis in points]), np.asarray(mask.shape))
    slices = tuple(slice(int(start), int(stop)) for start, stop in zip(starts, stops))
    cropped = mask[slices]
    crop_affine = mesh_img.affine.copy()
    crop_affine[:3, 3] = mesh_img.affine[:3, :3] @ starts + mesh_img.affine[:3, 3]
    mesh = _build_organ_mesh(cropped, crop_affine, 1, center)
    return None if mesh is None else mesh_to_glb_bytes(mesh)


def cached_mesh_path(assets: DemoAssets, which: str) -> Path:
    if which not in {"candidate", "conflicts", "reference"}:
        raise DemoCandidateError("Unknown candidate mesh layer.")
    return MESH_CACHE / assets.case_id / f"{assets.organ}_{which}_{assets.candidate_sha256[:16]}.glb"


def get_or_build_mesh(assets: DemoAssets, which: str) -> Path | None:
    path = cached_mesh_path(assets, which)
    if path.is_file():
        return path
    with _mesh_lock:
        if path.is_file():
            return path
        payload = _mesh_bytes(assets, which=which)
        if payload is None:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{uuid.uuid4().hex}.part")
        try:
            temporary.write_bytes(payload)
            if not path.exists():
                os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return path
