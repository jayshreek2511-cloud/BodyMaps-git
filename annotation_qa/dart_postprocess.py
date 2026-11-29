"""Isolated DART-Seg connected-component postprocessing for saved masks.

This script never loads the segmentation model. It removes 26-connected
components with 3,000 voxels or fewer, saves uint8 masks to a separate folder,
and compares raw and cleaned masks with the matching reference labels.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage

MIN_COMPONENT_VOXELS = 3000
CONNECTIVITY_26 = ndimage.generate_binary_structure(3, 3)
STRUCTURES = ("stomach", "colon", "lung_left", "lung_right")
EXPECTED_BLIND_IDS = tuple(f"B{i:03d}" for i in range(1, 51))


def clean_components(mask: np.ndarray) -> tuple[np.ndarray, dict]:
    """Keep only 26-connected components strictly larger than 3,000 voxels."""
    binary = np.asarray(mask, dtype=bool)
    if binary.ndim != 3:
        raise ValueError(f"Expected a 3D mask, got shape {binary.shape}")
    labels, n_components = ndimage.label(binary, structure=CONNECTIVITY_26)
    counts = np.bincount(labels.ravel(), minlength=n_components + 1)
    component_sizes = counts[1:n_components + 1]
    retained = component_sizes > MIN_COMPONENT_VOXELS
    keep_ids = np.zeros(n_components + 1, dtype=bool)
    keep_ids[1:] = retained
    cleaned = keep_ids[labels].astype(np.uint8)
    original_voxels = int(binary.sum())
    final_voxels = int(cleaned.sum())
    removed_voxels = original_voxels - final_voxels
    stats = {
        "original_voxels": original_voxels,
        "n_components_before": int(n_components),
        "n_components_retained": int(retained.sum()),
        "n_components_removed": int(n_components - retained.sum()),
        "voxels_removed": removed_voxels,
        "percent_removed": 100.0 * removed_voxels / original_voxels if original_voxels else 0.0,
        "final_voxels": final_voxels,
        "empty_after_cleanup": final_voxels == 0,
    }
    return cleaned, stats


def dice_or_not_assessable(prediction: np.ndarray, reference: np.ndarray) -> tuple[float | None, str]:
    pred = np.asarray(prediction, dtype=bool)
    ref = np.asarray(reference, dtype=bool)
    if pred.shape != ref.shape:
        raise ValueError(f"Mask shape mismatch: {pred.shape} != {ref.shape}")
    if not ref.any():
        return None, "not_assessable"
    denominator = int(pred.sum()) + int(ref.sum())
    return (2.0 * int(np.count_nonzero(pred & ref)) / denominator if denominator else 0.0), "ok"


def load_private_mappings(key_csv: Path) -> dict[str, str]:
    """Read only the blind_id and case_id columns; do not select group."""
    with key_csv.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        try:
            blind_index, case_index = header.index("blind_id"), header.index("case_id")
        except ValueError as exc:
            raise ValueError("Key CSV must contain blind_id and case_id") from exc
        mappings = {}
        for row in reader:
            if len(row) <= max(blind_index, case_index):
                raise ValueError("Key CSV contains a short row")
            blind_id, case_id = row[blind_index].strip(), row[case_index].strip()
            if not blind_id or not case_id or blind_id in mappings:
                raise ValueError("Key CSV contains a blank or duplicate mapping")
            mappings[blind_id] = case_id
    return mappings


def validate_prediction_manifest(rows: list[dict], expected_blind_ids=None) -> list[str]:
    """Validate unique (blind_id, structure) rows and return case IDs in stable order."""
    keys = []
    statuses = []
    for row in rows:
        if not {"blind_id", "structure", "status"}.issubset(row):
            raise ValueError("Prediction manifest needs blind_id, structure, and status columns")
        keys.append((row["blind_id"], row["structure"]))
        statuses.append(row["status"])
    blind_ids = sorted({blind_id for blind_id, _ in keys})
    expected_keys = {(blind_id, structure) for blind_id in blind_ids for structure in STRUCTURES}
    if len(set(keys)) != len(keys) or set(keys) != expected_keys:
        raise ValueError("Prediction manifest has missing, duplicate, or unexpected structure rows")
    if any(status != "ok" for status in statuses):
        raise ValueError("Prediction manifest contains non-ok prediction rows")
    if expected_blind_ids is not None and set(blind_ids) != set(expected_blind_ids):
        raise ValueError("Prediction manifest blind-ID set does not match the expected cohort")
    return blind_ids


def read_prediction_manifest(path: Path, expected_blind_ids=None) -> list[str]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    return validate_prediction_manifest(rows, expected_blind_ids)


def build_case_jobs(blind_ids, case_map, raw_root: Path, output_root: Path) -> list[tuple[str, str, Path, Path]]:
    jobs = []
    for blind_id in blind_ids:
        if blind_id not in case_map:
            raise ValueError(f"No private case mapping for {blind_id}")
        jobs.append((blind_id, case_map[blind_id], raw_root / "preds" / blind_id, output_root / "preds" / blind_id))
    return jobs


def load_mask_image(path: Path, canonical: bool = False):
    image = nib.load(str(path))
    if canonical:
        image = nib.as_closest_canonical(image)
    if len(image.shape) != 3:
        raise ValueError(f"Expected a 3D NIfTI mask: {path.name}")
    data = np.asanyarray(image.dataobj)
    values = np.unique(data)
    if not set(values.tolist()).issubset({0, 1}):
        raise ValueError(f"Input mask is not binary: {path.name}")
    return image, data.astype(bool, copy=False)


def geometry_equal(first, second, atol: float = 1e-4) -> bool:
    return (
        tuple(first.shape[:3]) == tuple(second.shape[:3])
        and np.allclose(first.affine, second.affine, rtol=0.0, atol=atol)
        and np.allclose(first.header.get_zooms()[:3], second.header.get_zooms()[:3], rtol=0.0, atol=atol)
    )


def _geometry_fields(original, cleaned) -> dict:
    return {
        "original_dimensions": json.dumps(list(original.shape[:3])),
        "cleaned_dimensions": json.dumps(list(cleaned.shape[:3])),
        "original_affine": json.dumps(original.affine.tolist(), separators=(",", ":")),
        "cleaned_affine": json.dumps(cleaned.affine.tolist(), separators=(",", ":")),
        "original_spacing_mm": json.dumps([float(v) for v in original.header.get_zooms()[:3]]),
        "cleaned_spacing_mm": json.dumps([float(v) for v in cleaned.header.get_zooms()[:3]]),
        "original_orientation": "".join(nib.aff2axcodes(original.affine)),
        "cleaned_orientation": "".join(nib.aff2axcodes(cleaned.affine)),
    }


def _preflight_outputs(out_dir: Path, structures: tuple[str, ...]) -> None:
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"Output directory is not empty; refusing to overwrite: {out_dir}")
    expected = [out_dir / f"{name}.nii.gz" for name in structures] + [out_dir / "dice_comparison.csv"]
    existing = [path.name for path in expected if path.exists()]
    if existing:
        raise FileExistsError("Refusing to overwrite existing output(s): " + ", ".join(existing))


def process_case(raw_dir: Path, label_root: Path, case_id: str, blind_id: str, out_dir: Path, write_comparison: bool = True) -> list[dict]:
    structures = STRUCTURES
    _preflight_outputs(out_dir, structures)
    inputs = {}
    for structure in structures:
        raw_path = raw_dir / f"{structure}.nii.gz"
        reference_path = label_root / case_id / "segmentations" / f"{structure}.nii.gz"
        if not raw_path.is_file() or not reference_path.is_file():
            raise FileNotFoundError(f"Required input missing for {blind_id} {structure}")
        raw_image = nib.load(str(raw_path))
        ref_image = nib.as_closest_canonical(nib.load(str(reference_path)))
        if len(raw_image.shape) != 3 or len(ref_image.shape) != 3:
            raise ValueError(f"Expected 3D raw and reference masks for {blind_id} {structure}")
        raw_canonical = nib.as_closest_canonical(raw_image)
        if not geometry_equal(raw_canonical, ref_image):
            raise ValueError(f"Raw prediction/reference geometry mismatch for {blind_id} {structure}; no resampling performed")
        inputs[structure] = (raw_path, reference_path, raw_image, ref_image)

    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for structure, (raw_path, reference_path, raw_image, ref_image) in inputs.items():
        raw_image, raw_mask = load_mask_image(raw_path)
        ref_image, reference = load_mask_image(reference_path, canonical=True)
        raw_canonical_mask = np.asanyarray(nib.as_closest_canonical(raw_image).dataobj) > 0
        cleaned_mask, stats = clean_components(raw_mask)
        clean_image = nib.Nifti1Image(cleaned_mask, raw_image.affine, header=raw_image.header.copy())
        clean_image.set_data_dtype(np.uint8)
        clean_path = out_dir / f"{structure}.nii.gz"
        nib.save(clean_image, str(clean_path))

        reopened = nib.load(str(clean_path))
        reopened_data = np.asanyarray(reopened.dataobj)
        binary_uint8 = reopened.get_data_dtype() == np.dtype(np.uint8) and set(np.unique(reopened_data).tolist()).issubset({0, 1})
        geometry_preserved = geometry_equal(raw_image, reopened)
        if not binary_uint8 or not geometry_preserved:
            raise RuntimeError(f"Output validation failed for {blind_id} {structure}")

        cleaned_canonical_mask = np.asanyarray(nib.as_closest_canonical(reopened).dataobj) > 0
        raw_dice, ref_status = dice_or_not_assessable(raw_canonical_mask, reference)
        clean_dice, clean_status = dice_or_not_assessable(cleaned_canonical_mask, reference)
        if ref_status == "not_assessable" or clean_status == "not_assessable":
            raw_dice = clean_dice = dice_change = ""
            comparison_status = "not_assessable"
        else:
            dice_change = clean_dice - raw_dice
            comparison_status = "ok"
        row = {
            "blind_id": blind_id,
            "structure": structure,
            "raw_dice": raw_dice,
            "postprocessed_dice": clean_dice,
            "dice_change": dice_change,
            "raw_voxels": stats["original_voxels"],
            "postprocessed_voxels": stats["final_voxels"],
            "voxels_removed": stats["voxels_removed"],
            "percent_removed": stats["percent_removed"],
            "n_components_before": stats["n_components_before"],
            "n_components_retained": stats["n_components_retained"],
            "n_components_removed": stats["n_components_removed"],
            "empty_after_cleanup": stats["empty_after_cleanup"],
            "reference_status": comparison_status,
            "binary_uint8": binary_uint8,
            "geometry_preserved": geometry_preserved,
            **_geometry_fields(raw_image, reopened),
        }
        rows.append(row)
        print(
            f"{blind_id} {structure}: voxels {stats['original_voxels']} -> {stats['final_voxels']}; "
            f"components {stats['n_components_before']} -> {stats['n_components_retained']} retained, "
            f"{stats['n_components_removed']} removed; removed={stats['voxels_removed']} "
            f"({stats['percent_removed']:.4f}%); empty={stats['empty_after_cleanup']}; "
            f"raw_dice={raw_dice}; postprocessed_dice={clean_dice}; status={comparison_status}"
        )
        print(
            f"  dims={row['original_dimensions']} -> {row['cleaned_dimensions']}; "
            f"spacing={row['original_spacing_mm']} -> {row['cleaned_spacing_mm']}; "
            f"orientation={row['original_orientation']} -> {row['cleaned_orientation']}; "
            f"geometry_preserved={geometry_preserved}; binary_uint8={binary_uint8}"
        )

    if write_comparison:
        csv_path = out_dir / "dice_comparison.csv"
        with csv_path.open("x", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f"Comparison CSV: {csv_path}")
    return rows


def validate_case_headers(jobs, label_root: Path) -> int:
    checked = 0
    for blind_id, case_id, raw_dir, _ in jobs:
        for structure in STRUCTURES:
            raw_path = raw_dir / f"{structure}.nii.gz"
            reference_path = label_root / case_id / "segmentations" / f"{structure}.nii.gz"
            if not raw_path.is_file() or not reference_path.is_file():
                raise FileNotFoundError(f"Required input missing for {blind_id} {structure}")
            raw_image = nib.as_closest_canonical(nib.load(str(raw_path)))
            ref_image = nib.as_closest_canonical(nib.load(str(reference_path)))
            if len(raw_image.shape) != 3 or len(ref_image.shape) != 3 or not geometry_equal(raw_image, ref_image):
                raise ValueError(f"Grid/header mismatch for {blind_id} {structure}; no resampling performed")
            checked += 1
    return checked


def run_manifest(blind_ids, case_map, raw_root: Path, label_root: Path, output_root: Path, run: bool = False) -> list[dict]:
    raw_root = raw_root.resolve()
    output_root = output_root.resolve()
    if output_root == raw_root or output_root.is_relative_to(raw_root):
        raise ValueError("Output root must be separate from and outside the raw prediction tree")
    if output_root.exists() and any(output_root.iterdir()):
        raise FileExistsError(f"Output root is not empty; refusing to overwrite: {output_root}")
    jobs = build_case_jobs(blind_ids, case_map, raw_root, output_root)
    checked = validate_case_headers(jobs, label_root)
    print(f"Preflight passed: {len(jobs)} cases, {checked} raw/reference mask pairs; no resampling performed.")
    if not run:
        print(f"Dry run only. Cleaned outputs would be written under: {output_root}")
        return []

    rows = []
    for blind_id, case_id, raw_dir, case_out in jobs:
        rows.extend(process_case(raw_dir, label_root, case_id, blind_id, case_out, write_comparison=False))
    if len(rows) != len(jobs) * len(STRUCTURES):
        raise ValueError("Postprocessing result count does not match the case manifest")
    csv_path = output_root / "dice_comparison.csv"
    with csv_path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} comparison rows to {csv_path}")
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Apply isolated DART-Seg component cleanup to benchmark predictions")
    parser.add_argument("--raw-root", type=Path, default=Path(r"D:\PanTS_data\dart_blind50_full_raw"))
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--label-root", type=Path, default=Path(r"D:\PanTS_data\labels"))
    parser.add_argument("--key-csv", type=Path, default=Path(r"D:\PanTS_data\blind_block1001_2000\sample_KEY.csv"))
    parser.add_argument("--out-root", type=Path, default=Path(r"D:\PanTS_data\dart_blind50_full_postprocessed"))
    parser.add_argument("--run", action="store_true", help="process all 50 cases; default performs header-only preflight")
    args = parser.parse_args(argv)
    manifest_path = args.manifest or (args.raw_root / "predictions.csv")
    blind_ids = read_prediction_manifest(manifest_path, EXPECTED_BLIND_IDS)
    case_map = load_private_mappings(args.key_csv)
    if set(case_map) != set(blind_ids):
        parser.error("Private key CSV blind IDs do not match the prediction manifest")
    run_manifest(blind_ids, case_map, args.raw_root, args.label_root, args.out_root, run=args.run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
