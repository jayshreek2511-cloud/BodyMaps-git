"""Isolated, reproducible P1 DART candidate-generation pilot.

This script reads the existing P1 manifest and original data, runs the local
DART-Seg model for exactly the selected case-organ rows, and writes all new
candidate artifacts to a separate output root. A generated candidate is not an
approved correction or ground truth. nnInteractive remains optional and is not
invoked here because no validated automatic prompt policy is available.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import nibabel as nib
import numpy as np
from scipy import ndimage


QA_DIR = Path(__file__).resolve().parent
P1_MANIFEST = Path(r"D:\PanTS_data\dart_candidate_full_2068_v1\analysis\consolidated_1942\correction_priority_all_1942.csv")
DEFAULT_OUTPUT = Path(r"D:\PanTS_P1_AutoCorrections_v4")
MODEL_DIR = Path(r"D:\PanTS_data\dart_seg")
LABEL_ROOT = Path(r"D:\PanTS_data\labels")
PUBLISHED_IDS = {"colon": 6, "stomach": 25}
DEFAULT_PILOT = (
    ("PanTS_00005444", "stomach"),  # tiny original mask; P1 volume/DART disagreement
    ("PanTS_00002532", "colon"),    # original many-component technical flag; P1 disagreement
    ("PanTS_00003091", "colon"),    # suspicious original; P1 DART/volume/component signals
)
ATOL = 1e-4
MIN_COMPONENT_VOXELS = 3000
CSV_FIELDS = [
    "case_id", "organ", "priority", "priority_reason", "original_QA_status",
    "original_QA_reason", "original_technical_error", "published_label_id",
    "ct_path", "reference_mask_path", "combined_labels_path",
    "dart_raw_prediction_path", "dart_clean_prediction_path", "combined_candidate_path",
    "checkpoint_sha256", "device", "inference_seconds", "status", "qc_status",
    "qc_scope", "qc_reason", "spacing_x_mm", "spacing_y_mm", "spacing_z_mm",
    "voxel_volume_ml", "reference_voxels", "raw_voxels", "candidate_voxels",
    "merged_candidate_voxels", "reference_volume_ml", "raw_volume_ml",
    "candidate_volume_ml", "merged_candidate_volume_ml", "bbox_x_mm_before",
    "bbox_y_mm_before", "bbox_z_mm_before", "bbox_x_mm_after", "bbox_y_mm_after",
    "bbox_z_mm_after", "n_components_before", "n_components_raw",
    "n_components_after", "largest_component_fraction_before",
    "largest_component_fraction_after", "empty_slices_z_before", "empty_slices_z_after",
    "max_adjacent_slice_volume_delta_ml_before", "max_adjacent_slice_volume_delta_ml_after",
    "surface_voxel_fraction_before", "surface_voxel_fraction_after",
    "candidate_overlap_other_label_voxels", "candidate_overlap_other_label_fraction",
    "combined_reference_agreement_voxels",
    "candidate_overlap_lung_fraction", "dice_raw_vs_existing", "dice_after_vs_existing",
    "iou_raw_vs_existing", "iou_after_vs_existing", "hd95_raw_mm_vs_existing",
    "hd95_after_mm_vs_existing", "candidate_voxels_blocked_by_other_labels",
    "merged_non_target_label_changes", "baseline_injection", "nninteractive_status",
    "nninteractive_note", "visual_comparison_png", "surface_comparison_png",
    "nninteractive_on_status", "nninteractive_off_status", "nninteractive_on_path", "nninteractive_off_path",
    "dice_nninteractive_on_vs_existing", "dice_nninteractive_off_vs_existing",
    "iou_nninteractive_on_vs_existing", "iou_nninteractive_off_vs_existing",
    "nninteractive_positive_ijk_ras", "nninteractive_negative_ijk_ras", "gpu_peak_memory_mb",
]


def canonical_image(path: str | Path):
    """Load NIfTI and reorient axes to RAS using lossless index permutations/flips only."""
    image = nib.as_closest_canonical(nib.load(str(path)))
    array = np.asanyarray(image.dataobj)
    if array.ndim != 3:
        raise ValueError(f"Expected a 3D NIfTI, got shape {array.shape}: {path}")
    return image, array


def grids_match(a, b, atol: float = ATOL) -> bool:
    return (tuple(a.shape[:3]) == tuple(b.shape[:3])
            and np.allclose(np.asarray(a.affine), np.asarray(b.affine), rtol=0, atol=atol))


def component_cleanup(mask: np.ndarray, min_voxels: int = MIN_COMPONENT_VOXELS):
    """Official DART cleanup: 26-connectivity; retain only components > 3000 voxels."""
    source = np.asarray(mask) > 0
    labels, count = ndimage.label(source, structure=ndimage.generate_binary_structure(3, 3))
    sizes = np.bincount(labels.ravel())
    keep = np.flatnonzero(sizes > min_voxels)
    keep = keep[keep != 0]
    cleaned = np.isin(labels, keep)
    return cleaned, int(count), int(len(keep)), int(source.sum() - cleaned.sum())


def dice_iou(a: np.ndarray, b: np.ndarray) -> tuple[float | None, float | None]:
    a, b = np.asarray(a, dtype=bool), np.asarray(b, dtype=bool)
    if a.shape != b.shape:
        raise ValueError(f"Mask shapes differ: {a.shape} vs {b.shape}")
    na, nb = int(a.sum()), int(b.sum())
    if na == 0 or nb == 0:
        return None, None
    intersection = int(np.count_nonzero(a & b))
    return 2 * intersection / (na + nb), intersection / (na + nb - intersection)


def merge_preserving_neighbors(combined: np.ndarray, candidate: np.ndarray, label_id: int):
    """Apply an organ candidate only to background/that organ; preserve every other ID."""
    original = np.asarray(combined)
    candidate = np.asarray(candidate, dtype=bool)
    if original.ndim != 3 or candidate.shape != original.shape:
        raise ValueError("Combined labels and candidate must share one 3D grid")
    if not np.isfinite(original).all() or not np.equal(original, np.rint(original)).all():
        raise ValueError("Combined label volume contains invalid values")
    if np.any(original < 0) or np.any(original > 255):
        raise ValueError("Combined label volume is outside uint8 range")
    editable = (original == 0) | (original == int(label_id))
    blocked = candidate & ~editable
    merged = original.astype(np.uint8, copy=True)
    merged[original == int(label_id)] = 0
    merged[candidate & editable] = np.uint8(label_id)
    changed_non_target = int(np.count_nonzero((merged != original) & (original != 0) & (original != label_id)))
    if changed_non_target:
        raise AssertionError("Neighbor-label preservation invariant failed")
    return merged, int(blocked.sum()), changed_non_target


def _surface(mask):
    return mask & ~ndimage.binary_erosion(mask, structure=ndimage.generate_binary_structure(3, 1), border_value=0)


def hd95_mm(a: np.ndarray, b: np.ndarray, spacing) -> float | None:
    """Symmetric HD95: max of both directed surface 95th percentiles, mm."""
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    if a.shape != b.shape:
        raise ValueError("HD95 masks must share one grid")
    if not a.any() or not b.any():
        return None
    coords = np.where(a | b)
    crop = tuple(slice(max(0, int(c.min()) - 1), min(a.shape[i], int(c.max()) + 2))
                 for i, c in enumerate(coords))
    sa, sb = _surface(a[crop]), _surface(b[crop])
    if not sa.any() or not sb.any():
        return None
    d_to_b = ndimage.distance_transform_edt(~sb, sampling=spacing)
    d_to_a = ndimage.distance_transform_edt(~sa, sampling=spacing)
    return max(float(np.percentile(d_to_b[sa], 95)), float(np.percentile(d_to_a[sb], 95)))


def mask_stats(mask: np.ndarray, spacing) -> dict[str, Any]:
    mask = np.asarray(mask, dtype=bool)
    voxel_ml = float(np.prod(spacing)) / 1000.0
    count = int(mask.sum())
    coords = np.where(mask)
    if count:
        bbox = [float((c.max() - c.min() + 1) * spacing[i]) for i, c in enumerate(coords)]
        crop = tuple(slice(int(c.min()), int(c.max()) + 1) for c in coords)
        _, ncomp = ndimage.label(mask[crop], structure=ndimage.generate_binary_structure(3, 3))
        labels, _ = ndimage.label(mask[crop], structure=ndimage.generate_binary_structure(3, 3))
        sizes = np.bincount(labels.ravel())[1:]
        largest = float(sizes.max() / count) if sizes.size else 0.0
        surface_fraction = float(_surface(mask[crop]).sum() / count)
    else:
        bbox, ncomp, largest, surface_fraction = [0.0] * 3, 0, 0.0, 0.0
    slice_counts = mask.sum(axis=(0, 1)).astype(np.int64)
    return {
        "voxels": count, "volume_ml": count * voxel_ml, "bbox_mm": bbox,
        "n_components": int(ncomp), "largest_component_fraction": largest,
        "empty_slices_z": int(np.count_nonzero(slice_counts == 0)),
        "max_adjacent_slice_volume_delta_ml": (
            float(np.max(np.abs(np.diff(slice_counts))) * voxel_ml) if len(slice_counts) > 1 else 0.0
        ),
        "surface_voxel_fraction": surface_fraction,
    }


def build_visuals(ct, before, after, affine, out_dir: Path, case_id: str, organ: str):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    union = np.asarray(before, bool) | np.asarray(after, bool)
    coords = np.where(union)
    indices = [int((c.min() + c.max()) // 2) for c in coords] if union.any() else [s // 2 for s in ct.shape]
    # RAS array: axes 0/1/2 correspond to R/L, A/P, S/I voxel directions.
    planes = [("Axial", 2, indices[2]), ("Coronal", 1, indices[1]), ("Sagittal", 0, indices[0])]
    fig, axes = plt.subplots(3, 2, figsize=(12, 14), constrained_layout=True)
    low, high = -160.0, 240.0  # soft-tissue window L40 W400
    for row, (plane, axis, idx) in enumerate(planes):
        if axis == 2:
            image_slice, before_slice, after_slice = ct[:, :, idx], before[:, :, idx], after[:, :, idx]
        elif axis == 1:
            image_slice, before_slice, after_slice = ct[:, idx, :], before[:, idx, :], after[:, idx, :]
        else:
            image_slice, before_slice, after_slice = ct[idx, :, :], before[idx, :, :], after[idx, :, :]
        for col, (mask, title, color) in enumerate(((before_slice, "Before: original mask", "red"),
                                                     (after_slice, "After: DART candidate", "lime"))):
            ax = axes[row, col]
            ax.imshow(np.clip(image_slice.T, low, high), cmap="gray", origin="lower", vmin=low, vmax=high)
            if np.any(mask):
                ax.contour(mask.T.astype(np.uint8), levels=[0.5], colors=[color], linewidths=0.8)
                rgba = np.zeros((*mask.T.shape, 4), dtype=float)
                rgba[..., 0 if color == "red" else 1] = 1.0
                rgba[..., 3] = mask.T * 0.22
                ax.imshow(rgba, origin="lower")
            ax.set_title(f"{plane} | voxel index {idx} | RAS axes | {title}")
            ax.set_axis_off()
    fig.suptitle(f"{case_id} | {organ} | same CT slices and soft-tissue window", fontsize=14)
    fig.legend(handles=[Patch(facecolor="red", alpha=.4, label="Original annotation"),
                        Patch(facecolor="lime", alpha=.4, label="DART candidate")], loc="lower center", ncol=2)
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / f"{case_id}_{organ}_before_after_2d.png"
    fig.savefig(png, dpi=180)
    plt.close(fig)

    # 3D surfaces are a voxel-surface comparison, not a clinical judgment.
    from skimage.measure import marching_cubes
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    fig = plt.figure(figsize=(13, 6), constrained_layout=True)
    for col, (mask, title, color) in enumerate(((before, "Original annotation", "red"),
                                                (after, "DART candidate", "lime"))):
        ax = fig.add_subplot(1, 2, col + 1, projection="3d")
        if np.asarray(mask).any():
            verts, faces, _, _ = marching_cubes(np.asarray(mask, np.float32), level=.5, step_size=3)
            world = nib.affines.apply_affine(affine, verts)
            mesh = Poly3DCollection(world[faces], alpha=.65, facecolor=color, edgecolor="none")
            ax.add_collection3d(mesh)
            ax.auto_scale_xyz(world[:, 0], world[:, 1], world[:, 2])
        ax.set_title(title)
        ax.set_xlabel("RAS X mm"); ax.set_ylabel("RAS Y mm"); ax.set_zlabel("RAS Z mm")
    fig.suptitle(f"{case_id} | {organ} | 3D voxel surfaces")
    surface_png = out_dir / f"{case_id}_{organ}_before_after_3d.png"
    fig.savefig(surface_png, dpi=180)
    plt.close(fig)
    return str(png), str(surface_png), indices


def _exclusive_save(image, destination: Path):
    """Write NIfTI without replacing an existing path."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite: {destination}")
    temp = destination.with_name(f".{destination.stem}.{os.getpid()}.tmp.nii.gz")
    try:
        nib.save(image, str(temp))
        with temp.open("rb") as src, destination.open("xb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
    finally:
        temp.unlink(missing_ok=True)


def _image_like(reference, data, dtype):
    header = reference.header.copy()
    header.set_data_dtype(dtype)
    return nib.Nifti1Image(np.asarray(data, dtype=dtype), reference.affine, header)


def automatic_prompt_points(mask: np.ndarray, spacing, scan_face_margin_mm: float = 2.0):
    """Diagnostic prompts: deepest foreground voxel and nearest 5-10 mm exterior, off scan faces."""
    mask = np.asarray(mask, bool)
    if not mask.any():
        raise ValueError("Cannot derive prompts from an empty DART candidate")
    inside = ndimage.distance_transform_edt(mask, sampling=spacing)
    positive = tuple(int(v) for v in np.unravel_index(int(np.argmax(inside)), mask.shape))
    outside = ndimage.distance_transform_edt(~mask, sampling=spacing)
    shell = (~mask) & (outside >= 5.0) & (outside <= 10.0)
    margins = [max(1, int(np.ceil(scan_face_margin_mm / float(s)))) for s in spacing]
    interior = np.zeros(mask.shape, dtype=bool)
    interior[tuple(slice(m, n - m) for m, n in zip(margins, mask.shape))] = True
    shell &= interior
    if not shell.any():
        raise ValueError("No 5-10 mm exterior negative prompt exists away from CT volume faces")
    candidates = np.argwhere(shell)
    delta = (candidates - np.asarray(positive)[None, :]) * np.asarray(spacing)[None, :]
    distances = np.einsum("ij,ij->i", delta, delta)
    # np.argwhere order provides deterministic tie-breaking.
    negative = tuple(int(v) for v in candidates[int(np.argmin(distances))])
    return positive, negative


def run_nninteractive_variant(ct, baseline, positive, negative, case_id, label_id,
                              inject_baseline, dotenv_path):
    """Run local nnInteractive with identical deterministic prompts, hiding endpoint/errors."""
    try:
        from dotenv import load_dotenv
        from urllib.parse import urlparse
        load_dotenv(dotenv_path=dotenv_path, override=False)
        server_url = os.environ.get("NNINTERACTIVE_SERVER_URL", "http://127.0.0.1:1527")
        parsed = urlparse(server_url)
        if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            return None, "skipped_non_loopback_endpoint"
        from nnInteractive.inference.remote.remote_session import nnInteractiveRemoteInferenceSession
        client = nnInteractiveRemoteInferenceSession(
            server_url=server_url, api_key=os.environ.get("NN_INTERACTIVE_API_KEY") or None,
            write_timeout=300, set_image_read_timeout=600,
        )
        try:
            if not client.ping(timeout=5):
                return None, "server_not_reachable"
            client.set_image(np.asarray(ct, dtype=np.float32)[None])
            target = np.zeros(ct.shape, dtype=np.uint8)
            client.set_target_buffer(target)
            client.reset_interactions()
            result = apply_nninteractive_prompts(client, target, baseline, positive, negative, inject_baseline)
            if result.shape != ct.shape or not np.isin(result, (0, 1)).all():
                raise ValueError("nnInteractive returned invalid binary output")
            return result.astype(bool), "ok"
        finally:
            client.close()
    except Exception as exc:
        # Exception text can include endpoint details; retain only the class name.
        return None, f"failed_{type(exc).__name__}"


def apply_nninteractive_prompts(client, target, baseline, positive, negative, inject_baseline):
    """Apply the same positive/negative IJK points, optionally seeding the binary baseline."""
    if inject_baseline:
        client.add_initial_seg_interaction(np.asarray(baseline, dtype=np.uint8), run_prediction=False)
    client.add_point_interaction(list(positive), include_interaction=True, run_prediction=True)
    client.add_point_interaction(list(negative), include_interaction=False, run_prediction=True)
    return np.asarray(target).copy()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_selection(manifest: Path, pairs):
    import pandas as pd
    df = pd.read_csv(manifest, dtype={"case_id": str, "organ": str})
    if df.duplicated(["case_id", "organ"]).any():
        raise ValueError("P1 manifest contains duplicate case-organ pairs")
    selected = []
    for case_id, organ in pairs:
        if organ not in PUBLISHED_IDS:
            raise ValueError(f"Unsupported organ: {organ}")
        rows = df[(df.case_id == case_id) & (df.organ == organ)]
        if len(rows) != 1:
            raise ValueError(f"Expected exactly one manifest row for {case_id}/{organ}; got {len(rows)}")
        row = rows.iloc[0].to_dict()
        if str(row.get("priority", "")).upper() != "P1":
            raise ValueError(f"Selected pair is not P1: {case_id}/{organ}")
        for col in ("ct_path", "existing_annotation_path"):
            if not Path(str(row[col])).is_file():
                raise FileNotFoundError(f"Missing {col} for {case_id}/{organ}: {row[col]}")
        combined = LABEL_ROOT / case_id / "combined_labels.nii.gz"
        if not combined.is_file():
            raise FileNotFoundError(f"Combined labelmap missing: {combined}")
        row["combined_labels_path"] = str(combined)
        selected.append(row)
    return selected


def load_all_p1_pairs(manifest: str | Path) -> tuple[tuple[str, str], ...]:
    """Return every unique P1 case-organ row in deterministic dataset/organ order."""
    with Path(manifest).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"case_id", "organ", "priority"}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError(f"P1 manifest is missing columns: {sorted(required - set(reader.fieldnames or ()))}")
        pairs = []
        for row in reader:
            if str(row["priority"]).strip().upper() != "P1":
                continue
            pair = (str(row["case_id"]).strip(), str(row["organ"]).strip())
            if pair[1] not in PUBLISHED_IDS or not pair[0].startswith("PanTS_"):
                raise ValueError(f"invalid P1 case-organ pair: {pair}")
            pairs.append(pair)
    if len(pairs) != len(set(pairs)):
        raise ValueError("P1 manifest contains duplicate case-organ pairs")
    return tuple(sorted(pairs, key=lambda pair: (int(pair[0].split("_")[-1]), pair[1])))


def run_pilot(manifest=P1_MANIFEST, output=DEFAULT_OUTPUT, pairs=DEFAULT_PILOT,
              nninteractive=False, reuse_raw_from=None):
    output = Path(output)
    if output.exists():
        raise FileExistsError(f"Output root already exists; refusing to reuse or overwrite: {output}")
    selected = _load_selection(Path(manifest), pairs)
    checkpoint = MODEL_DIR / "model.safetensors"
    if not checkpoint.is_file():
        raise FileNotFoundError(f"Local DART safetensors checkpoint missing: {checkpoint}")

    # Import the existing runner's exact model loader, canonicalization and cleanup.
    if str(QA_DIR) not in sys.path:
        sys.path.insert(0, str(QA_DIR))
    from dart_full_run import _model
    from dart_abc_ras_pilot import canonical_array_and_affine, clean_mask as source_clean_mask

    if reuse_raw_from is None:
        model, torch = _model(MODEL_DIR, prompts=tuple(dict.fromkeys(row["organ"] for row in selected)))
        device = "cuda" if torch.cuda.is_available() else "cpu"
    else:
        model, torch = None, None
        device = "reused previously generated local DART prediction"
    output.mkdir(parents=True, exist_ok=False)
    for sub in ("predictions/raw", "predictions/clean", "combined_candidates", "visuals", "case_reports"):
        (output / sub).mkdir(parents=True, exist_ok=True)
    manifest_snapshot = output / "selected_p1_rows.csv"
    with manifest_snapshot.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(selected[0].keys()))
        writer.writeheader(); writer.writerows(selected)

    summary_path = output / "pilot_metrics.csv"
    with summary_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader(); stream.flush(); os.fsync(stream.fileno())
    report_rows = []
    for item in selected:
        case_id, organ = item["case_id"], item["organ"]
        row = {name: "" for name in CSV_FIELDS}
        row.update(case_id=case_id, organ=organ, priority="P1", priority_reason=item.get("priority_reason", ""),
                   original_QA_status=item.get("original_QA_status", ""),
                   original_QA_reason=item.get("original_QA_reason", ""),
                   original_technical_error=item.get("original_technical_error", ""),
                   published_label_id=PUBLISHED_IDS[organ], ct_path=item["ct_path"],
                   reference_mask_path=item["existing_annotation_path"],
                   combined_labels_path=item["combined_labels_path"], checkpoint_sha256=_sha256(checkpoint),
                   device=device, status="error", qc_status="FAIL", qc_scope="technical checks only; not anatomical approval",
                   baseline_injection="not_run", nninteractive_status="not_run",
                   nninteractive_note="Not invoked unless --nninteractive is supplied.")
        started = time.perf_counter()
        try:
            ct_img, ct, _ = canonical_array_and_affine(nib.load(item["ct_path"]))
            ref_img, ref, _ = canonical_array_and_affine(nib.load(item["existing_annotation_path"]))
            combined_img, combined, _ = canonical_array_and_affine(nib.load(item["combined_labels_path"]))
            if not (grids_match(ct_img, ref_img) and grids_match(ct_img, combined_img)):
                raise ValueError("CT, organ reference and combined labels do not share an RAS grid")
            ref_mask = np.asarray(ref) > 0
            combined = np.asarray(combined)
            label_id = PUBLISHED_IDS[organ]
            combined_ref = combined == label_id
            row["combined_reference_agreement_voxels"] = int(np.count_nonzero(combined_ref & ref_mask))
            inference_seconds, gpu_peak_mb = "", ""
            if reuse_raw_from is None:
                torch.cuda.reset_peak_memory_stats()
                inference_started = time.perf_counter()
                masks, pred_affine = model.predict_file(item["ct_path"], [organ])
                torch.cuda.synchronize()
                inference_seconds = time.perf_counter() - inference_started
                gpu_peak_mb = float(torch.cuda.max_memory_allocated() / (1024 * 1024))
                pred_img = nib.Nifti1Image((np.asarray(masks[organ]) > 0).astype(np.uint8), pred_affine)
            else:
                pred_path = Path(reuse_raw_from) / "predictions" / "raw" / case_id / f"{organ}.nii.gz"
                if not pred_path.is_file():
                    raise FileNotFoundError(f"Reused DART prediction missing: {pred_path}")
                pred_img = nib.load(str(pred_path))
            pred_img, raw, _ = canonical_array_and_affine(pred_img)
            if not grids_match(ct_img, pred_img):
                raise ValueError("DART prediction does not match canonical CT grid")
            raw = np.asarray(raw) > 0
            clean_u8, components_raw, components_kept, vox_removed = source_clean_mask(raw)
            clean = np.asarray(clean_u8) > 0
            merged, blocked, changed_neighbor = merge_preserving_neighbors(combined, clean, label_id)
            spacing = tuple(float(v) for v in ct_img.header.get_zooms()[:3])
            voxel_ml = float(np.prod(spacing)) / 1000.0
            before_stats, raw_stats, after_stats = (mask_stats(ref_mask, spacing), mask_stats(raw, spacing), mask_stats(clean, spacing))
            merged_stats = mask_stats(merged == label_id, spacing)
            d_raw, i_raw = dice_iou(raw, ref_mask)
            d_after, i_after = dice_iou(clean, ref_mask)
            nn_on_result = nn_off_result = None
            nn_on_status = nn_off_status = "not_requested"
            prompt_positive = prompt_negative = None
            nn_on_path = nn_off_path = ""
            if nninteractive:
                prompt_positive, prompt_negative = automatic_prompt_points(clean, spacing)
                dotenv_path = Path(r"C:\Users\PC-019\Desktop\BodyMaps-nninteractive\flask-server\.env")
                nn_dir = output / "nninteractive" / case_id / organ
                nn_on_result, nn_on_status = run_nninteractive_variant(
                    ct, clean, prompt_positive, prompt_negative, case_id, label_id, True, dotenv_path)
                nn_off_result, nn_off_status = run_nninteractive_variant(
                    ct, clean, prompt_positive, prompt_negative, case_id, label_id, False, dotenv_path)
            lung_path_l = LABEL_ROOT / case_id / "segmentations" / "lung_left.nii.gz"
            lung_path_r = LABEL_ROOT / case_id / "segmentations" / "lung_right.nii.gz"
            lung_overlap_fraction, lung_note = "", ""
            if lung_path_l.is_file() and lung_path_r.is_file():
                li, la, _ = canonical_array_and_affine(nib.load(str(lung_path_l)))
                ri, ra, _ = canonical_array_and_affine(nib.load(str(lung_path_r)))
                if grids_match(ct_img, li) and grids_match(ct_img, ri):
                    lung = (np.asarray(la) > 0) | (np.asarray(ra) > 0)
                    lung_overlap_fraction = float(np.count_nonzero(clean & lung) / clean.sum()) if clean.any() else ""
                else:
                    lung_note = "lung reference grid mismatch; overlap unavailable"
            else:
                lung_note = "one or both lung reference files missing; overlap unavailable"
            out_raw = output / "predictions/raw" / case_id / f"{organ}.nii.gz"
            out_clean = output / "predictions/clean" / case_id / f"{organ}.nii.gz"
            out_combined = output / "combined_candidates" / case_id / f"{organ}_combined_candidate.nii.gz"
            _exclusive_save(_image_like(ct_img, raw.astype(np.uint8), np.uint8), out_raw)
            _exclusive_save(_image_like(ct_img, clean.astype(np.uint8), np.uint8), out_clean)
            _exclusive_save(_image_like(ct_img, merged.astype(np.uint8), np.uint8), out_combined)
            if nn_on_result is not None:
                target = nn_dir / "baseline_on.nii.gz"
                _exclusive_save(_image_like(ct_img, nn_on_result.astype(np.uint8), np.uint8), target)
                nn_on_path = str(target)
            if nn_off_result is not None:
                target = nn_dir / "baseline_off.nii.gz"
                _exclusive_save(_image_like(ct_img, nn_off_result.astype(np.uint8), np.uint8), target)
                nn_off_path = str(target)
            # Reopen and verify binary output plus exact geometry before marking valid.
            for path in (out_raw, out_clean, out_combined):
                check_img = nib.load(str(path))
                if not grids_match(ct_img, check_img):
                    raise ValueError(f"Saved output geometry mismatch: {path}")
                saved = np.asanyarray(check_img.dataobj)
                if saved.dtype != np.uint8:
                    raise ValueError(f"Saved output is not uint8: {path}")
                if path != out_combined and not np.isin(saved, (0, 1)).all():
                    raise ValueError(f"Saved binary mask contains values other than 0/1: {path}")
            visual_dir = output / "visuals"
            png2d, png3d, slice_indices = build_visuals(ct, ref_mask, clean, ct_img.affine, visual_dir, case_id, organ)
            row.update(
                dart_raw_prediction_path=str(out_raw), dart_clean_prediction_path=str(out_clean),
                combined_candidate_path=str(out_combined), inference_seconds=(round(inference_seconds, 3) if inference_seconds != "" else ""),
                status="ok", qc_status="REVIEW", qc_reason="Candidate is technically valid but DART disagreement is not proof of a defect or improvement; expert review required.",
                spacing_x_mm=spacing[0], spacing_y_mm=spacing[1], spacing_z_mm=spacing[2], voxel_volume_ml=voxel_ml,
                reference_voxels=before_stats["voxels"], raw_voxels=raw_stats["voxels"], candidate_voxels=after_stats["voxels"],
                merged_candidate_voxels=merged_stats["voxels"], reference_volume_ml=before_stats["volume_ml"],
                raw_volume_ml=raw_stats["volume_ml"], candidate_volume_ml=after_stats["volume_ml"],
                merged_candidate_volume_ml=merged_stats["volume_ml"],
                bbox_x_mm_before=before_stats["bbox_mm"][0], bbox_y_mm_before=before_stats["bbox_mm"][1], bbox_z_mm_before=before_stats["bbox_mm"][2],
                bbox_x_mm_after=after_stats["bbox_mm"][0], bbox_y_mm_after=after_stats["bbox_mm"][1], bbox_z_mm_after=after_stats["bbox_mm"][2],
                n_components_before=before_stats["n_components"], n_components_raw=components_raw,
                n_components_after=components_kept, largest_component_fraction_before=before_stats["largest_component_fraction"],
                largest_component_fraction_after=after_stats["largest_component_fraction"],
                empty_slices_z_before=before_stats["empty_slices_z"], empty_slices_z_after=after_stats["empty_slices_z"],
                max_adjacent_slice_volume_delta_ml_before=before_stats["max_adjacent_slice_volume_delta_ml"],
                max_adjacent_slice_volume_delta_ml_after=after_stats["max_adjacent_slice_volume_delta_ml"],
                surface_voxel_fraction_before=before_stats["surface_voxel_fraction"], surface_voxel_fraction_after=after_stats["surface_voxel_fraction"],
                candidate_overlap_other_label_voxels=int(np.count_nonzero(clean & (combined != 0) & (combined != label_id))),
                candidate_overlap_other_label_fraction=(float(np.count_nonzero(clean & (combined != 0) & (combined != label_id)) / clean.sum()) if clean.any() else ""),
                candidate_overlap_lung_fraction=lung_overlap_fraction, dice_raw_vs_existing=d_raw if d_raw is not None else "",
                dice_after_vs_existing=d_after if d_after is not None else "", iou_raw_vs_existing=i_raw if i_raw is not None else "",
                iou_after_vs_existing=i_after if i_after is not None else "",
                hd95_raw_mm_vs_existing=hd95_mm(raw, ref_mask, spacing) if raw.any() and ref_mask.any() else "",
                hd95_after_mm_vs_existing=hd95_mm(clean, ref_mask, spacing) if clean.any() and ref_mask.any() else "",
                candidate_voxels_blocked_by_other_labels=blocked, merged_non_target_label_changes=changed_neighbor,
                nninteractive_note=(
                    ("Experimental deterministic prompts: positive at DART mask EDT maximum; negative 5-10 mm outside and >2 mm from CT faces; "
                     "same RAS voxel coordinates in baseline ON/OFF. Not validated as an anatomical prompt policy. ")
                    if nninteractive else "Not invoked. "
                ) + lung_note,
                visual_comparison_png=png2d, surface_comparison_png=png3d,
                baseline_injection=("on_vs_off" if nninteractive else "not_run"),
                nninteractive_status=f"baseline_on={nn_on_status};baseline_off={nn_off_status}",
                nninteractive_on_status=nn_on_status, nninteractive_off_status=nn_off_status,
                nninteractive_on_path=nn_on_path, nninteractive_off_path=nn_off_path,
                dice_nninteractive_on_vs_existing=(dice_iou(nn_on_result, ref_mask)[0] if nn_on_result is not None and dice_iou(nn_on_result, ref_mask)[0] is not None else ""),
                dice_nninteractive_off_vs_existing=(dice_iou(nn_off_result, ref_mask)[0] if nn_off_result is not None and dice_iou(nn_off_result, ref_mask)[0] is not None else ""),
                iou_nninteractive_on_vs_existing=(dice_iou(nn_on_result, ref_mask)[1] if nn_on_result is not None and dice_iou(nn_on_result, ref_mask)[1] is not None else ""),
                iou_nninteractive_off_vs_existing=(dice_iou(nn_off_result, ref_mask)[1] if nn_off_result is not None and dice_iou(nn_off_result, ref_mask)[1] is not None else ""),
                nninteractive_positive_ijk_ras=str(prompt_positive) if prompt_positive is not None else "",
                nninteractive_negative_ijk_ras=str(prompt_negative) if prompt_negative is not None else "",
                gpu_peak_memory_mb=gpu_peak_mb,
            )
            case_report = {"case_id": case_id, "organ": organ, "priority": "P1", "priority_reason": item.get("priority_reason", ""),
                           "slice_indices_voxel_ras": {"x": slice_indices[0], "y": slice_indices[1], "z": slice_indices[2]},
                           "measurements": row, "notes": ["Dice/IoU/HD95 are agreement with the existing annotation, not correctness.",
                           "The official DART cleanup removes all 26-connected components of 3000 voxels or fewer.",
                           "The merged candidate changes only background and this organ's published ID; other labels are preserved exactly."]}
            (output / "case_reports" / f"{case_id}_{organ}.json").write_text(json.dumps(case_report, indent=2, default=str), encoding="utf-8")
        except Exception as exc:
            row.update(status="error", qc_status="FAIL", qc_reason=f"{type(exc).__name__}: {exc}",
                       inference_seconds=round(time.perf_counter() - started, 3))
        with summary_path.open("a", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer.writerow(row); stream.flush(); os.fsync(stream.fileno())
        report_rows.append(row)
    model_info = {"model_directory": str(MODEL_DIR), "checkpoint_sha256": _sha256(checkpoint),
                  "checkpoint_bytes": checkpoint.stat().st_size, "device": device,
                  "dart_prediction_source": str(reuse_raw_from) if reuse_raw_from else "fresh local inference",
                  "prompts": sorted(set(row["organ"] for row in selected)), "cleaning": "26-connectivity; retain components strictly > 3000 voxels",
                  "nninteractive_requested": bool(nninteractive),
                  "selected_case_organ_pairs": [[r["case_id"], r["organ"]] for r in selected],
                  "interpretation": "P1 is a triage priority, not a confirmed annotation defect. DART agreement metrics are not ground truth. No original input is modified."}
    (output / "run_metadata.json").write_text(json.dumps(model_info, indent=2), encoding="utf-8")
    lines = [
        "P1 stomach/colon DART pilot",
        "P1 is a model-based review priority, not a confirmed annotation defect.",
        "Dice, IoU and HD95 compare candidates with the existing annotation; they do not establish correctness.",
        "Successful outputs are marked REVIEW pending independent expert assessment.",
        ("nnInteractive baseline ON/OFF outputs use experimental deterministic voxel prompts and are not validated ground truth."
         if nninteractive else "nnInteractive was not requested for this run."),
        "",
    ]
    for row in report_rows:
        lines.append(f"{row['case_id']} {row['organ']}: status={row['status']}; QC={row['qc_status']}; "
                     f"original={row.get('reference_volume_ml','')} mL; DART raw={row.get('raw_volume_ml','')} mL; "
                     f"DART cleaned={row.get('candidate_volume_ml','')} mL; "
                     f"Dice raw/clean vs existing={row.get('dice_raw_vs_existing','')}/{row.get('dice_after_vs_existing','')}; "
                     f"seconds={row.get('inference_seconds','')}")
    (output / "pilot_summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=P1_MANIFEST)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--cases", nargs="*", help="Subset of the fixed pilot case IDs; at most the default 3 pairs")
    parser.add_argument("--nninteractive", action="store_true", help="Run local baseline-injection ON/OFF diagnostic")
    parser.add_argument("--reuse-raw-from", type=Path, help="Reuse previously generated raw DART masks after grid validation; never copies or modifies them")
    parser.add_argument("--all-p1", action="store_true", help="Select every P1 case-organ row (not run by default; requires a separate output directory)")
    args = parser.parse_args(argv)
    if args.all_p1 and args.cases:
        parser.error("use either --all-p1 or --cases, not both")
    if args.all_p1 and args.out == DEFAULT_OUTPUT:
        parser.error("--all-p1 requires a separate explicit --out directory")
    pairs = load_all_p1_pairs(args.manifest) if args.all_p1 else DEFAULT_PILOT
    if args.cases:
        chosen = set(args.cases)
        if not chosen <= {cid for cid, _ in DEFAULT_PILOT}:
            parser.error("--cases may only select from the verified default pilot case IDs")
        pairs = tuple(pair for pair in DEFAULT_PILOT if pair[0] in chosen)
    if not pairs or (not args.all_p1 and len(pairs) > 3):
        parser.error("pilot must contain 1 to 3 verified case-organ rows")
    rows = run_pilot(args.manifest, args.out, pairs, nninteractive=args.nninteractive,
                     reuse_raw_from=args.reuse_raw_from)
    print(f"Completed {sum(r['status']=='ok' for r in rows)}/{len(rows)} selected case-organ pairs; outputs: {args.out}")
    return 0 if all(r["status"] == "ok" for r in rows) else 2


if __name__ == "__main__":
    raise SystemExit(main())
