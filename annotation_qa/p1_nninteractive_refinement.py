"""Automatic nnInteractive refinement of four fixed PanTS P1 DartSeg candidates.

This is a display/review candidate generator, not an approval or ground-truth
pipeline. It requires the already-running local nnInteractive remote service.
It never downloads weights, starts services, resamples images, or overwrites
any output root. Automatic prompts are candidate-guided: one interior positive,
and one negative at an overlap with a non-target combined label when available,
otherwise a nearby exterior shell point. They are heuristics and are logged.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import nibabel as nib
import numpy as np
from scipy import ndimage

PILOT_METRICS = Path(r"D:\PanTS_P1_RuntimeBenchmark_20261123\pilot_metrics.csv")
V14_MANIFEST = Path(r"D:\PanTS_P1_AutoCorrections_v14\validation\provenance_manifest.csv")
V13_ROOT = Path(r"D:\PanTS_P1_AutoCorrections_v13")
DEFAULT_OUT = Path(r"D:\PanTS_P1_AutoCorrections_v16_nninteractive")
PUBLISHED_IDS = {"stomach": 25, "colon": 6}
PAIRS = (
    ("PanTS_00005444", "stomach"),
    ("PanTS_00002532", "colon"),
    ("PanTS_00003091", "colon"),
    ("PanTS_00000950", "stomach"),
)
ATOL = 1e-4


@dataclass
class CaseData:
    case_id: str
    organ: str
    label_id: int
    paths: dict[str, Path]
    images: dict[str, Any]
    arrays: dict[str, np.ndarray]
    spacing_mm: tuple[float, float, float]
    units: str
    hashes: dict[str, str]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_index(manifest_path: Path) -> dict[tuple[str, str], dict[str, dict[str, str]]]:
    with manifest_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"case_id", "organ", "role", "path", "bytes", "sha256"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"Provenance manifest missing columns: {sorted(required - set(reader.fieldnames or []))}")
        result: dict[tuple[str, str], dict[str, dict[str, str]]] = {}
        for row in reader:
            key = (row["case_id"], row["organ"])
            if key in PAIRS and row["role"] in {"ct", "reference", "combined", "clean"}:
                if row["role"] in result.setdefault(key, {}):
                    raise ValueError(f"Duplicate provenance role: {key}/{row['role']}")
                result[key][row["role"]] = row
    return result


def resolve_inputs(
    manifest_path: Path = V14_MANIFEST,
    pilot_metrics_path: Path = PILOT_METRICS,
) -> dict[tuple[str, str], dict[str, Path]]:
    manifest = _manifest_index(manifest_path)
    pilot: dict[tuple[str, str], dict[str, str]] = {}
    with pilot_metrics_path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key = (row.get("case_id", ""), row.get("organ", ""))
            if key in PAIRS[:3]:
                if key in pilot:
                    raise ValueError(f"Duplicate existing pilot metrics row: {key}")
                pilot[key] = row
    result: dict[tuple[str, str], dict[str, Path]] = {}
    for key in PAIRS:
        if key in pilot:
            row = pilot[key]
            if row.get("status") != "ok":
                raise ValueError(f"Existing DartSeg pilot row is not successful for {key}: {row.get('status')}")
            paths = {
                "ct": Path(row["ct_path"]),
                "reference": Path(row["reference_mask_path"]),
                "combined": Path(row["combined_labels_path"]),
                "candidate": Path(row["dart_clean_prediction_path"]),
            }
            for role, path in paths.items():
                if not path.is_file():
                    raise FileNotFoundError(f"Missing pilot {role} for {key}: {path}")
            result[key] = paths
            continue
        rows = manifest.get(key, {})
        if set(rows) != {"ct", "reference", "combined", "clean"}:
            raise ValueError(f"Incomplete verified provenance for {key}")
        paths = {role: Path(rows[role]["path"]) for role in rows}
        for role, row in rows.items():
            pth = paths[role]
            if not pth.is_file():
                raise FileNotFoundError(f"Missing {role} for {key}: {pth}")
            if pth.stat().st_size != int(row["bytes"]) or sha256_file(pth) != row["sha256"]:
                raise ValueError(f"Provenance checksum mismatch for {key}/{role}")
        paths["candidate"] = paths.pop("clean")
        result[key] = paths
    return result


def _to_mm_spacing(image) -> tuple[tuple[float, float, float], str]:
    units = image.header.get_xyzt_units()[0] or "unknown"
    factors = {"mm": 1.0, "meter": 1000.0, "micron": 0.001, "unknown": 1.0}
    if units not in factors:
        raise ValueError(f"Unsupported NIfTI spatial unit: {units}")
    spacing = tuple(float(v) * factors[units] for v in nib.affines.voxel_sizes(image.affine))
    if len(spacing) != 3 or not np.isfinite(spacing).all() or min(spacing) <= 0:
        raise ValueError(f"Invalid voxel spacing: {spacing}")
    return spacing, units


def grids_match(image, anchor, atol: float = ATOL) -> bool:
    return (tuple(image.shape[:3]) == tuple(anchor.shape[:3])
            and np.allclose(image.affine, anchor.affine, rtol=0, atol=atol))


def load_case(case_id: str, organ: str, paths: dict[str, Path]) -> CaseData:
    if organ not in PUBLISHED_IDS:
        raise ValueError(f"Unsupported organ: {organ}")
    images = {k: nib.as_closest_canonical(nib.load(str(v))) for k, v in paths.items()}
    anchor = images["ct"]
    if len(anchor.shape) != 3:
        raise ValueError(f"CT must be 3D, got {anchor.shape}")
    for key, image in images.items():
        if len(image.shape) != 3:
            raise ValueError(f"{key} must be 3D, got {image.shape}")
        if not grids_match(image, anchor):
            raise ValueError(f"Grid mismatch after lossless RAS reorientation: {key}")
    arrays = {
        "ct": np.asarray(images["ct"].dataobj, dtype=np.float32),
        "reference": np.asarray(images["reference"].dataobj),
        "candidate": np.asarray(images["candidate"].dataobj),
        "combined": np.asarray(images["combined"].dataobj),
    }
    for key in ("reference", "candidate"):
        a = arrays[key]
        if not np.isfinite(a).all() or not np.isin(a, (0, 1)).all():
            raise ValueError(f"{key} is not a finite binary 0/1 mask")
        arrays[key] = a.astype(bool, copy=False)
    combined = arrays["combined"]
    if not np.isfinite(combined).all() or not np.equal(combined, np.rint(combined)).all():
        raise ValueError("Combined labels contain non-finite or fractional values")
    spacing, units = _to_mm_spacing(anchor)
    hashes = {k: sha256_file(v) for k, v in paths.items()}
    return CaseData(case_id, organ, PUBLISHED_IDS[organ], paths, images, arrays, spacing, units, hashes)


def generate_prompts(
    candidate: np.ndarray,
    combined: np.ndarray,
    target_label_id: int,
    spacing_mm: tuple[float, float, float],
) -> dict[str, Any]:
    """Return deterministic RAS-array IJK prompts with recorded provenance."""
    mask = np.asarray(candidate, dtype=bool)
    if mask.ndim != 3 or not mask.any():
        raise ValueError("Cannot generate an interior prompt from an empty candidate")
    conflicts = mask & (combined != 0) & (combined != int(target_label_id))
    positive_region = mask.copy()
    positive_basis = "maximum physical interior distance within DartSeg candidate"
    if conflicts.any():
        distance_from_conflict = ndimage.distance_transform_edt(~conflicts, sampling=spacing_mm)
        reliable_core = mask & ~conflicts & (distance_from_conflict >= max(3.0, 2.0 * min(spacing_mm)))
        if reliable_core.any():
            positive_region = reliable_core
            positive_basis = "maximum-distance DartSeg interior at least 3 mm from any non-target-label overlap"
        else:
            positive_region = mask & ~conflicts
            if not positive_region.any():
                raise ValueError("No candidate interior remains outside non-target-label conflicts for a positive prompt")
            positive_basis = "deepest candidate voxel outside non-target-label overlap; no 3 mm conflict-free core"
    inside_dist = ndimage.distance_transform_edt(positive_region, sampling=spacing_mm)
    positive = tuple(int(v) for v in np.unravel_index(int(np.argmax(inside_dist)), mask.shape))
    positive_record = {"ijk_ras_array": list(positive), "polarity": "positive", "basis": positive_basis}
    if conflicts.any():
        conflict_dist = ndimage.distance_transform_edt(conflicts, sampling=spacing_mm)
        negative = tuple(int(v) for v in np.unravel_index(int(np.argmax(conflict_dist)), mask.shape))
        label_value = int(combined[negative])
        negative_basis = "candidate voxel overlaps a non-target label in combined reference"
    else:
        outside_dist = ndimage.distance_transform_edt(~mask, sampling=spacing_mm)
        shell = (~mask) & (outside_dist >= 5.0) & (outside_dist <= 10.0)
        margins = [max(1, int(np.ceil(2.0 / s))) for s in spacing_mm]
        interior = np.zeros(mask.shape, dtype=bool)
        if all(2 * margins[i] < mask.shape[i] for i in range(3)):
            interior[tuple(slice(m, n - m) for m, n in zip(margins, mask.shape))] = True
        shell &= interior
        if not shell.any():
            raise ValueError("No safe 5-10 mm exterior negative-prompt shell")
        coords = np.argwhere(shell)
        delta = (coords - np.asarray(positive)) * np.asarray(spacing_mm)
        dist2 = np.einsum("ij,ij->i", delta, delta)
        negative = tuple(int(v) for v in coords[int(np.argmin(dist2))])
        label_value = 0
        negative_basis = "nearest exterior shell 5-10 mm from candidate, at least 2 mm from volume faces"
    if negative == positive:
        raise ValueError("Positive and negative prompts coincide")
    negative_record = {"ijk_ras_array": list(negative), "polarity": "negative",
                       "basis": negative_basis, "combined_label_at_point": label_value}
    return {"positive": positive_record, "negative": negative_record}


def apply_refinement_prompts(client, target: np.ndarray, baseline: np.ndarray, prompt_log: dict[str, Any]):
    """Inject baseline, then apply one positive and one negative prediction step."""
    client.add_initial_seg_interaction(np.asarray(baseline, dtype=np.uint8), run_prediction=False)
    positive = prompt_log["positive"]["ijk_ras_array"]
    client.add_point_interaction(positive, include_interaction=True, run_prediction=True)
    after_positive = np.asarray(target, dtype=bool).copy()
    negative = prompt_log["negative"]["ijk_ras_array"]
    client.add_point_interaction(negative, include_interaction=False, run_prediction=True)
    after_negative = np.asarray(target, dtype=bool).copy()
    return after_positive, after_negative


def dice(a: np.ndarray, b: np.ndarray) -> float | None:
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    if a.shape != b.shape:
        raise ValueError("Dice masks have different shapes")
    if not a.any() or not b.any():
        return None
    return float(2 * np.count_nonzero(a & b) / (a.sum() + b.sum()))


def component_count(mask: np.ndarray) -> int:
    if not np.asarray(mask, bool).any():
        return 0
    _, n = ndimage.label(np.asarray(mask, bool), structure=ndimage.generate_binary_structure(3, 3))
    return int(n)


def mask_metrics(mask: np.ndarray, combined: np.ndarray, label_id: int, spacing_mm) -> dict[str, Any]:
    m = np.asarray(mask, bool)
    n = int(m.sum())
    voxel_ml = float(np.prod(spacing_mm) / 1000.0)
    other = m & (combined != 0) & (combined != label_id)
    return {
        "voxels": n,
        "volume_ml": n * voxel_ml,
        "n_components_26": component_count(m),
        "overlap_other_label_voxels": int(other.sum()),
        "overlap_other_label_fraction": float(other.sum() / n) if n else None,
        "empty": not bool(n),
    }


def save_binary_nifti(reference_image, mask: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = reference_image.header.copy()
    header.set_data_dtype(np.uint8)
    image = nib.Nifti1Image(np.asarray(mask, dtype=np.uint8), reference_image.affine, header=header)
    image.set_data_dtype(np.uint8)
    nib.save(image, str(path))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def _capabilities(client) -> dict[str, Any]:
    try:
        from nnInteractive.inference.remote._protocol import PATH_CAPABILITIES
        value = client._get_json(PATH_CAPABILITIES)
        return value if isinstance(value, dict) else {"raw": str(value)}
    except Exception as exc:
        return {"status": f"not_available_{type(exc).__name__}"}


def _new_remote_session(server_url: str):
    from dotenv import load_dotenv
    from nnInteractive.inference.remote.remote_session import nnInteractiveRemoteInferenceSession
    from urllib.parse import urlparse
    env_path = Path(r"C:\Users\PC-019\Desktop\BodyMaps-nninteractive\flask-server\.env")
    if env_path.is_file():
        load_dotenv(dotenv_path=env_path, override=False)
    parsed = urlparse(server_url)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Refusing a non-loopback nnInteractive endpoint")
    client = nnInteractiveRemoteInferenceSession(
        server_url=server_url,
        api_key=os.environ.get("NN_INTERACTIVE_API_KEY") or None,
        write_timeout=300,
        set_image_read_timeout=600,
    )
    return client


def supports_baseline_refinement(capabilities: dict[str, Any]) -> bool:
    return bool(capabilities.get("supports_initial_label", False))


def probe_service(server_url: str) -> tuple[bool, dict[str, Any]]:
    try:
        client = _new_remote_session(server_url)
    except Exception as exc:
        return False, {"status": f"client_init_failed_{type(exc).__name__}"}
    try:
        if not client.ping(timeout=4):
            return False, {"status": "unreachable"}
        return True, _capabilities(client)
    except Exception as exc:
        return False, {"status": f"probe_failed_{type(exc).__name__}"}
    finally:
        client.close()


def _render_visuals(case: CaseData, refined: np.ndarray, case_out: Path) -> dict[str, str]:
    case_out.mkdir(parents=True, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    from skimage.measure import marching_cubes
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    ct = case.arrays["ct"]
    masks = [case.arrays["reference"], case.arrays["candidate"], refined]
    names = ["Original PanTS", "DartSeg candidate", "nnInteractive refined"]
    colors = ["#19c8d2", "#ff8c33", "#9be15d"]
    projections = [(2, "Axial"), (1, "Coronal"), (0, "Sagittal")]
    fig, axes = plt.subplots(3, 3, figsize=(15, 13), constrained_layout=True)
    for row, (axis, plane) in enumerate(projections):
        projection = np.logical_or.reduce([m.sum(axis=tuple(i for i in range(3) if i != axis)) > 0 for m in masks])
        idx = int(np.flatnonzero(projection)[len(np.flatnonzero(projection)) // 2]) if projection.any() else ct.shape[axis] // 2
        for col, (mask, name, color) in enumerate(zip(masks, names, colors)):
            if axis == 2:
                image_slice, m_slice = ct[:, :, idx], mask[:, :, idx]
            elif axis == 1:
                image_slice, m_slice = ct[:, idx, :], mask[:, idx, :]
            else:
                image_slice, m_slice = ct[idx, :, :], mask[idx, :, :]
            ax = axes[row, col]
            ax.imshow(np.clip(image_slice.T, -160, 240), cmap="gray", origin="lower", vmin=-160, vmax=240)
            if m_slice.any():
                rgba = np.zeros((*m_slice.T.shape, 4), dtype=float)
                rgb = tuple(int(color[i:i+2], 16) / 255 for i in (1, 3, 5))
                rgba[..., :3] = rgb
                rgba[..., 3] = m_slice.T * 0.24
                ax.imshow(rgba, origin="lower")
                ax.contour(m_slice.T.astype(np.uint8), levels=[0.5], colors=[color], linewidths=0.8)
            ax.set_title(f"{plane} | slice {idx} | {name}")
            ax.axis("off")
    fig.suptitle(f"{case.case_id} {case.organ}: all views are same-grid overlays")
    fig.legend(handles=[Patch(facecolor=c, alpha=.6, label=n) for c, n in zip(colors, names)],
               loc="lower center", ncol=3)
    png2d = case_out / "comparison_2d.png"
    fig.savefig(png2d, dpi=160)
    plt.close(fig)

    fig = plt.figure(figsize=(12, 8))
    ax = fig.add_subplot(111, projection="3d")
    for mask, name, color in zip(masks, names, colors):
        if mask.any():
            verts, faces, _, _ = marching_cubes(np.asarray(mask, np.float32), level=0.5, step_size=3)
            world = nib.affines.apply_affine(case.images["ct"].affine, verts)
            mesh = Poly3DCollection(world[faces], facecolor=color, edgecolor="none", alpha=0.48)
            ax.add_collection3d(mesh)
    coords = np.vstack([np.argwhere(m) for m in masks if m.any()])
    world = nib.affines.apply_affine(case.images["ct"].affine, coords)
    ax.set_xlim(float(world[:, 0].min()), float(world[:, 0].max()))
    ax.set_ylim(float(world[:, 1].min()), float(world[:, 1].max()))
    ax.set_zlim(float(world[:, 2].min()), float(world[:, 2].max()))
    ax.set_box_aspect((max(np.ptp(world[:, i]) for i in range(3)),) * 3)
    ax.set_title(f"{case.case_id} {case.organ}: aligned 3D surfaces")
    ax.legend(handles=[Patch(facecolor=c, label=n) for c, n in zip(colors, names)])
    png3d = case_out / "comparison_3d.png"
    fig.savefig(png3d, dpi=160)
    plt.close(fig)
    return {"2d": str(png2d), "3d": str(png3d)}


def run_case(case: CaseData, output_root: Path, server_url: str, capability: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    pair_name = f"{case.case_id}_{case.organ}"
    case_out = output_root / "cases" / pair_name
    if case_out.exists():
        raise FileExistsError(f"Refusing existing case output: {case_out}")
    ref_path = case_out / "masks" / "original_panTS.nii.gz"
    dart_path = case_out / "masks" / "dartseg_candidate.nii.gz"
    refined_path = case_out / "masks" / "nninteractive_refined.nii.gz"
    ref = case.arrays["reference"]
    candidate = case.arrays["candidate"]
    combined = case.arrays["combined"]
    save_binary_nifti(case.images["ct"], ref, ref_path)
    save_binary_nifti(case.images["ct"], candidate, dart_path)

    prompt_log = generate_prompts(candidate, combined, case.label_id, case.spacing_mm)
    import importlib.metadata
    model_version = importlib.metadata.version("nnInteractive")
    model_record = {
        "package": "nnInteractive",
        "package_version": model_version,
        "server_capabilities": capability,
        "checkpoint_sha256": capability.get("checkpoint_sha256", "not_exposed_by_remote_api"),
        "checkpoint_identity": {
            "checkpoint_name": capability.get("checkpoint_name", "not_exposed_by_remote_api"),
            "inference_session_version": capability.get("inference_session_version"),
            "model_license": capability.get("license"),
        },
        "refinement": "initial candidate injected, then positive and negative point prompts; 2 prediction calls",
        "prompt_log": prompt_log,
        "input_sha256": case.hashes,
        "grid": {"shape_ras": list(ref.shape), "affine_ras": case.images["ct"].affine.tolist(),
                 "spacing_mm_ras": list(case.spacing_mm), "spatial_unit_original": case.units},
    }
    client = _new_remote_session(server_url)
    try:
        if not client.ping(timeout=4):
            raise ConnectionError("nnInteractive_service_unreachable")
        ct = case.arrays["ct"]
        target = np.zeros(ct.shape, dtype=np.uint8)
        client.set_image(ct[None, ...].astype(np.float32, copy=False))
        client.set_target_buffer(target)
        client.reset_interactions()
        t0 = time.perf_counter()
        after_positive, refined = apply_refinement_prompts(client, target, candidate, prompt_log)
        prompt_seconds = time.perf_counter() - t0
    finally:
        client.close()

    if refined.shape != ref.shape or not np.isin(refined, (False, True)).all():
        raise ValueError("nnInteractive output is not a binary mask on the CT grid")
    refined = refined.astype(bool, copy=False)
    intermediate_dir = case_out / "intermediate_predictions"
    save_binary_nifti(case.images["ct"], after_positive, intermediate_dir / "01_after_positive.nii.gz")
    save_binary_nifti(case.images["ct"], refined, intermediate_dir / "02_after_negative.nii.gz")
    save_binary_nifti(case.images["ct"], refined, refined_path)

    candidate_metrics = mask_metrics(candidate, combined, case.label_id, case.spacing_mm)
    reference_metrics = mask_metrics(ref, combined, case.label_id, case.spacing_mm)
    refined_metrics = mask_metrics(refined, combined, case.label_id, case.spacing_mm)
    model_record["prediction_steps"] = [
        {"step": "positive", "voxels": int(after_positive.sum()),
         "sha256_mask_array": hashlib.sha256(np.packbits(after_positive).tobytes()).hexdigest()},
        {"step": "negative", "voxels": int(refined.sum()),
         "sha256_mask_array": hashlib.sha256(np.packbits(refined).tobytes()).hexdigest()},
    ]
    model_record["inference_seconds"] = prompt_seconds
    model_record["case_seconds"] = time.perf_counter() - started
    model_record["gpu_peak_memory_mb"] = None
    model_record["gpu_memory_note"] = "Remote API does not expose per-request GPU peak memory"
    _write_json(case_out / "provenance_and_prompts.json", model_record)
    visuals = _render_visuals(case, refined, case_out / "visuals")
    row = {
        "case_id": case.case_id, "organ": case.organ, "published_label_id": case.label_id,
        "status": "REVIEW_REQUIRED", "qc_flags": "",
        "shape_ras": json.dumps(list(ref.shape)), "affine_ras": json.dumps(case.images["ct"].affine.tolist()),
        "spacing_mm_ras": json.dumps(list(case.spacing_mm)), "voxel_volume_ml": float(np.prod(case.spacing_mm) / 1000),
        "original_mask_path": str(ref_path), "dartseg_mask_path": str(dart_path), "refined_mask_path": str(refined_path),
        "original_voxels": reference_metrics["voxels"], "dartseg_voxels": candidate_metrics["voxels"],
        "refined_voxels": refined_metrics["voxels"],
        "dice_original_vs_dartseg": dice(ref, candidate), "dice_original_vs_refined": dice(ref, refined),
        "volume_original_ml": reference_metrics["volume_ml"], "volume_dartseg_ml": candidate_metrics["volume_ml"],
        "volume_refined_ml": refined_metrics["volume_ml"],
        "components_original_26": reference_metrics["n_components_26"],
        "components_dartseg_26": candidate_metrics["n_components_26"],
        "components_refined_26": refined_metrics["n_components_26"],
        "overlap_other_label_fraction_original": reference_metrics["overlap_other_label_fraction"],
        "overlap_other_label_fraction_dartseg": candidate_metrics["overlap_other_label_fraction"],
        "overlap_other_label_fraction_refined": refined_metrics["overlap_other_label_fraction"],
        "inference_seconds": prompt_seconds, "case_seconds": model_record["case_seconds"],
        "gpu_peak_memory_mb": "", "qc_status": "REVIEW_REQUIRED",
        "comparison_2d": visuals["2d"], "comparison_3d": visuals["3d"],
    }
    row["qc_flags"] = ";".join([
        flag for flag, condition in (
            ("empty_reference", not ref.any()),
            ("empty_dartseg_candidate", not candidate.any()),
            ("empty_refined_candidate", not refined.any()),
            ("other_label_overlap_in_refined_candidate", bool(refined_metrics["overlap_other_label_voxels"])),
            ("refined_equals_dartseg", np.array_equal(refined, candidate)),
        ) if condition
    ])
    report = [
        f"# {case.case_id} — {case.organ} refinement pilot",
        "", "Status: REVIEW_REQUIRED. This is an automated candidate, not approved anatomy.", "",
        f"- Prompts: positive IJK {prompt_log['positive']['ijk_ras_array']}; negative IJK {prompt_log['negative']['ijk_ras_array']}.",
        f"- Mask voxels: original {reference_metrics['voxels']}; DartSeg {candidate_metrics['voxels']}; refined {refined_metrics['voxels']}.",
        f"- Dice vs original: DartSeg {row['dice_original_vs_dartseg']}; refined {row['dice_original_vs_refined']}.",
        f"- Volume mL: original {reference_metrics['volume_ml']:.4f}; DartSeg {candidate_metrics['volume_ml']:.4f}; refined {refined_metrics['volume_ml']:.4f}.",
        f"- 26-connected components: original {reference_metrics['n_components_26']}; DartSeg {candidate_metrics['n_components_26']}; refined {refined_metrics['n_components_26']}.",
        f"- Refined overlap with non-target combined labels: {refined_metrics['overlap_other_label_voxels']} voxels.",
        f"- QC flags: {row['qc_flags'] or 'none'}.",
        "- Dice is agreement with the existing reference, not evidence of anatomical correctness.",
    ]
    (case_out / "case_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    return row


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--manifest", type=Path, default=V14_MANIFEST)
    parser.add_argument("--pilot-metrics", type=Path, default=PILOT_METRICS)
    parser.add_argument("--server-url", default=os.environ.get("NNINTERACTIVE_SERVER_URL", "http://127.0.0.1:1527"))
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        inputs = resolve_inputs(args.manifest, args.pilot_metrics)
        cases = [load_case(c, o, inputs[(c, o)]) for c, o in PAIRS]
    except Exception as exc:
        parser.exit(2, f"Input preflight failed: {type(exc).__name__}: {exc}\n")
    for case in cases:
        print(f"GRID OK {case.case_id}/{case.organ}: RAS shape={case.images['ct'].shape[:3]}, "
              f"spacing_mm={case.spacing_mm}, units={case.units}")
    available, capability = probe_service(args.server_url)
    print(f"nnInteractive package: installed; endpoint status: {'available' if available else capability['status']}")
    baseline_supported = supports_baseline_refinement(capability)
    if available:
        print(f"Server capability keys: {', '.join(sorted(capability))}")
        print(f"Initial-label support advertised: {baseline_supported}")
        print(f"Checkpoint identity: {capability.get('checkpoint_sha256', 'not exposed by remote API')}")
    if args.preflight_only:
        return 0 if available and baseline_supported else 2
    if not available:
        print("Pilot not started: local nnInteractive service is unavailable; no weights downloaded and no output masks written.")
        return 2
    if not baseline_supported:
        print("Pilot not started: server does not advertise initial-label input; baseline refinement is unsupported.")
        return 2
    if args.out.exists():
        raise FileExistsError(f"Refusing to overwrite output root: {args.out}")
    args.out.mkdir(parents=True)
    rows = []
    errors = []
    started = time.perf_counter()
    for case in cases:
        try:
            rows.append(run_case(case, args.out, args.server_url, capability))
            print(f"Completed {case.case_id}/{case.organ}: {rows[-1]['case_seconds']:.2f}s; REVIEW_REQUIRED")
        except Exception as exc:
            errors.append({"case_id": case.case_id, "organ": case.organ,
                           "status": f"failed_{type(exc).__name__}", "message": str(exc)})
            print(f"Failed {case.case_id}/{case.organ}: {type(exc).__name__}: {exc}")
    if rows:
        fieldnames = list(rows[0])
        with (args.out / "refinement_metrics.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
    _write_json(args.out / "failures.json", errors)
    _write_json(args.out / "run_summary.json", {
        "requested_pairs": [list(x) for x in PAIRS], "successful_pairs": len(rows),
        "failed_pairs": errors, "total_seconds": time.perf_counter() - started,
        "nninteractive": capability, "interpretation": "Dice agreement is not anatomical correctness",
    })
    return 0 if len(rows) == len(PAIRS) else 2


if __name__ == "__main__":
    raise SystemExit(main())

