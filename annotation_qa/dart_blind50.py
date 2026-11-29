"""DART-Seg blind-50 runner. Default mode validates inputs without loading a model or running inference.

The case-ID crosswalk is loaded privately from sample_KEY.csv; its group column is
never accessed. Inference outputs and logs use blind IDs only. Reviewer data are
joined to metric tables only after inference has completed.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import nibabel as nib
import numpy as np
from nibabel.processing import resample_from_to
from scipy import ndimage

PROMPTS = ("stomach", "colon", "left lung", "right lung")
PROMPT_TO_STRUCTURE = {
    "stomach": "stomach", "colon": "colon",
    "left lung": "lung_left", "right lung": "lung_right",
}
MAIN_PROMPTS = ("stomach", "colon")
LUNG_PROMPTS = ("left lung", "right lung")
MASK_NAMES = ("stomach", "colon", "lung_left", "lung_right")
KEY_FIELDS = ("blind_id", "case_id")

@dataclass(frozen=True)
class ManifestRow:
    blind_id: str
    case_id: str


def read_private_manifest(path: Path) -> list[ManifestRow]:
    """Read only blind_id and case_id columns; the group column is never selected."""
    rows: list[ManifestRow] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        try:
            blind_index, case_index = header.index("blind_id"), header.index("case_id")
        except ValueError as exc:
            raise ValueError("sample_KEY.csv must contain blind_id and case_id") from exc
        for raw in reader:
            if len(raw) <= max(blind_index, case_index):
                raise ValueError("Manifest contains a short row")
            blind_id, case_id = raw[blind_index].strip(), raw[case_index].strip()
            if not blind_id or not case_id:
                raise ValueError("Manifest contains a blank blind_id or case_id")
            rows.append(ManifestRow(blind_id, case_id))
    if len(rows) != 50 or len({r.blind_id for r in rows}) != 50 or len({r.case_id for r in rows}) != 50:
        raise ValueError("Expected exactly 50 unique blind IDs and 50 unique case IDs")
    if any(not (len(r.blind_id) == 4 and r.blind_id.startswith("B") and r.blind_id[1:].isdigit())
           for r in rows):
        raise ValueError("Manifest contains an invalid blind ID")
    if any(not (r.case_id.startswith("PanTS_") and len(r.case_id) == 14 and r.case_id[6:].isdigit())
           for r in rows):
        raise ValueError("Manifest contains an invalid case ID")
    return rows


def select_manifest(rows: list[ManifestRow], limit: int | None = None) -> list[ManifestRow]:
    """Select a stable manifest prefix; None preserves the full-cohort default."""
    manifest = list(rows)
    if limit is None:
        return manifest
    if isinstance(limit, bool) or limit < 1:
        raise ValueError("--limit must be a positive integer")
    if limit > len(manifest):
        raise ValueError(f"--limit must be between 1 and {len(manifest)}")
    return manifest[:limit]


def canonical(path: Path):
    return nib.as_closest_canonical(nib.load(str(path)))


def grid_matches(a, b, atol: float = 1e-4) -> bool:
    return tuple(a.shape[:3]) == tuple(b.shape[:3]) and np.allclose(
        a.affine, b.affine, rtol=0.0, atol=atol
    )


def align_prediction(mask: np.ndarray, affine: np.ndarray, reference) -> tuple[np.ndarray, bool]:
    data = np.asarray(mask, dtype=np.uint8)
    if data.ndim != 3:
        raise ValueError("Prediction is not a 3D mask")
    if data.shape == tuple(reference.shape[:3]) and np.allclose(
        affine, reference.affine, rtol=0.0, atol=1e-4
    ):
        return data > 0, False
    source = nib.Nifti1Image(data, affine)
    aligned = resample_from_to(source, (reference.shape[:3], reference.affine), order=0)
    return np.asanyarray(aligned.dataobj) > 0, True


def dice_or_status(prediction: np.ndarray, reference: np.ndarray) -> tuple[float | None, str]:
    """An empty reference is not assessable; it can never receive Dice=1."""
    pred = np.asarray(prediction, dtype=bool)
    ref = np.asarray(reference, dtype=bool)
    if pred.shape != ref.shape:
        raise ValueError(f"Dice grid shape mismatch: {pred.shape} != {ref.shape}")
    if not ref.any():
        return None, "not_assessable"
    if not pred.any():
        return 0.0, "empty_prediction"
    return 2.0 * int(np.count_nonzero(pred & ref)) / (int(pred.sum()) + int(ref.sum())), "ok"


def expected_output_counts(rows: Iterable[ManifestRow]) -> tuple[int, int, int]:
    n = len(list(rows))
    return n, n * len(PROMPTS), n * 2


def validate_expected_counts(manifest_rows, predictions, main_metrics, lung_metrics) -> None:
    n_ct, n_pred, n_organ = expected_output_counts(manifest_rows)
    if len(predictions) != n_pred or len(main_metrics) != n_organ or len(lung_metrics) != n_organ:
        raise ValueError(f"Expected {n_ct} CTs, {n_pred} predictions, and {n_organ} rows in each metric table")
    pred_keys = [(r["blind_id"], r["structure"]) for r in predictions]
    main_keys = [(r["blind_id"], r["organ"]) for r in main_metrics]
    lung_keys = [(r["blind_id"], r["lung_side"]) for r in lung_metrics]
    expected_preds = {(r.blind_id, s) for r in manifest_rows for s in MASK_NAMES}
    expected_main = {(r.blind_id, organ) for r in manifest_rows for organ in MAIN_PROMPTS}
    expected_lung = {(r.blind_id, side) for r in manifest_rows for side in ("left", "right")}
    if len(set(pred_keys)) != n_pred or set(pred_keys) != expected_preds:
        raise ValueError("Prediction keys are missing, duplicated, or unexpected")
    if len(set(main_keys)) != n_organ or set(main_keys) != expected_main:
        raise ValueError("Stomach/colon metric keys are missing, duplicated, or unexpected")
    if len(set(lung_keys)) != n_organ or set(lung_keys) != expected_lung:
        raise ValueError("Lung metric keys are missing, duplicated, or unexpected")


def _label_path(label_root: Path, case_id: str, structure: str) -> Path:
    return label_root / case_id / "segmentations" / f"{structure}.nii.gz"


def validate_data(manifest, ct_root: Path, label_root: Path) -> dict:
    failures: list[str] = []
    checked_cts = checked_masks = 0
    empty_refs = {name: 0 for name in MASK_NAMES}
    empty_ref_blinds = {name: [] for name in MASK_NAMES}
    for row in manifest:
        ct_path = ct_root / f"{row.blind_id}.nii.gz"
        try:
            ct_img = canonical(ct_path)
            if len(ct_img.shape) != 3:
                raise ValueError("CT is not 3D")
            checked_cts += 1
        except Exception as exc:
            failures.append(f"{row.blind_id}\tct_unreadable\t{type(exc).__name__}: {str(exc).replace(row.case_id, row.blind_id)}")
            continue
        for structure in MASK_NAMES:
            path = _label_path(label_root, row.case_id, structure)
            try:
                label_img = canonical(path)
                if len(label_img.shape) != 3:
                    raise ValueError("reference mask is not 3D")
                checked_masks += 1
                if not grid_matches(ct_img, label_img):
                    failures.append(f"{row.blind_id}\t{structure}_grid_mismatch\tshape/affine differs")
                if not np.any(np.asanyarray(label_img.dataobj) > 0):
                    empty_refs[structure] += 1
                    empty_ref_blinds[structure].append(row.blind_id)
            except Exception as exc:
                failures.append(f"{row.blind_id}\t{structure}_unreadable\t{type(exc).__name__}: {str(exc).replace(row.case_id, row.blind_id)}")
    return {"ct_count": checked_cts, "reference_count": checked_masks,
            "empty_refs": empty_refs, "empty_ref_blinds": empty_ref_blinds, "failures": failures}


def validate_model_assets(model_dir: Path) -> list[str]:
    required = ("dart_seg.py", "model.safetensors", "config.json", "prompts.txt", "text_bank.npz")
    missing = [name for name in required if not (model_dir / name).is_file()]
    if missing:
        raise FileNotFoundError("Local DART-Seg files missing: " + ", ".join(missing))
    prompt_text = (model_dir / "prompts.txt").read_text(encoding="utf-8").lower().splitlines()
    available = {line.strip() for line in prompt_text if line.strip()}
    missing_prompts = [p for p in PROMPTS if p not in available]
    if missing_prompts:
        raise ValueError("Required prompts missing from local prompts.txt: " + ", ".join(missing_prompts))
    return list(PROMPTS)


def run_dry_run(args, manifest: list[ManifestRow] | None = None) -> int:
    manifest = manifest if manifest is not None else select_manifest(read_private_manifest(args.key), args.limit)
    prompts = validate_model_assets(args.model)
    checked = validate_data(manifest, args.ct_root, args.label_root)
    n = len(manifest)
    print("DRY RUN ONLY: model inference was not started.")
    print(f"Manifest rows selected: {n} (of 50); CTs readable: {checked['ct_count']}/{n}")
    print(f"Reference masks readable: {checked['reference_count']}/{4 * n}; prompts verified: {len(prompts)}/4")
    print("Empty reference masks: " + ", ".join(f"{k}={v}" for k, v in checked["empty_refs"].items()))
    selected_blinds = {r.blind_id for r in manifest}
    left_empty = checked["empty_ref_blinds"]["lung_left"]
    if "B015" in selected_blinds and left_empty != ["B015"]:
        print("Unexpected empty left-lung reference set for selected B015.")
        return 2
    if "B015" not in selected_blinds and left_empty:
        print("Unexpected empty left-lung reference in selected subset.")
        return 2
    if "B015" in selected_blinds:
        print("B015 left-lung reference: not_assessable (empty mask).")
    print(f"Expected outputs: {4 * n} predictions, {2 * n} stomach/colon metrics, {2 * n} lung metrics")
    if checked["failures"]:
        print(f"Dry-run issues: {len(checked['failures'])}")
        for item in checked["failures"]:
            print(item)
        return 2
    print(f"Geometry: all {4 * n} reference grids match their corresponding CT after RAS canonicalization.")
    print(f"Output root reserved for a later explicit --run: {args.out}")
    return 0


def _read_review_files(review_path: Path, supplement_path: Path, manifest: list[ManifestRow]) -> tuple[dict, dict]:
    valid_blind = {r.blind_id for r in manifest}
    review_rows = _read_csv_dicts(review_path)
    review = {r["blind_id"]: r for r in review_rows}
    if len(review_rows) != 50 or len(review) != 50 or set(review) != valid_blind:
        raise ValueError("sample_blind.csv does not contain exactly one row for each blind ID")
    supplement_rows = _read_csv_dicts(supplement_path)
    supplements = {r["blind_id"]: r for r in supplement_rows}
    if len(supplement_rows) != 12 or len(supplements) != 12:
        raise ValueError("Review supplement must contain 12 unique blind IDs")
    case_by_blind = {m.blind_id: m.case_id for m in manifest}
    for blind_id, row in supplements.items():
        if blind_id not in case_by_blind or row.get("case_id") != case_by_blind[blind_id]:
            raise ValueError("Review supplement mapping mismatch")
    return review, supplements


def _read_csv_dicts(path: Path) -> list[dict]:
    """Read UTF-8 (with optional BOM), falling back to Windows-1252."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="cp1252")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def _append_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        f.flush()


def _load_ref(label_root: Path, case_id: str, structure: str):
    img = canonical(_label_path(label_root, case_id, structure))
    return img, np.asanyarray(img.dataobj) > 0


def _metric(blind_id, organ, prediction, ref_img, ref, seconds, resampled, reviewer=None, supplement=None, key_field="organ"):
    dice, status = dice_or_status(prediction, ref)
    row = {
        "blind_id": blind_id, key_field: organ,
        "reference_voxels": int(ref.sum()), "prediction_voxels": int(prediction.sum()),
        "dice": "" if dice is None else dice, "metric_status": status,
        "prediction_resampled_to_reference": bool(resampled), "case_inference_seconds": seconds,
    }
    if reviewer is not None:
        for key in ("stomach_ok", "colon_ok", "lung_ok", "error_type", "confidence", "notes"):
            row[key] = reviewer.get(key, "")
    if supplement is not None:
        for key in ("colon_mask_defect", "lung_label_on_bowel", "review_confidence", "review_basis"):
            row[key] = supplement.get(key, "")
    return row


def metric_failure_row(blind_id, key_field, key_value, reference_empty, failure_status, seconds):
    """Keep empty references not_assessable even when another stage fails."""
    return {
        "blind_id": blind_id,
        key_field: key_value,
        "reference_voxels": 0 if reference_empty else "",
        "prediction_voxels": "",
        "dice": "",
        "metric_status": "not_assessable" if reference_empty else failure_status,
        "prediction_resampled_to_reference": "",
        "case_inference_seconds": seconds,
    }


def _run_inference(args, manifest, prompts, empty_ref_blinds, reviewer_manifest=None):
    total_start = time.perf_counter()
    import torch
    sys.path.insert(0, str(args.model.resolve()))
    from dart_seg import DartSeg

    if args.device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable")
    device = "cuda" if args.device == "cuda" or (args.device == "auto" and torch.cuda.is_available()) else "cpu"
    model = DartSeg.from_pretrained(str(args.model.resolve()), device=device)
    if set(prompts) - set(model.prompts):
        raise ValueError("Local model does not expose all required prompts")
    pred_root = args.out / "preds"
    prediction_rows, main_rows, lung_rows, error_rows = [], [], [], []
    empty_ids = {name: set(ids) for name, ids in empty_ref_blinds.items()}
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    for row in manifest:
        case_start = time.perf_counter()
        ct_path = args.ct_root / f"{row.blind_id}.nii.gz"
        try:
            # Use the model's existing predict_file preprocessing and four-prompt prediction path.
            predicted, pred_affine = model.predict_file(str(ct_path), list(PROMPTS))
        except Exception as exc:
            elapsed = time.perf_counter() - case_start
            safe_error = str(exc).replace(row.case_id, row.blind_id)
            error_rows.append({"blind_id": row.blind_id, "stage": "inference", "error": f"{type(exc).__name__}: {safe_error}"})
            for prompt in PROMPTS:
                prediction_rows.append({"blind_id": row.blind_id, "structure": PROMPT_TO_STRUCTURE[prompt], "status": "inference_failed", "error": f"{type(exc).__name__}: {str(exc).replace(row.case_id, row.blind_id)}"})
            for organ in MAIN_PROMPTS:
                main_rows.append(metric_failure_row(
                    row.blind_id, "organ", organ, row.blind_id in empty_ids[organ], "inference_failed", elapsed
                ))
            for side, structure in (("left", "lung_left"), ("right", "lung_right")):
                lung_rows.append(metric_failure_row(
                    row.blind_id, "lung_side", side, row.blind_id in empty_ids[structure], "inference_failed", elapsed
                ))
            continue
        elapsed = time.perf_counter() - case_start
        case_preds = {}
        for prompt in PROMPTS:
            structure = PROMPT_TO_STRUCTURE[prompt]
            try:
                ref_img, ref = _load_ref(args.label_root, row.case_id, structure)
                aligned, did_resample = align_prediction(predicted[prompt], pred_affine, ref_img)
                out_path = pred_root / row.blind_id / f"{structure}.nii.gz"
                out_path.parent.mkdir(parents=True, exist_ok=True)
                nib.save(nib.Nifti1Image(aligned.astype(np.uint8), ref_img.affine), str(out_path))
                # Read back to verify NIfTI readability and dimensions.
                saved = canonical(out_path)
                if not grid_matches(saved, ref_img):
                    raise ValueError("saved prediction dimensions do not match reference")
                case_preds[structure] = aligned
                prediction_rows.append({"blind_id": row.blind_id, "structure": structure, "status": "ok", "resampled_to_reference": did_resample, "error": ""})
            except Exception as exc:
                error_rows.append({"blind_id": row.blind_id, "stage": f"prediction_{structure}", "error": f"{type(exc).__name__}: {str(exc).replace(row.case_id, row.blind_id)}"})
                prediction_rows.append({"blind_id": row.blind_id, "structure": structure, "status": "failed", "resampled_to_reference": "", "error": f"{type(exc).__name__}: {str(exc).replace(row.case_id, row.blind_id)}"})
        for organ in MAIN_PROMPTS:
            structure = organ
            try:
                ref_img, ref = _load_ref(args.label_root, row.case_id, structure)
                pred = case_preds.get(structure)
                if pred is None:
                    raise RuntimeError("prediction unavailable")
                resampled = next((p["resampled_to_reference"] for p in prediction_rows if p["blind_id"] == row.blind_id and p["structure"] == structure), False)
                main_rows.append(_metric(row.blind_id, organ, pred, ref_img, ref, elapsed, resampled))
            except Exception as exc:
                error_rows.append({"blind_id": row.blind_id, "stage": f"metric_{organ}", "error": f"{type(exc).__name__}: {str(exc).replace(row.case_id, row.blind_id)}"})
                main_rows.append(metric_failure_row(
                    row.blind_id, "organ", organ, row.blind_id in empty_ids[organ], "failed", elapsed
                ))
        for side, structure in (("left", "lung_left"), ("right", "lung_right")):
            try:
                ref_img, ref = _load_ref(args.label_root, row.case_id, structure)
                pred = case_preds.get(structure)
                if pred is None:
                    raise RuntimeError("prediction unavailable")
                resampled = next((p["resampled_to_reference"] for p in prediction_rows if p["blind_id"] == row.blind_id and p["structure"] == structure), False)
                lung_rows.append(_metric(
                    row.blind_id, side, pred, ref_img, ref, elapsed, resampled, key_field="lung_side"
                ))
            except Exception as exc:
                error_rows.append({"blind_id": row.blind_id, "stage": f"metric_lung_{side}", "error": f"{type(exc).__name__}: {str(exc).replace(row.case_id, row.blind_id)}"})
                lung_rows.append(metric_failure_row(
                    row.blind_id, "lung_side", side, row.blind_id in empty_ids[structure], "failed", elapsed
                ))
    # Reviewer records are joined only after every case has completed inference.
    review, supplement = _read_review_files(args.review, args.supplement, reviewer_manifest or manifest)
    for metric_row in main_rows + lung_rows:
        blind_id = metric_row["blind_id"]
        source = review[blind_id]
        for field in ("stomach_ok", "colon_ok", "lung_ok", "error_type", "confidence", "notes"):
            metric_row[field] = source.get(field, "")
        extra = supplement.get(blind_id, {})
        for field in ("colon_mask_defect", "lung_label_on_bowel", "review_confidence", "review_basis"):
            metric_row[field] = extra.get(field, "")
    total_seconds = time.perf_counter() - total_start
    peak_mb = float(torch.cuda.max_memory_allocated() / (1024 ** 2)) if device == "cuda" else 0.0
    return prediction_rows, main_rows, lung_rows, error_rows, total_seconds, peak_mb, device


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Validate or run DART-Seg on the blinded 50-case review cohort")
    parser.add_argument("--ct-root", type=Path, default=Path(r"D:\PanTS_data\blind_block1001_2000\ct"))
    parser.add_argument("--label-root", type=Path, default=Path(r"D:\PanTS_data\labels"))
    parser.add_argument("--key", type=Path, default=Path(r"D:\PanTS_data\blind_block1001_2000\sample_KEY.csv"))
    parser.add_argument("--review", type=Path, default=Path(r"D:\PanTS_data\blind_block1001_2000\sample_blind.csv"))
    parser.add_argument("--supplement", type=Path, default=Path(r"D:\PanTS_data\blind_block1001_2000\colon_lung_review_supplement.csv"))
    parser.add_argument("--model", type=Path, default=Path(r"D:\PanTS_data\dart_seg"))
    parser.add_argument("--out", type=Path, default=Path(r"D:\PanTS_data\dart_blind50"))
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--limit", type=int, default=None, help="process the first N manifest rows; default processes all 50")
    parser.add_argument("--run", action="store_true", help="run inference; default performs CPU-side validation only")
    args = parser.parse_args(argv)
    full_manifest = read_private_manifest(args.key)
    try:
        manifest = select_manifest(full_manifest, args.limit)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.run:
        return run_dry_run(args, manifest)
    if args.out.exists() and any(args.out.iterdir()):
        parser.error("output directory exists and is not empty; refusing to overwrite")
    prompts = validate_model_assets(args.model)
    checked = validate_data(manifest, args.ct_root, args.label_root)
    if checked["failures"]:
        for failure in checked["failures"]:
            print(failure)
        print("Preflight failed; inference was not started.")
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    predictions, main_rows, lung_rows, errors, total, peak, device = _run_inference(
        args, manifest, prompts, checked["empty_ref_blinds"], full_manifest
    )
    validate_expected_counts(manifest, predictions, main_rows, lung_rows)
    pred_fields = ["blind_id", "structure", "status", "resampled_to_reference", "error"]
    main_fields = ["blind_id", "organ", "reference_voxels", "prediction_voxels", "dice", "metric_status", "prediction_resampled_to_reference", "case_inference_seconds", "stomach_ok", "colon_ok", "lung_ok", "error_type", "confidence", "notes", "colon_mask_defect", "lung_label_on_bowel", "review_confidence", "review_basis"]
    lung_fields = ["blind_id", "lung_side", "reference_voxels", "prediction_voxels", "dice", "metric_status", "prediction_resampled_to_reference", "case_inference_seconds", "stomach_ok", "colon_ok", "lung_ok", "error_type", "confidence", "notes", "colon_mask_defect", "lung_label_on_bowel", "review_confidence", "review_basis"]
    _append_csv(args.out / "predictions.csv", pred_fields, predictions)
    _append_csv(args.out / "stomach_colon_metrics.csv", main_fields, main_rows)
    _append_csv(args.out / "lung_metrics.csv", lung_fields, lung_rows)
    _append_csv(args.out / "errors.csv", ["blind_id", "stage", "error"], errors)
    with (args.out / "run_summary.txt").open("w", encoding="utf-8") as f:
        f.write(f"device={device}\ntotal_runtime_seconds={total:.3f}\ncuda_peak_memory_mb={peak:.3f}\n")
        f.write(f"ct_count={len(manifest)}\npredictions={len(predictions)}\nstomach_colon_metrics={len(main_rows)}\nlung_metrics={len(lung_rows)}\n")
        f.write(f"prediction_failures={sum(r['status'] != 'ok' for r in predictions)}\nerror_rows={len(errors)}\n")
    print(f"Inference completed on {device}; CTs={len(manifest)}, predictions={len(predictions)}, stomach/colon rows={len(main_rows)}, lung rows={len(lung_rows)}")
    print(f"Total runtime seconds={total:.2f}; CUDA peak MB={peak:.1f}; failure rows={len(errors)}")
    return 0 if not errors else 1

if __name__ == "__main__":
    raise SystemExit(main())







