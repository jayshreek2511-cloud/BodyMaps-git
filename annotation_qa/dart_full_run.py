"""Resumable full-cohort DART-Seg runner; qualification mode is limited to ten cases.

This module reuses inference and I/O helpers from dart_pilot_a.py and the RAS,
Dice, component and cleanup helpers from dart_abc_ras_pilot.py. The local
DART-Seg model is loaded from safetensors only; no download path is used.
"""
from __future__ import annotations
import argparse, csv, math, os, sys, time
from pathlib import Path
from typing import Mapping, Sequence

import nibabel as nib
import numpy as np

from dart_pilot_a import (
    component_stats, gpu_peak_mb, output_mask,
)
from dart_abc_ras_pilot import (
    canonical_array_and_affine, clean_mask, component_count, dice,
    grids_match, hd95_mm,
)
from ct_stream_all import SHARDS

ROOT = Path(r"D:\PanTS_data")
INVENTORY_DEFAULT = ROOT / "full_pantsmini_inventory_verified" / "dataset_inventory.csv"
LABELS_DEFAULT = ROOT / "labels"
CT_ROOT_DEFAULT = ROOT / "ct_all"
HEADER_CHECK_DEFAULT = CT_ROOT_DEFAULT / "ct_label_header_check.csv"
MODEL_DEFAULT = ROOT / "dart_seg"
OUT_DEFAULT = ROOT / "dart_full"
QUAL_OUT = ROOT / "dart_full_qualification"
PILOT_RAW = ROOT / "dart_pilot_a" / "preds"
ORGANS = ("stomach", "colon")
PROMPTS = ("stomach", "colon")
ATOL = 1e-4
METRIC_FIELDS = (
    "case_id", "organ", "status", "message", "voxel_volume_ml", "label_ml",
    "raw_ml", "clean_ml", "dice_raw", "dice_clean", "volume_ratio_raw",
    "n_components_label", "n_components_raw", "n_components_clean",
    "voxels_removed", "largest_component_fraction_raw",
    "fraction_of_raw_pred_inside_label_lungs", "fraction_of_label_inside_raw_pred",
    "cleanup_emptied_prediction", "seconds", "hd95_raw_mm", "hd95_clean_mm",
    "existing_prediction_identical", "dice_vs_existing", "comparison_status",
)
DONE_STATUSES = {"ok", "not_assessable", "prediction_empty", "grid_mismatch", "error", "ct_unavailable"}

class GridMismatchError(ValueError):
    pass

def read_inventory(path: Path, labels_root: Path = LABELS_DEFAULT) -> dict[str, dict]:
    rows = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"case_id", "stomach_path", "colon_path"}.issubset(reader.fieldnames or ()):
            raise ValueError("verified inventory must contain case_id, stomach_path and colon_path")
        for row in reader:
            cid = str(row["case_id"]).strip()
            if not cid.startswith("PanTS_") or cid in rows:
                raise ValueError(f"invalid or duplicate inventory case ID: {cid}")
            refs = {o: Path(str(row.get(f"{o}_path", "")).strip()) for o in ORGANS}
            lungs = {
                "lung_left": Path(labels_root) / cid / "segmentations" / "lung_left.nii.gz",
                "lung_right": Path(labels_root) / cid / "segmentations" / "lung_right.nii.gz",
            }
            rows[cid] = {"refs": refs, "lungs": lungs, "inventory": row}
    if len(rows) != 9901:
        raise ValueError(f"verified inventory must have 9,901 cases; found {len(rows)}")
    return rows

def read_header_check(path: Path) -> dict[str, str]:
    if not Path(path).is_file():
        return {}
    result = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"case_id", "error"}.issubset(reader.fieldnames or ()):
            raise ValueError("ct_label_header_check.csv must contain case_id and error columns")
        for row in reader:
            cid = str(row["case_id"]).strip()
            if cid in result:
                raise ValueError(f"duplicate CT header-check row: {cid}")
            result[cid] = str(row.get("error", "")).strip()
    return result

def read_ct_stream_status(path: Path) -> dict[str, dict[str,str]]:
    result={}
    with Path(path).open(encoding="utf-8-sig",newline="") as stream:
        reader=csv.DictReader(stream)
        needed={"case_id","status","ct_path","geometry_status","message"}
        if needed-set(reader.fieldnames or ()):
            raise ValueError("ct_stream_all.csv is missing required status columns")
        for row in reader:
            cid=str(row.get("case_id","")).strip()
            if not cid or cid in result:
                raise ValueError(f"blank or duplicate CT stream status case: {cid}")
            result[cid]=row
    return result

def load_cases_file(path: Path) -> dict[str, tuple[str, ...]]:
    """Load selected pairs; legacy case-only lists still select both organs."""
    p = Path(path)
    if p.suffix.lower() == ".csv":
        with p.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if "case_id" not in (reader.fieldnames or ()):
                raise ValueError("cases CSV must have a case_id column")
            has_organ = "organ" in (reader.fieldnames or ())
            selected = {}
            pairs = set()
            for row in reader:
                cid = str(row.get("case_id", "")).strip()
                if not cid:
                    continue
                excluded_status = str(row.get("status_v2", "")).strip().lower() in {
                    "provisional_ok", "not_assessable",
                }
                if has_organ:
                    organ = str(row.get("organ", "")).strip().lower()
                    if organ not in ORGANS:
                        raise ValueError(f"invalid organ for {cid}: {organ or '<blank>'}; expected stomach or colon")
                    organs = (organ,)
                else:
                    organs = ORGANS
                for organ in organs:
                    pair = (cid, organ)
                    if pair in pairs:
                        raise ValueError(f"duplicate case_id/organ pair in cases CSV: {pair}")
                    pairs.add(pair)
                    if not excluded_status:
                        selected.setdefault(cid, set()).add(organ)
        return {
            cid: tuple(organ for organ in ORGANS if organ in selected[cid])
            for cid in sorted(selected, key=lambda value: int(value.split("_")[-1]))
        }
    else:
        ids = [line.strip() for line in p.read_text(encoding="utf-8-sig").splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    if len(ids) != len(set(ids)):
        raise ValueError("cases file contains duplicate case IDs")
    return {
        cid: ORGANS
        for cid in sorted(ids, key=lambda value: int(value.split("_")[-1]))
    }

def pending_organs(case_id: str, selected_organs: Sequence[str],
                   done_pairs: set[tuple[str, str]]) -> tuple[str, ...]:
    """Return selected case-organ pairs not yet recorded in metrics."""
    return tuple(organ for organ in selected_organs if (case_id, organ) not in done_pairs)

def all_organs_for_cases(case_ids: Sequence[str]) -> dict[str, tuple[str, ...]]:
    """Retain legacy archive and qualification behavior: both prompts per case."""
    return {cid: ORGANS for cid in case_ids}

def cases_from_archive(index: int, inventory: Mapping[str, dict]) -> list[str]:
    if not 0 <= index < len(SHARDS):
        raise ValueError("--archive-index must be in 0..9")
    shard = SHARDS[index]
    # Use the verified first/last membership recorded in ct_stream_all.py.
    return sorted((cid for cid in inventory
                   if shard.first <= int(cid.split("_")[1]) <= shard.last),
                  key=lambda cid: int(cid.split("_")[1]))

def candidate_organs_in_archive(
    index: int, case_organs: Mapping[str, Sequence[str]], inventory: Mapping[str, dict],
) -> dict[str, tuple[str, ...]]:
    """Restrict candidate pairs to one verified archive's case membership."""
    archive_cases = set(cases_from_archive(index, inventory))
    return {
        cid: tuple(organ for organ in ORGANS if organ in case_organs[cid])
        for cid in sorted(case_organs, key=lambda value: int(value.split("_")[-1]))
        if cid in archive_cases
    }

def read_done_pairs(path: Path) -> set[tuple[str, str]]:
    if not Path(path).is_file():
        return set()
    done = set()
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"case_id", "organ", "status"}.issubset(reader.fieldnames or ()):
            raise ValueError("existing metrics.csv has an incompatible schema")
        for row in reader:
            key = (str(row["case_id"]).strip(), str(row["organ"]).strip())
            if key in done:
                raise ValueError(f"duplicate metrics row: {key}")
            done.add(key)
    return done

def require_same_grid(ct_img, organ_images: Mapping[str, object]) -> None:
    for name, img in organ_images.items():
        if not grids_match(ct_img, img, atol=ATOL):
            raise GridMismatchError(f"{name} shape/affine mismatch after RAS canonicalization (tol={ATOL})")

def _empty_row(case_id: str, organ: str, status: str, message: str, seconds: float = 0.0) -> dict:
    row = {name: "" for name in METRIC_FIELDS}
    row.update(case_id=case_id, organ=organ, status=status, message=message, seconds=seconds,
               cleanup_emptied_prediction=False, existing_prediction_identical="",
               dice_vs_existing="", comparison_status="")
    return row

def metrics_for_masks(
    case_id: str,
    organ: str,
    label: np.ndarray,
    raw: np.ndarray,
    clean: np.ndarray,
    spacing: Sequence[float],
    lung_union: np.ndarray | None,
    seconds: float,
    hd95: bool = False,
    lung_unavailable_reason: str = "",
) -> dict:
    """Build metrics; Dice stays independent of optional lung-overlap evidence."""
    label = np.asarray(label, dtype=bool)
    raw = np.asarray(raw, dtype=bool)
    clean = np.asarray(clean, dtype=bool)
    if not (label.shape == raw.shape == clean.shape):
        raise ValueError("metrics masks do not share one grid")
    if lung_union is not None:
        lung_union = np.asarray(lung_union, dtype=bool)
        if lung_union.shape != raw.shape:
            raise ValueError("lung mask does not share the prediction grid")
    elif not lung_unavailable_reason:
        lung_unavailable_reason = "lung masks unavailable"
    n_label, n_raw = int(label.sum()), int(raw.sum())
    n_clean = int(clean.sum())
    voxel_ml = float(np.prod(np.asarray(spacing, dtype=float))) / 1000.0
    count_label = component_count(label)
    count_raw, largest = component_stats(raw)
    count_clean = component_count(clean)
    intersection = int(np.count_nonzero(label & raw))
    raw_lung = int(np.count_nonzero(raw & lung_union)) if lung_union is not None else None
    cleanup_emptied = n_raw > 0 and n_clean == 0
    row = {
        "case_id": case_id, "organ": organ, "status": "ok",
        "message": (f"lung overlap unavailable: {lung_unavailable_reason}" if lung_unavailable_reason else ""),
        "voxel_volume_ml": voxel_ml,
        "label_ml": n_label * voxel_ml, "raw_ml": n_raw * voxel_ml,
        "clean_ml": n_clean * voxel_ml,
        "dice_raw": "", "dice_clean": "",
        "volume_ratio_raw": (n_raw / n_label) if n_label else "",
        "n_components_label": count_label, "n_components_raw": count_raw,
        "n_components_clean": count_clean,
        "voxels_removed": n_raw - n_clean,
        "largest_component_fraction_raw": largest,
        "fraction_of_raw_pred_inside_label_lungs": (
            (raw_lung / n_raw) if n_raw and raw_lung is not None else ""
        ),
        "fraction_of_label_inside_raw_pred": (intersection / n_label) if n_label else "",
        "cleanup_emptied_prediction": cleanup_emptied, "seconds": seconds,
        "hd95_raw_mm": "", "hd95_clean_mm": "",
        "existing_prediction_identical": "", "dice_vs_existing": "",
        "comparison_status": "",
    }
    if n_label == 0:
        row["status"] = "not_assessable"
        row["message"] = "empty reference mask; no annotation judgment assigned"
        if lung_unavailable_reason:
            row["message"] += f"; lung overlap unavailable: {lung_unavailable_reason}"
        return row
    if n_raw == 0:
        row["status"] = "prediction_empty"
        row["message"] = "raw prediction is empty"
        if lung_unavailable_reason:
            row["message"] += f"; lung overlap unavailable: {lung_unavailable_reason}"
        return row
    row["dice_raw"] = dice(raw, label)[0]
    if n_clean == 0:
        row["status"] = "prediction_empty"
        row["message"] = "cleanup removed every component from a non-empty raw prediction"
        if lung_unavailable_reason:
            row["message"] += f"; lung overlap unavailable: {lung_unavailable_reason}"
        if hd95:
            row["hd95_raw_mm"] = hd95_mm(raw, label, spacing)
        return row
    row["dice_clean"] = dice(clean, label)[0]
    if hd95:
        row["hd95_raw_mm"] = hd95_mm(raw, label, spacing)
        row["hd95_clean_mm"] = hd95_mm(clean, label, spacing)
    return row

def _safe_write_raw(path: Path, mask: np.ndarray, affine: np.ndarray) -> None:
    if path.exists():
        raise FileExistsError(f"raw prediction already exists; refusing overwrite: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".tmp.{os.getpid()}.{time.time_ns()}.nii.gz"
    try:
        output_mask(temp, np.asarray(mask, dtype=np.uint8), affine)
        os.rename(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def _save_or_verify_mask(path: Path, mask: np.ndarray, affine: np.ndarray) -> None:
    """Save a binary mask exclusively, or accept only an identical existing file."""
    mask=np.asarray(mask,dtype=np.uint8)
    if not path.exists():
        _safe_write_raw(path,mask,affine)
        return
    old_img,old,_=canonical_array_and_affine(nib.load(str(path)))
    new_img=nib.Nifti1Image(mask,affine)
    new_img,new,_=canonical_array_and_affine(new_img)
    if not grids_match(old_img,new_img,atol=ATOL) or not np.array_equal(np.asarray(old)>0,np.asarray(new)>0):
        raise FileExistsError(f"existing prediction differs; left untouched: {path}")

def _append_rows(path: Path, rows: Sequence[dict]) -> None:
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=METRIC_FIELDS, extrasaction="ignore")
        if new:
            writer.writeheader()
        writer.writerows(rows)
        stream.flush()
        os.fsync(stream.fileno())

def _persist_case_rows(metrics_path: Path, errors_path: Path, rows: Sequence[dict]) -> None:
    """Durably append metrics, then log every case-level error row."""
    if rows:
        _append_rows(metrics_path, rows)
    for row in rows:
        if row["status"] in {"error", "grid_mismatch", "prediction_empty", "ct_unavailable"}:
            _append_error(errors_path, row["case_id"], row["status"], row["message"])

def _append_error(path: Path, case_id: str, stage: str, message: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(f"{case_id}\t{stage}\t{message.replace(chr(9), ' ')}\n")
        stream.flush()
        os.fsync(stream.fileno())

def _read_case(case_id: str, ct_path: Path, inventory_row: dict,
               selected_organs: Sequence[str] = ORGANS) -> dict:
    ct_img, ct, _ = canonical_array_and_affine(nib.load(str(ct_path)))
    if ct.ndim != 3:
        raise ValueError(f"CT is not 3D: {ct.shape}")
    ref_images, labels = {}, {}
    for organ in selected_organs:
        ref_path = inventory_row["refs"][organ]
        if not ref_path.is_file():
            raise FileNotFoundError(f"missing selected {organ} reference for {case_id}: {ref_path}")
        img, arr, _ = canonical_array_and_affine(nib.load(str(ref_path)))
        ref_images[organ], labels[organ] = img, np.asarray(arr) > 0
    # CT-to-selected-organ alignment is required for inference and Dice.
    require_same_grid(ct_img, ref_images)

    # Lung labels only support an auxiliary overlap metric. Use that metric
    # only when both masks are readable and share the CT grid; never fake zeros.
    lung_images, lungs, lung_issues = {}, {}, []
    for lung in ("lung_left", "lung_right"):
        path = inventory_row["lungs"][lung]
        if not path.is_file():
            lung_issues.append(f"{lung} missing ({path})")
            continue
        try:
            img, arr, _ = canonical_array_and_affine(nib.load(str(path)))
        except Exception as exc:
            lung_issues.append(f"{lung} unreadable ({type(exc).__name__}: {exc})")
            continue
        if not grids_match(ct_img, img, atol=ATOL):
            lung_issues.append(f"{lung} grid mismatch against CT")
            continue
        lung_images[lung], lungs[lung] = img, np.asarray(arr) > 0
    if lung_issues:
        lung_union = None
        lung_unavailable_reason = "; ".join(lung_issues)
    else:
        lung_union = lungs["lung_left"] | lungs["lung_right"]
        lung_unavailable_reason = ""
    return {"ct_img": ct_img, "ct": np.asarray(ct), "labels": labels,
            "ref_images": ref_images, "lungs": lungs, "lung_union": lung_union,
            "lung_unavailable_reason": lung_unavailable_reason}

def _existing_prediction(case_id: str, organ: str) -> Path:
    return PILOT_RAW / case_id / f"{organ}.nii.gz"

def _compare_existing(path: Path, raw: np.ndarray, affine: np.ndarray) -> tuple[str, str, str]:
    if not path.is_file():
        return "", "", "missing_existing_raw"
    old_img, old, _ = canonical_array_and_affine(nib.load(str(path)))
    new_img = nib.Nifti1Image(np.asarray(raw, dtype=np.uint8), affine)
    new_img, new, _ = canonical_array_and_affine(new_img)
    if not grids_match(old_img, new_img, atol=ATOL):
        return "", "", "grid_mismatch"
    old, new = np.asarray(old) > 0, np.asarray(new) > 0
    return str(bool(np.array_equal(old, new))), dice(old, new)[0], "compared"

def _ready_ct_all(ct_root: Path, header_rows: Mapping[str, str], case_id: str) -> tuple[Path | None, str]:
    path = ct_root / case_id / "ct.nii.gz"
    if not path.is_file():
        return None, f"CT not present: {path}"
    if case_id not in header_rows:
        return None, f"no ct_label_header_check.csv row for {case_id}"
    if header_rows[case_id]:
        return None, f"CT header check error for {case_id}: {header_rows[case_id]}"
    return path, ""

def _ready_ct_inventory(inventory_row: Mapping[str, str]) -> tuple[Path | None, str]:
    """Use only a verified inventory path explicitly marked as a readable CT."""
    raw_path = str(inventory_row.get("ct_path", "")).strip()
    if not raw_path:
        return None, "inventory ct_path is missing"
    readable = str(inventory_row.get("ct_header_readable", "")).strip().lower()
    if readable not in {"true", "1", "yes", "readable"}:
        return None, f"inventory ct_header_readable is not affirmative: {readable or 'blank'}"
    path = Path(raw_path)
    if not path.is_file():
        return None, f"inventory CT file does not exist: {path}"
    return path, ""

def _ready_ct_stream(ct_root: Path, rows: Mapping[str,dict], case_id: str) -> tuple[Path | None,str]:
    row=rows.get(case_id)
    if row is None:
        return None,"case has no row in ct_stream_all.csv"
    if row.get("status") not in {"downloaded_valid","reused_verified","skipped_valid"}:
        return None,f"CT stream status is {row.get('status') or 'blank'}: {row.get('message','')}"
    expected=(Path(ct_root)/case_id/"ct.nii.gz").resolve()
    recorded=Path(str(row.get("ct_path","")).strip())
    if not str(row.get("ct_path","")).strip() or recorded.resolve()!=expected:
        return None,"CT stream path does not match configured CT root"
    if row.get("geometry_status")!="ras_grid_matches_stomach_and_colon":
        return None,f"CT stream geometry is not verified: {row.get('geometry_status','')}"
    if not expected.is_file():
        return None,f"validated CT file is missing: {expected}"
    return expected,""

def select_inventory_ct_cases(
    case_ids: Sequence[str], inventory: Mapping[str, dict], limit: int | None = None,
) -> tuple[list[str], dict[str, Path], list[tuple[str, str]], int]:
    """Filter all cases first, then apply limit in numeric dataset order."""
    ordered = sorted(case_ids, key=lambda cid: int(cid.split("_")[1]))
    eligible, ct_paths, skipped = [], {}, []
    for cid in ordered:
        row = inventory[cid].get("inventory", inventory[cid])
        path, reason = _ready_ct_inventory(row)
        if path is None:
            skipped.append((cid, reason))
        else:
            eligible.append(cid)
            ct_paths[cid] = path
    if limit is not None:
        eligible = eligible[:limit]
    selected = eligible
    return selected, {cid: ct_paths[cid] for cid in selected}, skipped, len(ct_paths)

def select_qualification_cases(inventory: Mapping[str, dict], limit: int = 10) -> tuple[list[str], dict[str, Path], list[str]]:
    """Choose sorted Pilot A cases with old raw predictions and verified inventory CTs."""
    selected, ct_paths, rejected = [], {}, []
    for cid in sorted(inventory, key=lambda x: int(x.split("_")[1])):
        ct = Path(str(inventory[cid]["inventory"].get("ct_path", "")).strip())
        old_paths = [_existing_prediction(cid, organ) for organ in ORGANS]
        missing = [str(p) for p in [ct, *old_paths] if not p.is_file()]
        if missing:
            rejected.append(f"{cid}: missing " + "; ".join(missing))
            continue
        try:
            _read_case(cid, ct, inventory[cid])
            for organ, old in zip(ORGANS, old_paths):
                oi, _, _ = canonical_array_and_affine(nib.load(str(old)))
                ri, _, _ = canonical_array_and_affine(nib.load(str(inventory[cid]["refs"][organ])))
                if not grids_match(oi, ri, atol=ATOL):
                    raise GridMismatchError(f"existing {organ} prediction mismatch: {old}")
        except Exception as exc:
            rejected.append(f"{cid}: {type(exc).__name__}: {exc}")
            continue
        selected.append(cid)
        ct_paths[cid] = ct
        if len(selected) == limit:
            return selected, ct_paths, rejected
    raise RuntimeError(
        f"Only {len(selected)} qualification cases have existing raw predictions and validated CT/reference grids; "
        f"need {limit}. Rejected/missing examples: " + " | ".join(rejected[:20])
    )

def _model(model_dir: Path, prompts= PROMPTS):
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable; no inference was run")
    if not model_dir.is_dir():
        raise FileNotFoundError(f"Local DART model directory missing: {model_dir}")
    if not (model_dir / "model.safetensors").is_file():
        raise FileNotFoundError("model.safetensors is required; refusing any model.pt/torch.load fallback")
    sys.path.insert(0, str(model_dir))
    from dart_seg import DartSeg
    model = DartSeg.from_pretrained(str(model_dir), device="cuda")
    missing = set(prompts) - set(model.prompts)
    if missing:
        raise ValueError(f"Local DART model lacks required prompts: {sorted(missing)}")
    return model, torch

def _one_case(case_id: str, ct_path: Path, inv_row: dict, model, torch,
              out: Path, done_pairs: set, hd95: bool, qualification: bool,
              selected_organs: Sequence[str] = ORGANS) -> list[dict]:
    # Validate the CT and selected organ-reference grids before inference.
    try:
        loaded = _read_case(case_id, ct_path, inv_row, selected_organs)
    except GridMismatchError as exc:
        return [_empty_row(case_id, organ, "grid_mismatch", str(exc)) for organ in selected_organs]
    except Exception as exc:
        return [_empty_row(case_id, organ, "error", f"{type(exc).__name__}: {exc}")
                for organ in selected_organs]
    started = time.perf_counter()
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    try:
        masks, pred_affine = model.predict_file(str(ct_path), list(selected_organs))
        torch.cuda.synchronize()
    except Exception as exc:
        sec = time.perf_counter() - started
        msg = f"{type(exc).__name__}: {exc}"
        return [_empty_row(case_id, organ, "error", msg, sec) for organ in selected_organs]
    seconds = time.perf_counter() - started
    ct_img = loaded["ct_img"]
    results = []
    for organ in selected_organs:
        if (case_id, organ) in done_pairs:
            continue
        try:
            raw_in = np.asarray(masks[organ]) > 0
            pred_img = nib.Nifti1Image(raw_in.astype(np.uint8), np.asarray(pred_affine))
            pred_img, raw, _ = canonical_array_and_affine(pred_img)
            if not grids_match(ct_img, pred_img, atol=ATOL):
                raise GridMismatchError(f"prediction {organ} shape/affine mismatch against CT")
            label_img = loaded["ref_images"][organ]
            if not grids_match(ct_img, label_img, atol=ATOL):
                raise GridMismatchError(f"{organ} label shape/affine mismatch against CT")
            raw = np.asarray(raw) > 0
            clean_u8, _, _, vox_removed = clean_mask(raw)
            clean = np.asarray(clean_u8) > 0
            spacing = tuple(float(x) for x in ct_img.header.get_zooms()[:3])
            row = metrics_for_masks(
                case_id, organ, loaded["labels"][organ], raw, clean, spacing,
                loaded["lung_union"], seconds, hd95,
                loaded.get("lung_unavailable_reason", ""),
            )
            raw_path = out / "raw" / case_id / f"{organ}.nii.gz"
            if raw_path.exists():
                # Recovery after a crash between prediction save and metrics append:
                # reuse only if the existing raw output is on-grid and identical.
                old_img, old, _ = canonical_array_and_affine(nib.load(str(raw_path)))
                if not grids_match(old_img, pred_img, atol=ATOL) or not np.array_equal(np.asarray(old) > 0, raw):
                    raise FileExistsError(f"existing raw output differs; left untouched: {raw_path}")
            else:
                _safe_write_raw(raw_path, raw.astype(np.uint8), ct_img.affine)
            if not qualification:
                clean_path=out / "postprocessed" / case_id / f"{organ}.nii.gz"
                _save_or_verify_mask(clean_path,clean.astype(np.uint8),ct_img.affine)
            if row["status"] == "ok" and not np.isfinite(float(row["dice_raw"])):
                raise ValueError("non-finite raw Dice")
            if qualification:
                same, cmp_dice, cmp_status = _compare_existing(_existing_prediction(case_id, organ), raw, pred_affine)
                row["existing_prediction_identical"] = same
                row["dice_vs_existing"] = cmp_dice
                row["comparison_status"] = cmp_status
            results.append(row)
        except GridMismatchError as exc:
            results.append(_empty_row(case_id, organ, "grid_mismatch", str(exc), seconds))
        except Exception as exc:
            results.append(_empty_row(case_id, organ, "error", f"{type(exc).__name__}: {exc}", seconds))
    return results

def _log_unready(errors: Path, cid: str, message: str) -> None:
    _append_error(errors, cid, "not_ready", message)

def read_metric_status(path: Path) -> dict[tuple[str,str],str]:
    if not Path(path).is_file(): return {}
    result={}
    with Path(path).open(encoding="utf-8-sig",newline="") as stream:
        reader=csv.DictReader(stream)
        if not {"case_id","organ","status"}.issubset(reader.fieldnames or ()):
            raise ValueError("existing metrics.csv has an incompatible schema")
        for row in reader:
            key=(str(row["case_id"]).strip(),str(row["organ"]).strip())
            if key in result: raise ValueError(f"duplicate metrics row: {key}")
            result[key]=str(row.get("status","")).strip()
    return result

def _summary_rows(target_pairs: set[tuple[str,str]], statuses: Mapping[tuple[str,str],str]) -> list[dict]:
    rows=[]
    for organ in (*ORGANS,"all"):
        targets={pair for pair in target_pairs if organ=="all" or pair[1]==organ}
        present={pair:statuses[pair] for pair in targets if pair in statuses}
        vals=list(present.values())
        failed=sum(s in {"error","grid_mismatch","prediction_empty","ct_unavailable"} for s in vals)
        completed=sum(s!="ct_unavailable" for s in vals)
        rows.append({
            "organ":organ,"candidate_pairs":len(targets),"completed_pairs":completed,
            "successful_pairs":sum(s=="ok" for s in vals),"failed_pairs":failed,
            "ct_unavailable_pairs":sum(s=="ct_unavailable" for s in vals),
            "not_assessable_pairs":sum(s=="not_assessable" for s in vals),
            "pending_pairs":len(targets)-completed,
        })
    return rows

def write_final_summary(path: Path, target_pairs: set[tuple[str,str]],
                        statuses: Mapping[tuple[str,str],str]) -> None:
    fields=("organ","candidate_pairs","completed_pairs","successful_pairs","failed_pairs",
            "ct_unavailable_pairs","not_assessable_pairs","pending_pairs")
    temp=Path(path).with_name(Path(path).name+f".tmp.{os.getpid()}.{time.time_ns()}")
    with temp.open("x",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        writer.writerows(_summary_rows(target_pairs,statuses));stream.flush();os.fsync(stream.fileno())
    os.replace(temp,path)

def progress_line(total: int, statuses: Mapping[tuple[str,str],str], target_pairs: set[tuple[str,str]],
                  skipped_before: int, run_completed: int, started: float) -> str:
    relevant={k:v for k,v in statuses.items() if k in target_pairs}
    completed=sum(s!="ct_unavailable" for s in relevant.values())
    success=sum(s=="ok" for s in relevant.values())
    failed=sum(s in {"error","grid_mismatch","prediction_empty","ct_unavailable"} for s in relevant.values())
    skipped=skipped_before+sum(s=="not_assessable" for s in relevant.values())
    elapsed=time.perf_counter()-started
    rate=run_completed/elapsed if elapsed else 0.0
    return (f"{completed} / {total} completed | successful={success} failed={failed} skipped={skipped} "
            f"remaining={max(0,total-completed)} unavailable_ct={sum(s=='ct_unavailable' for s in relevant.values())} "
            f"elapsed={elapsed/60:.1f} min rate={rate:.2f} organ rows/s")

def run(args: argparse.Namespace) -> int:
    import torch
    inv = read_inventory(args.inventory, args.labels_root)
    out = Path(args.out) if args.out else (QUAL_OUT if args.qualification else OUT_DEFAULT)
    if args.qualification:
        if args.limit != 10:
            raise ValueError("qualification mode is authorized for exactly --limit 10")
        if out.resolve() != QUAL_OUT.resolve():
            raise ValueError(f"qualification outputs must be in {QUAL_OUT}")
        cases, ct_paths, rejected = select_qualification_cases(inv, 10)
        case_organs = all_organs_for_cases(cases)
        global_case_organs = case_organs.copy()
        print("Qualification cases (existing Pilot A raw predictions + verified inventory CTs):")
        for cid in cases:
            print(f"  {cid}: {ct_paths[cid]}")
        print(f"Other candidate cases skipped after validation: {len(rejected)}")
    else:
        if not args.cases_file and args.archive_index is None:
            raise ValueError("provide --cases-file and/or --archive-index")
        if args.cases_file:
            global_case_organs = load_cases_file(args.cases_file)
            unknown = sorted(set(global_case_organs) - set(inv))
            if unknown:
                raise ValueError(f"case list contains IDs absent from verified inventory: {unknown[:10]}")
            if args.archive_index is not None:
                case_organs = candidate_organs_in_archive(args.archive_index, global_case_organs, inv)
            else:
                case_organs = global_case_organs.copy()
            cases = list(case_organs)
        else:
            cases = cases_from_archive(args.archive_index, inv)
            case_organs = all_organs_for_cases(cases)
            global_case_organs = case_organs.copy()
        unknown = sorted(set(cases) - set(inv))
        if unknown:
            raise ValueError(f"case list contains IDs absent from verified inventory: {unknown[:10]}")
        if args.ct_stream_status and args.use_inventory_ct_paths:
            raise ValueError("use only one CT source: --ct-stream-status or --use-inventory-ct-paths")
        ct_paths = {}
        not_ready = []
        requested_cases=sorted(cases,key=lambda x:int(x.split("_")[1]))
        if args.ct_stream_status:
            stream_rows=read_ct_stream_status(args.ct_stream_status)
            eligible=[]
            for cid in requested_cases:
                path,reason=_ready_ct_stream(args.ct_root,stream_rows,cid)
                if path:
                    ct_paths[cid]=path;eligible.append(cid)
                else:
                    not_ready.append((cid,reason))
            if args.limit is not None:
                if args.limit<=0: raise ValueError("--limit must be positive")
                eligible=eligible[:args.limit]
                ct_paths={cid:ct_paths[cid] for cid in eligible}
            cases=eligible
        elif args.use_inventory_ct_paths:
            cases, ct_paths, not_ready, eligible_count = select_inventory_ct_cases(
                requested_cases, inv, args.limit
            )
            over_limit = max(0, eligible_count - len(cases))
            print(f"Inventory CT selection: eligible={eligible_count}; selected={len(cases)}; "
                  f"skipped={len(not_ready) + over_limit} "
                  f"(unready={len(not_ready)}, over_limit={over_limit})")
        else:
            cases = sorted(cases, key=lambda x: int(x.split("_")[1]))
            if args.limit is not None:
                if args.limit <= 0:
                    raise ValueError("--limit must be positive")
                cases = cases[:args.limit]
            header = read_header_check(args.header_check)
            for cid in cases:
                path, reason = _ready_ct_all(args.ct_root, header, cid)
                if path:
                    ct_paths[cid] = path
                else:
                    not_ready.append((cid, reason))
            for cid, reason in not_ready:
                print(f"NOT READY {cid}: {reason}")
    if args.qualification and out.exists() and any(out.iterdir()) and not args.resume:
        raise FileExistsError(f"qualification output is non-empty; use --resume or select a new approved output: {out}")
    metrics = out / "metrics.csv"
    errors = out / "errors.log"
    if metrics.exists() and not args.resume:
        raise FileExistsError(f"{metrics} exists; use --resume to avoid duplicate rows")
    if out.exists() and not args.resume and any(out.iterdir()):
        raise FileExistsError(f"output directory is non-empty; refusing to overwrite: {out}")
    statuses=read_metric_status(metrics) if args.resume else {}
    done_pairs=set(statuses)
    target_pairs={(cid,organ) for cid,organs in global_case_organs.items() for organ in organs}
    target_total=len(target_pairs)
    skipped_before=len(target_pairs & done_pairs)
    out.mkdir(parents=True, exist_ok=True)
    total_start = time.perf_counter()
    run_completed=0
    completed_now=sum(status!="ct_unavailable" for pair,status in statuses.items() if pair in target_pairs)
    next_report=(completed_now//100+1)*100
    print(progress_line(target_total,statuses,target_pairs,skipped_before,run_completed,total_start),flush=True)

    def persist_progress_row(row):
        nonlocal run_completed,next_report
        _persist_case_rows(metrics,errors,[row])
        key=(row["case_id"],row["organ"])
        statuses[key]=row["status"];done_pairs.add(key)
        if row["status"]!="ct_unavailable":
            run_completed+=1
            completed=sum(status!="ct_unavailable" for pair,status in statuses.items() if pair in target_pairs)
            if not args.qualification and completed>=next_report:
                print(progress_line(target_total,statuses,target_pairs,skipped_before,run_completed,total_start),flush=True)
                next_report+=100

    # Missing, failed or invalid CTs get explicit per-organ rows and never enter inference.
    for cid,reason in not_ready:
        for organ in case_organs.get(cid,()):
            key=(cid,organ)
            if key not in done_pairs:
                persist_progress_row(_empty_row(cid,organ,"ct_unavailable",reason))

    ready=[cid for cid in cases if cid in ct_paths]
    pending_cases=[]
    for cid in ready:
        pending=pending_organs(cid,case_organs[cid],done_pairs)
        if pending: pending_cases.append((cid,pending))
    model=None
    if pending_cases:
        model,torch=_model(args.model_dir)
    processed_cases=0
    for cid,pending in pending_cases:
        rows = _one_case(cid, ct_paths[cid], inv[cid], model, torch, out,
                         done_pairs, args.hd95, args.qualification, pending)
        for row in rows:
            persist_progress_row(row)
        if args.qualification:
            processed_cases+=1
            elapsed_case=time.perf_counter()-total_start
            if processed_cases%100==0 or processed_cases==len(pending_cases):
                print(f"Progress: done={processed_cases}/{len(pending_cases)}; elapsed={elapsed_case/60:.2f} min; "
                      f"{elapsed_case/processed_cases:.2f} sec/case; CUDA peak={gpu_peak_mb(torch):.1f} MiB")
            for row in rows:
                print(f"QUAL {cid} {row['organ']}: status={row['status']}; "
                      f"dice_raw={row['dice_raw']}; identical_existing={row['existing_prediction_identical']}; "
                      f"dice_vs_existing={row['dice_vs_existing']}; seconds={row['seconds']}")
    elapsed = time.perf_counter() - total_start
    if model is not None:
        print(f"CUDA peak memory: {gpu_peak_mb(torch):.1f} MiB",flush=True)
    if not args.qualification:
        print(progress_line(target_total,statuses,target_pairs,skipped_before,run_completed,total_start),flush=True)
        write_final_summary(out/"final_summary.csv",target_pairs,statuses)
    summary = out / "run_summary.txt"
    denominator=processed_cases if args.qualification else run_completed
    rate = elapsed / denominator if denominator else math.nan
    projection = rate * 9901 if denominator else math.nan
    summary.write_text(
        f"cases_processed={denominator}\nseconds_elapsed={elapsed:.6f}\n"
        f"seconds_per_processed_case={rate:.6f}\nestimated_seconds_for_9901={projection:.3f}\n"
        f"estimate_hours_for_9901={projection/3600:.4f}\nqualification={args.qualification}\n",
        encoding="utf-8",
    )
    if args.qualification:
        print(f"Qualification elapsed: {elapsed:.2f}s; {rate:.2f}s/case; "
              f"estimated 9,901-case runtime: {projection/3600:.2f}h (estimate only).")
    return 0 if args.qualification else (2 if any(status in {"error","grid_mismatch","prediction_empty","ct_unavailable"}
                    for pair,status in statuses.items() if pair in target_pairs) else 0
    )

def build_parser():
    parser = argparse.ArgumentParser(description="Resumable local DART-Seg stomach/colon cohort runner")
    parser.add_argument("--cases-file", type=Path)
    parser.add_argument("--archive-index", type=int, choices=range(10))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--inventory", type=Path, default=INVENTORY_DEFAULT)
    parser.add_argument("--ct-root", type=Path, default=CT_ROOT_DEFAULT)
    parser.add_argument("--header-check", type=Path, default=HEADER_CHECK_DEFAULT)
    parser.add_argument("--ct-stream-status",type=Path,
                        help="use validated per-case paths/statuses from ct_stream_all.csv")
    parser.add_argument("--use-inventory-ct-paths", action="store_true",
                        help="for normal runs, use readable CT paths from the verified inventory")
    parser.add_argument("--labels-root", type=Path, default=LABELS_DEFAULT)
    parser.add_argument("--model-dir", type=Path, default=MODEL_DEFAULT)
    parser.add_argument("--hd95", action="store_true", help="compute optional HD95 metrics; default off")
    parser.add_argument("--qualification", action="store_true",
                        help="run exactly 10 eligible cases already having Pilot A raw predictions")
    return parser

def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive")
    if args.qualification and (args.cases_file or args.archive_index is not None):
        parser.error("--qualification cannot be combined with --cases-file/--archive-index")
    try:
        return run(args)
    except KeyboardInterrupt:
        print("Interrupted; metrics rows already flushed remain resumable.")
        return 130
    except Exception as exc:
        print(f"Run setup failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
