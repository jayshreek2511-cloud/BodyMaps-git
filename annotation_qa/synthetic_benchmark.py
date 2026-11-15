"""Synthetic corruption benchmark for frozen Stage 0 A/Z scoring."""
from __future__ import annotations

import argparse
import csv
import math
import multiprocessing as mp
import os
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import ndimage
from sklearn.ensemble import IsolationForest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from config import (ISOLATION_CONTAMINATION, ISOLATION_RANDOM_STATE,
                    ISOLATION_TOP_FRACTION, LABEL_IDS, PERCENTILE_ANOMALY)
from features import extract_features
from io_utils import load_nifti
from score_stage0 import numeric_features, percentile

FEATURES_CSV = Path(r"D:\PanTS_data\features_all.csv")
SCORES_CSV = Path(r"D:\PanTS_data\scored_all.csv")
LABEL_ROOT = Path(r"D:\PanTS_data\labels")
OUT_DIR = Path(r"D:\PanTS_data\synthetic_benchmark_v4")
ORGANS = ("colon", "stomach")
VARIANTS = ("V_base", "V_A2a", "V_A2b")
CORRUPTIONS = (
    "erode_3mm", "dilate_5mm", "delete_top_25pct_z", "delete_chunk_20pct",
    "add_2_spheres_r10mm", "translate_15mm", "leak_neighbor_labels_15mm",
)
REMOVE_A2A = {
    "overlap_top1_label", "overlap_top2_label",
    "shape_x", "shape_y", "shape_z", "spacing_x", "spacing_y", "spacing_z",
}
NEIGHBOR_LABEL_IDS = {14, 24, 12, 13, 17}
# Lung IDs are intentionally absent from the allowed leakage label set.
HIGHER_ABNORMAL = {
    "n_components", "n_small_fragments", "fragment_volume_fraction",
    "overlap_other_labels_fraction", "overlap_top1_fraction",
    "overlap_top2_fraction", "holes_fraction", "contact_other_pair_organ_fraction",
}
LOWER_ABNORMAL = {"largest_component_fraction"}
OUTPUT_NAMES = (
    "benchmark_metrics.csv", "single_feature_auc.csv", "frozen_cohort_stats.csv",
    "clean_sample.csv", "case_scores.csv", "synthetic_benchmark_report.txt",
)
A_CUTOFF = float(PERCENTILE_ANOMALY)
Z_CUTOFF = 1.0 - float(ISOLATION_TOP_FRACTION)
BOOTSTRAP_RESAMPLES = 1000
BOOTSTRAP_SEED = 42


def refuse_existing_outputs(paths):
    existing = [str(p) for p in paths if Path(p).exists()]
    if existing:
        raise FileExistsError("Refusing to overwrite existing output(s): " + ", ".join(existing))


def _to_bool(value):
    if pd.isna(value):
        return False
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    return str(value).strip().lower() in ("true", "1", "yes")


def _matrix_from_rows(rows, names):
    return np.asarray([[float(row.get(name) or 0.0) for name in names] for row in rows], dtype=float)


def _variant_names(base_names):
    return {
        "V_base": list(base_names),
        "V_A2a": [name for name in base_names if name not in REMOVE_A2A],
        "V_A2b": [name for name in base_names if name not in REMOVE_A2A],
    }


def freeze_variant(matrix, names, variant):
    """Freeze cohort median/MAD/scale and an IsolationForest for one organ/variant."""
    x = np.asarray(matrix, dtype=float)
    median = np.median(x, axis=0)
    mad = np.median(np.abs(x - median), axis=0)
    fallback_scale = 1.2533 * np.mean(np.abs(x - median), axis=0)
    scale = mad.copy()
    active = np.ones(len(names), dtype=bool)
    if variant == "V_A2b":
        zero = mad == 0
        scale[zero] = fallback_scale[zero]
        active[zero & (fallback_scale == 0)] = False
    else:
        scale = np.where(mad > 0, mad, 1e-12)
    active_names = [n for n, keep in zip(names, active) if keep]
    active_idx = np.flatnonzero(active)
    if active_idx.size == 0:
        raise ValueError(f"{variant}: no features remain")
    active_scale = scale[active]
    rz = 0.6745 * (x[:, active] - median[active]) / active_scale
    n_top = min(5, rz.shape[1])
    a_raw = np.mean(np.sort(np.abs(rz), axis=1)[:, -n_top:], axis=1)
    model = IsolationForest(
        contamination=ISOLATION_CONTAMINATION,
        random_state=ISOLATION_RANDOM_STATE,
        n_estimators=200,
    )
    active_x = x[:, active]
    model.fit(active_x)
    z_raw = -model.decision_function(active_x)
    a_pct = percentile(a_raw)
    z_pct = percentile(z_raw)
    return {
        "variant": variant, "names": active_names, "active_idx": active_idx,
        "median": median[active], "mad": mad[active],
        "fallback_scale": fallback_scale[active], "scale": active_scale,
        "raw_a": a_raw, "raw_z": z_raw, "pct_a": a_pct, "pct_z": z_pct,
        "flag_a": a_pct >= A_CUTOFF, "flag_z": z_pct >= Z_CUTOFF,
        "model": model, "active_x": active_x,
        "all_names": list(names), "all_median": median, "all_mad": mad,
        "all_fallback_scale": fallback_scale, "all_scale": scale,
        "all_active": active,
    }


def score_one(features, frozen):
    """Score one feature dictionary against frozen cohort statistics/model."""
    all_x = np.asarray([float(features.get(n, 0.0) or 0.0) for n in frozen["all_names"]], dtype=float)
    x = all_x[frozen["active_idx"]]
    rz = 0.6745 * (x - frozen["median"]) / frozen["scale"]
    top_n = min(5, rz.size)
    a_raw = float(np.mean(np.sort(np.abs(rz))[-top_n:]))
    z_raw = float(-frozen["model"].decision_function(x.reshape(1, -1))[0])
    a_pct = _reference_percentile(frozen["raw_a"], a_raw)
    z_pct = _reference_percentile(frozen["raw_z"], z_raw)
    return {"a_raw": a_raw, "z_raw": z_raw, "a_pct": a_pct, "z_pct": z_pct,
            "a_flag": a_pct >= A_CUTOFF, "z_flag": z_pct >= Z_CUTOFF}


def _reference_percentile(reference, value):
    """Percentile location of a synthetic value in the fixed clean reference."""
    ordered = np.sort(np.asarray(reference, dtype=float), kind="mergesort")
    if len(ordered) < 2:
        return 0.0
    rank = int(np.searchsorted(ordered, value, side="right") - 1)
    return float(np.clip(rank / (len(ordered) - 1), 0.0, 1.0))


def _bbox(mask):
    where = np.nonzero(mask)
    if not where[0].size:
        return None
    return tuple((int(c.min()), int(c.max()) + 1) for c in where)


def _rng_seed(case_id, organ, corruption, seed):
    suffix = int(str(case_id).split("_")[-1])
    return int(seed + suffix * 101 + (0 if organ == "colon" else 17) + CORRUPTIONS.index(corruption) * 100003)


def _box_chunk(mask, rng, fraction=0.20):
    out = np.asarray(mask, dtype=bool).copy()
    box = _bbox(out)
    if box is None:
        return out
    target = max(1, int(round(out.sum() * fraction)))
    dims = np.asarray([hi - lo for lo, hi in box], dtype=int)
    center = np.asarray([rng.integers(lo, hi) for lo, hi in box], dtype=int)
    best_mask = np.zeros(out.shape, dtype=bool)
    best_diff = out.sum()
    for factor in np.linspace(0.03, 1.5, 100):
        size = np.maximum(1, np.ceil(dims * factor).astype(int))
        lo = np.maximum(np.asarray([b[0] for b in box]), center - size // 2)
        hi = np.minimum(np.asarray([b[1] for b in box]), lo + size)
        lo = np.maximum(np.asarray([b[0] for b in box]), hi - size)
        slices = tuple(slice(int(lo[i]), int(hi[i])) for i in range(3))
        cut = np.zeros(out.shape, dtype=bool)
        cut[slices] = True
        cut &= out
        diff = abs(int(cut.sum()) - target)
        if diff < best_diff:
            best_mask, best_diff = cut, diff
        if diff == 0:
            break
    out[best_mask] = False
    return out


def _add_spheres(mask, combined, spacing, rng, radius_mm=10.0):
    out = np.asarray(mask, dtype=bool).copy()
    body = _bbox(np.asarray(combined) != 0)
    if body is None:
        raise ValueError("cannot place spheres: combined label volume is empty")
    shape = np.asarray(out.shape)
    spacing = np.asarray(spacing, dtype=float)
    rad_vox = np.ceil(radius_mm / spacing).astype(int)
    body_lo = np.asarray([x[0] for x in body]); body_hi = np.asarray([x[1] for x in body])
    offset_grid = np.indices(tuple(2 * rad_vox + 1), dtype=int).reshape(3, -1).T - rad_vox
    inside_sphere = np.sum((offset_grid * spacing) ** 2, axis=1) <= radius_mm ** 2
    offsets = offset_grid[inside_sphere]
    dist = ndimage.distance_transform_edt(~out, sampling=spacing)
    chosen_centers = []
    candidates = []
    for allow_label_overlap in (False, True):
        for _ in range(2500):
            lo = body_lo + rad_vox
            hi = body_hi - rad_vox - 1
            if np.any(hi < lo):
                break
            center = np.asarray([rng.integers(lo[i], hi[i] + 1) for i in range(3)], dtype=int)
            d = float(dist[tuple(center)])
            if not 40.0 <= d <= 80.0:
                continue
            if any(np.linalg.norm((center - prev) * spacing) < 2 * radius_mm for prev in chosen_centers):
                continue
            pts = center + offsets
            if np.any(pts < 0) or np.any(pts >= shape):
                continue
            # The complete sphere must remain inside the nonzero-label bounding box.
            if np.any(pts < body_lo) or np.any(pts >= body_hi):
                continue
            overlaps = np.asarray(combined)[pts[:, 0], pts[:, 1], pts[:, 2]] != 0
            if overlaps.any() and not allow_label_overlap:
                continue
            candidates.append(center)
            chosen_centers.append(center)
            if len(chosen_centers) == 2:
                break
        if len(chosen_centers) == 2:
            break
    if len(chosen_centers) < 2:
        raise ValueError(f"could not place two 10-mm spheres 40-80 mm from mask inside body bbox; placed {len(chosen_centers)}")
    for center in chosen_centers:
        pts = center + offsets
        out[pts[:, 0], pts[:, 1], pts[:, 2]] = True
    return out


def apply_corruption(mask, corruption, spacing, combined, rng):
    """Apply one deterministic mask corruption in physical RAS coordinates."""
    mask = np.asarray(mask, dtype=bool)
    spacing = tuple(float(x) for x in spacing)
    if corruption == "erode_3mm":
        return ndimage.distance_transform_edt(mask, sampling=spacing) > 3.0
    if corruption == "dilate_5mm":
        return ndimage.distance_transform_edt(~mask, sampling=spacing) <= 5.0
    if corruption == "delete_top_25pct_z":
        out = mask.copy(); box = _bbox(out)
        if box is None:
            return out
        lo, hi = box[2]; cut = lo + int(math.ceil(0.75 * (hi - lo)))
        out[:, :, cut:] = False
        return out
    if corruption == "delete_chunk_20pct":
        return _box_chunk(mask, rng, 0.20)
    if corruption == "add_2_spheres_r10mm":
        return _add_spheres(mask, combined, spacing, rng, 10.0)
    if corruption == "translate_15mm":
        direction = rng.normal(size=3); direction /= np.linalg.norm(direction)
        shift_vox = direction * 15.0 / np.asarray(spacing)
        return ndimage.shift(mask.astype(np.uint8), shift=shift_vox, order=0,
                             mode="constant", cval=0, prefilter=False) > 0
    if corruption == "leak_neighbor_labels_15mm":
        out = mask.copy()
        budget = int(math.floor(mask.sum() * 0.20))
        if budget <= 0:
            return out
        distance = ndimage.distance_transform_edt(~mask, sampling=spacing)
        candidates = np.flatnonzero(np.isin(combined, tuple(NEIGHBOR_LABEL_IDS)) & (distance <= 15.0) & ~mask)
        if candidates.size > budget:
            candidates = rng.choice(candidates, size=budget, replace=False)
        out.flat[candidates] = True
        return out
    raise ValueError(f"unknown corruption: {corruption}")


def _feature_values(feature_dict, names):
    return np.asarray([float(feature_dict.get(n, 0.0) or 0.0) for n in names], dtype=float)


def _univariate_score(name, value, median, scale):
    z = 0.6745 * (float(value) - float(median)) / (float(scale) if scale > 0 else 1e-12)
    if name in HIGHER_ABNORMAL:
        return z, "higher"
    if name in LOWER_ABNORMAL:
        return -z, "lower"
    return abs(z), "absolute"


def _load_case(case_id, organ):
    case_dir = LABEL_ROOT / case_id
    combined_path = case_dir / "combined_labels.nii.gz"
    separate_path = case_dir / "segmentations" / f"{organ}.nii.gz"
    combined, spacing, err = load_nifti(combined_path)
    if err:
        raise RuntimeError(f"{case_id} combined label load failed: {err}")
    separate, separate_spacing, err = load_nifti(separate_path)
    if err:
        raise RuntimeError(f"{case_id} {organ} load failed: {err}")
    if combined.shape != separate.shape or not np.allclose(spacing, separate_spacing, rtol=1e-4, atol=1e-4):
        raise ValueError(f"{case_id}/{organ}: separate mask and combined label grid differ")
    return combined, separate > 0, spacing


def _roc(clean, corrupt):
    """AUROC by Mann-Whitney ranks, averaging tied ranks (ties contribute 0.5)."""
    negative = np.asarray(clean, dtype=float).ravel()
    positive = np.asarray(corrupt, dtype=float).ravel()
    if not len(negative) or not len(positive):
        return float("nan")
    values = np.concatenate((negative, positive))
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(len(values), dtype=float)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        ranks[order[i:j]] = (i + 1 + j) / 2.0
        i = j
    n_neg, n_pos = len(negative), len(positive)
    return float((ranks[n_neg:].sum() - n_pos * (n_pos + 1) / 2.0) / (n_neg * n_pos))


def _stable_seed(*parts):
    payload = "|".join(str(x) for x in parts).encode("utf-8")
    return (42 + zlib.crc32(payload)) % (2**32 - 1)


def _bootstrap_mean_ci(values, seed, resamples=BOOTSTRAP_RESAMPLES):
    vals = np.asarray(values, dtype=float).ravel()
    vals = vals[np.isfinite(vals)]
    if not len(vals):
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(vals), size=(resamples, len(vals)))
    estimates = vals[draws].mean(axis=1)
    return tuple(float(v) for v in np.percentile(estimates, [2.5, 97.5]))


def _bootstrap_auc_ci(clean, corrupt, seed, resamples=BOOTSTRAP_RESAMPLES):
    clean = np.asarray(clean, dtype=float).ravel()
    corrupt = np.asarray(corrupt, dtype=float).ravel()
    if not len(clean) or len(clean) != len(corrupt):
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(clean), size=(resamples, len(clean)))
    estimates = np.asarray([_roc(clean[idx], corrupt[idx]) for idx in draws], dtype=float)
    return tuple(float(v) for v in np.percentile(estimates, [2.5, 97.5]))


def consistent_combined_volume(combined, clean_mask, corrupt_mask, organ_id):
    """Apply mask additions/removals to the combined map while preserving other labels."""
    out = np.asarray(combined).copy()
    before = np.asarray(clean_mask, dtype=bool)
    after = np.asarray(corrupt_mask, dtype=bool)
    if before.shape != out.shape or after.shape != out.shape:
        raise ValueError("combined and masks must share one voxel grid")
    removed = before & ~after & (out == int(organ_id))
    out[removed] = 0
    added_into_background = after & ~before & (out == 0)
    out[added_into_background] = int(organ_id)
    return out


def _restore_grid_metadata(corrupt_features, clean_features):
    """Copy invariant grid metadata exactly from the paired clean feature row."""
    for name in ("shape_x", "shape_y", "shape_z", "spacing_x", "spacing_y", "spacing_z"):
        if name in clean_features:
            corrupt_features[name] = clean_features[name]
    return corrupt_features


RAW_FILES = {
    "corruption_log": "corruption_log.csv",
    "case_scores": "case_scores.csv",
    "feature_pairs": "single_feature_pairs.csv",
    "completed": "completed_masks.csv",
}
SUMMARY_FILES = {
    "metrics": "benchmark_metrics.csv",
    "feature_auc": "single_feature_auc.csv",
    "frozen": "frozen_cohort_stats.csv",
    "sample": "clean_sample.csv",
    "report": "synthetic_benchmark_report.txt",
    "profile": "timing_profile.txt",
    "errors": "errors.log",
}
CORRUPTION_FIELDS = [
    "case_id", "organ", "corruption", "combined_mode", "applied", "skip_reason",
    "volume_before_ml", "volume_after_ml", "centroid_shift_mm",
    "n_components_before", "n_components_after", "voxels_added", "voxels_removed",
    "loading_labels_seconds", "corruption_seconds", "extract_features_seconds",
    "scoring_seconds", "feature_error",
]
CASE_SCORE_FIELDS = [
    "case_id", "organ", "variant", "corruption", "applied",
    "clean_a_raw", "corrupt_a_raw", "clean_z_raw", "corrupt_z_raw",
    "clean_a_flag", "corrupt_a_flag", "clean_z_flag", "corrupt_z_flag",
    "clean_voxels", "corrupt_voxels",
]
FEATURE_PAIR_FIELDS = [
    "case_id", "organ", "corruption", "feature", "direction",
    "clean_score", "corrupt_score", "clean_value", "corrupt_value", "applied",
]
COMPLETED_FIELDS = ["case_id", "organ", "task_seconds"]


def _append_rows(path, fields, rows):
    if not rows:
        return
    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        if write_header:
            writer.writeheader()
        for row in rows:
            writer.writerow(row)
        stream.flush()
        os.fsync(stream.fileno())


def _rewrite_csv(path, fields, rows):
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    os.replace(temp, path)


def _completed_keys(path):
    if not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8") as stream:
        return {(r["case_id"], r["organ"]) for r in csv.DictReader(stream)}


def _retain_completed_rows(path, fields, complete):
    if not path.exists():
        return
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    rows = [r for r in rows if (r.get("case_id"), r.get("organ")) in complete]
    _rewrite_csv(path, fields, rows)


def _component_count(mask):
    return int(ndimage.label(np.asarray(mask, dtype=bool), structure=np.ones((3, 3, 3), dtype=bool))[1])


def _volume_ml(mask, spacing):
    return float(np.count_nonzero(mask) * np.prod(np.asarray(spacing, dtype=float)) / 1000.0)


def _centroid_shift_mm(before, after, spacing):
    a = np.argwhere(before)
    b = np.argwhere(after)
    if not len(a) or not len(b):
        return ""
    return float(np.linalg.norm((b.mean(axis=0) - a.mean(axis=0)) * np.asarray(spacing, dtype=float)))


def _detection_counts(rows):
    applied = [r for r in rows if _to_bool(r.get("applied", False))]
    a = sum(_to_bool(r.get("corrupt_a_flag", r.get("a_flag", False))) for r in applied)
    z = sum(_to_bool(r.get("corrupt_z_flag", r.get("z_flag", False))) for r in applied)
    return {"n_applied": len(applied), "a_n": a, "z_n": z, "either_n": sum(
        _to_bool(r.get("corrupt_a_flag", r.get("a_flag", False))) or
        _to_bool(r.get("corrupt_z_flag", r.get("z_flag", False))) for r in applied)}


def _dispatch_tasks(worker, tasks, workers):
    """Yield isolated task results; seeds and inputs belong to each task."""
    if workers <= 1:
        for task in tasks:
            yield worker(task)
        return
    context = mp.get_context("spawn")
    with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
        futures = [pool.submit(worker, task) for task in tasks]
        for future in as_completed(futures):
            yield future.result()


def _determinism_probe(task):
    mask = np.asarray(task["mask"], dtype=bool)
    result = apply_corruption(mask, task["corruption"], task["spacing"],
                              np.asarray(task["combined"]), np.random.default_rng(task["seed"]))
    return task["case_id"], np.packbits(result).tobytes()


def _compact_fit(fit):
    return {key: fit[key] for key in (
        "variant", "all_names", "active_idx", "median", "mad", "scale", "model",
        "raw_a", "raw_z", "flag_a", "flag_z", "all_median", "all_mad",
        "all_fallback_scale", "all_scale", "all_active", "names")}


def _process_mask_task(task):
    case_id, organ = task["case_id"], task["organ"]
    names, frozen = task["names"], task["frozen"]
    t0 = time.perf_counter()
    try:
        combined, clean_mask, spacing = _load_case(case_id, organ)
        loading_s = time.perf_counter() - t0
        if not clean_mask.any():
            raise ValueError("selected mask is empty on disk")
    except Exception as exc:
        loading_s = time.perf_counter() - t0
        logs = [{"case_id": case_id, "organ": organ, "corruption": c,
                 "combined_mode": task["combined_mode"], "applied": False, "skip_reason": "label_load_failed",
                 "loading_labels_seconds": loading_s, "feature_error": str(exc)}
                for c in CORRUPTIONS]
        return {"case_id": case_id, "organ": organ, "logs": logs,
                "scores": [], "feature_pairs": [], "sample": task["sample_row"],
                "task_seconds": time.perf_counter() - t0,
                "error": f"{case_id}/{organ}: {exc}"}

    clean_voxels = int(clean_mask.sum())
    clean_variant_scores = {}
    for variant in VARIANTS:
        clean_variant_scores[variant] = score_one(task["clean_features"], frozen[variant])
    base_stats = task["base_stats"]
    log_rows, score_rows, feature_rows = [], [], []
    for corruption in CORRUPTIONS:
        t_corr = time.perf_counter()
        try:
            corrupted = apply_corruption(
                clean_mask, corruption, spacing, combined,
                np.random.default_rng(_rng_seed(case_id, organ, corruption, task["seed"])))
            corruption_s = time.perf_counter() - t_corr
            if corrupted.shape != clean_mask.shape:
                raise ValueError("corruption changed array grid")
            applied = not np.array_equal(corrupted, clean_mask)
            skip_reason = "" if applied else "no_voxel_change"
            feature_error = ""
        except Exception as exc:
            corrupted = clean_mask.copy()
            corruption_s = time.perf_counter() - t_corr
            applied, skip_reason, feature_error = False, f"corruption_failed: {exc}", str(exc)

        ext_s = score_s = 0.0
        corrupt_features = None
        if applied:
            t_ext = time.perf_counter()
            try:
                feature_volume = (consistent_combined_volume(
                    combined, clean_mask, corrupted, LABEL_IDS[organ])
                    if task["combined_mode"] == "consistent" else combined)
                corrupt_features = extract_features(
                    feature_volume, LABEL_IDS[organ], spacing, feature_volume,
                    label_ids=LABEL_IDS, organ_mask=corrupted)
            except Exception as exc:
                feature_error = str(exc)
            ext_s = time.perf_counter() - t_ext

        if applied and corrupt_features is not None:
            # These grid metadata fields are added by run_stage0.py, not features.py.
            _restore_grid_metadata(corrupt_features, task["clean_features"])
            t_score = time.perf_counter()
            for variant in VARIANTS:
                cs = score_one(corrupt_features, frozen[variant])
                clean_sc = clean_variant_scores[variant]
                score_rows.append({
                    "case_id": case_id, "organ": organ, "variant": variant,
                    "corruption": corruption, "applied": True,
                    "clean_a_raw": clean_sc["a_raw"], "corrupt_a_raw": cs["a_raw"],
                    "clean_z_raw": clean_sc["z_raw"], "corrupt_z_raw": cs["z_raw"],
                    "clean_a_flag": clean_sc["a_flag"], "corrupt_a_flag": cs["a_flag"],
                    "clean_z_flag": clean_sc["z_flag"], "corrupt_z_flag": cs["z_flag"],
                    "clean_voxels": clean_voxels, "corrupt_voxels": int(corrupted.sum())})
            score_s = time.perf_counter() - t_score
            for name in names:
                median, mad = base_stats[name]
                scale = mad if mad > 0 else 1e-12
                clean_value = float(task["clean_features"].get(name, 0.0) or 0.0)
                corrupt_value = float(corrupt_features.get(name, 0.0) or 0.0)
                clean_score, direction = _univariate_score(name, clean_value, median, scale)
                corrupt_score, _ = _univariate_score(name, corrupt_value, median, scale)
                feature_rows.append({"case_id": case_id, "organ": organ,
                    "corruption": corruption, "feature": name, "direction": direction,
                    "clean_score": clean_score, "corrupt_score": corrupt_score,
                    "clean_value": clean_value, "corrupt_value": corrupt_value, "applied": True})

        added = max(0, int(corrupted.sum()) - clean_voxels) if applied else 0
        removed = max(0, clean_voxels - int(corrupted.sum())) if applied else 0
        log_rows.append({
            "case_id": case_id, "organ": organ, "corruption": corruption,
            "combined_mode": task["combined_mode"], "applied": applied, "skip_reason": skip_reason,
            "volume_before_ml": _volume_ml(clean_mask, spacing),
            "volume_after_ml": _volume_ml(corrupted, spacing) if applied else _volume_ml(clean_mask, spacing),
            "centroid_shift_mm": _centroid_shift_mm(clean_mask, corrupted, spacing) if applied else 0.0,
            "n_components_before": _component_count(clean_mask),
            "n_components_after": _component_count(corrupted) if applied else _component_count(clean_mask),
            "voxels_added": added, "voxels_removed": removed,
            "loading_labels_seconds": loading_s if corruption == CORRUPTIONS[0] else 0.0,
            "corruption_seconds": corruption_s, "extract_features_seconds": ext_s,
            "scoring_seconds": score_s, "feature_error": feature_error,
        })
    return {"case_id": case_id, "organ": organ, "logs": log_rows,
            "scores": score_rows, "feature_pairs": feature_rows,
            "sample": task["sample_row"], "task_seconds": time.perf_counter() - t0,
            "error": ""}


def _read_inputs_and_fit():
    timings = {}
    t = time.perf_counter()
    with FEATURES_CSV.open(newline="", encoding="utf-8") as stream:
        raw_all = list(csv.DictReader(stream))
    raw = [r for r in raw_all if float(r.get("volume_ml") or 0.0) > 0]
    timings["read_features_seconds"] = time.perf_counter() - t
    if len(raw) != 19053:
        raise ValueError(f"Expected 19,053 non-empty feature rows, got {len(raw)}")
    names = numeric_features(raw)
    if len(names) != 40:
        raise ValueError(f"Expected 40 original numeric features, got {len(names)}")
    features = pd.DataFrame(raw).copy(deep=True)
    for col in names:
        features[col] = pd.to_numeric(features[col], errors="coerce").fillna(0.0)
    features["case_id"] = features.case_id.astype(str)
    features["organ"] = features.organ.astype(str)
    t = time.perf_counter()
    scores = pd.read_csv(SCORES_CSV).copy(deep=True)
    scores["case_id"] = scores.case_id.astype(str)
    scores["organ"] = scores.organ.astype(str)
    timings["read_scores_seconds"] = time.perf_counter() - t
    score_nonempty = scores[pd.to_numeric(scores.volume_ml, errors="coerce").fillna(0) > 0]
    cohort_flags = {}
    for organ in ORGANS:
        group = score_nonempty[score_nonempty.organ == organ]
        n = len(group)
        a_n = sum(_to_bool(v) for v in group.get("a_triggered", []))
        z_n = sum(_to_bool(v) for v in group.get("z_triggered", []))
        cohort_flags[organ] = {"n": n, "a_n": a_n, "a_rate": a_n / n if n else float("nan"),
                               "z_n": z_n, "z_rate": z_n / n if n else float("nan")}
    eligible = features.merge(
        scores[["case_id", "organ", "lung_overlap_flag", "technical_error"]].rename(
            columns={"technical_error": "technical_error_score"}),
        on=["case_id", "organ"], how="inner", validate="one_to_one", sort=False)
    if len(eligible) != len(features):
        raise ValueError("features/scored key join is incomplete")
    tech_ok = (eligible.technical_error.fillna("").astype(str).str.strip().eq("") &
               eligible.technical_error_score.fillna("").astype(str).str.strip().eq(""))
    eligible = eligible[
        (pd.to_numeric(eligible.n_components, errors="coerce") <= 5) &
        eligible.lung_overlap_flag.fillna("").astype(str).str.lower().eq("none") &
        tech_ok & (pd.to_numeric(eligible.volume_ml, errors="coerce") > 0)
    ].copy()
    if eligible.empty:
        raise ValueError("No eligible clean masks")

    t = time.perf_counter()
    frozen, frozen_rows, base_stats = {}, [], {}
    variant_names = _variant_names(names)
    for organ in ORGANS:
        org = features[features.organ == organ].reset_index(drop=True)
        x = org[names].to_numpy(float)
        base_stats[organ] = {}
        for j, name in enumerate(names):
            med = float(np.median(x[:, j]))
            mad = float(np.median(np.abs(x[:, j] - med)))
            base_stats[organ][name] = (med, mad)
        for variant in VARIANTS:
            vn = variant_names[variant]
            idx = [names.index(n) for n in vn]
            fit = freeze_variant(x[:, idx], vn, variant)
            frozen[(organ, variant)] = _compact_fit(fit)
            for j, name in enumerate(names):
                med, mad = base_stats[organ][name]
                fallback = float(1.2533 * np.mean(np.abs(x[:, j] - med)))
                included = name in vn
                active = included and name in fit["names"]
                if included:
                    jj = vn.index(name)
                    used = float(fit["scale"][fit["names"].index(name)]) if active else 0.0
                else:
                    used = 0.0
                frozen_rows.append({"organ": organ, "variant": variant, "feature": name,
                    "cohort_n": len(org), "median": med, "mad": mad,
                    "mad_fallback_scale": fallback, "scale_used": used,
                    "included_in_variant": included, "active_after_fallback": active})
    timings["fit_six_forests_and_stats_seconds"] = time.perf_counter() - t
    timings["whole_cohort_flags"] = cohort_flags
    return features, eligible, names, frozen, frozen_rows, base_stats, timings


def _select_prefix(eligible, n_per_organ, seed):
    selected = []
    present_organs = [organ for organ in ORGANS if (eligible.organ == organ).any()]
    for organ in present_organs:
        available = eligible[eligible.organ == organ].sort_values("case_id")
        if available.empty:
            raise ValueError(f"No eligible masks for {organ}")
        order = available.sample(frac=1, random_state=seed).head(min(n_per_organ, len(available)))
        selected.append(order.copy())
    return pd.concat(selected, ignore_index=True)


def _sample_rows(sample, features, frozen, names):
    result = []
    by_key = features.set_index(["case_id", "organ"], drop=False)
    for r in sample.itertuples(index=False):
        case_id, organ = str(r.case_id), str(r.organ)
        fr = by_key.loc[(case_id, organ)].to_dict()
        row = {"case_id": case_id, "organ": organ,
               "n_components": int(r.n_components),
               "lung_overlap_flag": str(r.lung_overlap_flag), "technical_error": ""}
        for variant in VARIANTS:
            sc = score_one(fr, frozen[(organ, variant)])
            row[f"{variant}_clean_a_flag"] = sc["a_flag"]
            row[f"{variant}_clean_z_flag"] = sc["z_flag"]
        result.append(row)
    return result


def _build_summary(output_dir, frozen_rows, sample_rows, setup, workers,
                   combined_mode, elapsed_wall, task_seconds, sample_count):
    case_path = output_dir / RAW_FILES["case_scores"]
    feature_path = output_dir / RAW_FILES["feature_pairs"]
    with case_path.open(newline="", encoding="utf-8") as f:
        case_rows = list(csv.DictReader(f)) if case_path.exists() else []
    with feature_path.open(newline="", encoding="utf-8") as f:
        feature_rows = list(csv.DictReader(f)) if feature_path.exists() else []
    metrics = []
    for organ in ORGANS:
        organ_samples = [r for r in sample_rows if r["organ"] == organ]
        for variant in VARIANTS:
            clean_a_values = [_to_bool(r[f"{variant}_clean_a_flag"]) for r in organ_samples]
            clean_z_values = [_to_bool(r[f"{variant}_clean_z_flag"]) for r in organ_samples]
            clean_either_values = [a or z for a, z in zip(clean_a_values, clean_z_values)]
            for corruption in CORRUPTIONS:
                group = [r for r in case_rows if r["organ"] == organ and
                         r["variant"] == variant and r["corruption"] == corruption]
                counts = _detection_counts(group)
                n = counts["n_applied"]
                clean_a_scores = [float(r["clean_a_raw"]) for r in group]
                corrupt_a_scores = [float(r["corrupt_a_raw"]) for r in group]
                clean_z_scores = [float(r["clean_z_raw"]) for r in group]
                corrupt_z_scores = [float(r["corrupt_z_raw"]) for r in group]
                a_auc = _roc(clean_a_scores, corrupt_a_scores) if n else float("nan")
                z_auc = _roc(clean_z_scores, corrupt_z_scores) if n else float("nan")
                seed_key = (organ, variant, corruption)
                a_det_values = [_to_bool(r["corrupt_a_flag"]) for r in group]
                z_det_values = [_to_bool(r["corrupt_z_flag"]) for r in group]
                e_det_values = [a or z for a, z in zip(a_det_values, z_det_values)]
                a_det_ci = _bootstrap_mean_ci(a_det_values, _stable_seed(*seed_key, "a-det"))
                z_det_ci = _bootstrap_mean_ci(z_det_values, _stable_seed(*seed_key, "z-det"))
                e_det_ci = _bootstrap_mean_ci(e_det_values, _stable_seed(*seed_key, "either-det"))
                a_auc_ci = _bootstrap_auc_ci(clean_a_scores, corrupt_a_scores, _stable_seed(*seed_key, "a-auc"))
                z_auc_ci = _bootstrap_auc_ci(clean_z_scores, corrupt_z_scores, _stable_seed(*seed_key, "z-auc"))
                cf_a, cf_z, cf_e = (sum(clean_a_values), sum(clean_z_values), sum(clean_either_values))
                clean_ci_a = _bootstrap_mean_ci(clean_a_values, _stable_seed(organ, variant, "cf-a"))
                clean_ci_z = _bootstrap_mean_ci(clean_z_values, _stable_seed(organ, variant, "cf-z"))
                clean_ci_e = _bootstrap_mean_ci(clean_either_values, _stable_seed(organ, variant, "cf-either"))
                metrics.append({
                    "organ": organ, "variant": variant, "corruption": corruption,
                    "combined_mode": combined_mode, "n_applied_scored": n,
                    "a_detection_n": counts["a_n"], "a_detection_rate": counts["a_n"] / n if n else float("nan"),
                    "a_detection_rate_ci95_low": a_det_ci[0], "a_detection_rate_ci95_high": a_det_ci[1],
                    "z_detection_n": counts["z_n"], "z_detection_rate": counts["z_n"] / n if n else float("nan"),
                    "z_detection_rate_ci95_low": z_det_ci[0], "z_detection_rate_ci95_high": z_det_ci[1],
                    "either_detection_n": counts["either_n"], "either_detection_rate": counts["either_n"] / n if n else float("nan"),
                    "either_detection_rate_ci95_low": e_det_ci[0], "either_detection_rate_ci95_high": e_det_ci[1],
                    "a_auroc": a_auc, "a_auroc_ci95_low": a_auc_ci[0], "a_auroc_ci95_high": a_auc_ci[1],
                    "z_auroc": z_auc, "z_auroc_ci95_low": z_auc_ci[0], "z_auroc_ci95_high": z_auc_ci[1],
                    "clean_false_a_n": cf_a, "clean_false_a_rate": cf_a / len(organ_samples) if organ_samples else float("nan"),
                    "clean_false_a_rate_ci95_low": clean_ci_a[0], "clean_false_a_rate_ci95_high": clean_ci_a[1],
                    "clean_false_z_n": cf_z, "clean_false_z_rate": cf_z / len(organ_samples) if organ_samples else float("nan"),
                    "clean_false_z_rate_ci95_low": clean_ci_z[0], "clean_false_z_rate_ci95_high": clean_ci_z[1],
                    "clean_false_either_n": cf_e, "clean_false_either_rate": cf_e / len(organ_samples) if organ_samples else float("nan"),
                    "clean_false_either_rate_ci95_low": clean_ci_e[0], "clean_false_either_rate_ci95_high": clean_ci_e[1],
                    "clean_n": len(organ_samples),
                })

    auc_groups = {}
    for row in feature_rows:
        k = (row["organ"], row["corruption"], row["feature"], row["direction"])
        auc_groups.setdefault(k, []).append(row)
    feature_auc = []
    for (organ, corruption, feature, direction), group in auc_groups.items():
        feature_auc.append({"organ": organ, "corruption": corruption, "feature": feature,
            "direction": direction, "n_applied_pairs": len(group),
            "single_feature_auroc": _roc(
                [float(r["clean_score"]) for r in group],
                [float(r["corrupt_score"]) for r in group])})
    feature_auc.sort(key=lambda r: (r["organ"], r["corruption"], -r["single_feature_auroc"]))
    pd.DataFrame(metrics).to_csv(output_dir / SUMMARY_FILES["metrics"], index=False)
    pd.DataFrame(feature_auc).to_csv(output_dir / SUMMARY_FILES["feature_auc"], index=False)
    pd.DataFrame(frozen_rows).to_csv(output_dir / SUMMARY_FILES["frozen"], index=False)
    _rewrite_csv(output_dir / SUMMARY_FILES["sample"], list(sample_rows[0]) if sample_rows else ["case_id", "organ"], sample_rows)

    geometry = [r for r in feature_auc if r["feature"] in
                {"shape_x", "shape_y", "shape_z", "spacing_x", "spacing_y", "spacing_z"}]
    geometry_df = pd.DataFrame(geometry)
    if not geometry_df.empty:
        geometry_table = geometry_df.pivot(index=["organ", "corruption"], columns="feature", values="single_feature_auroc")
        geometry_text = geometry_table.to_string(float_format=lambda x: f"{x:.3f}")
    else:
        geometry_text = "No geometry feature rows were scored."
    cohort_lines = ["Whole-cohort flagged shares from scored_all.csv (non-empty rows):"]
    for organ in ORGANS:
        c = setup["whole_cohort_flags"][organ]
        cohort_lines.append(f"  {organ}: n={c['n']}; A={c['a_n']}/{c['n']} ({c['a_rate']:.4%}); Z={c['z_n']}/{c['n']} ({c['z_rate']:.4%})")
        for variant in VARIANTS:
            samples = [r for r in sample_rows if r["organ"] == organ]
            a = sum(_to_bool(r[f"{variant}_clean_a_flag"]) for r in samples)
            z = sum(_to_bool(r[f"{variant}_clean_z_flag"]) for r in samples)
            n_sample = len(samples)
            cohort_lines.append(f"    {variant} clean-sample false flags: A={a}/{n_sample} ({a/n_sample:.4%}); Z={z}/{n_sample} ({z/n_sample:.4%})" if n_sample else f"    {variant}: no clean samples")
    sec_per_mask = elapsed_wall / sample_count if sample_count else float("nan")
    sec_per_task = task_seconds / sample_count if sample_count else float("nan")
    est_100 = sec_per_mask * 2 * 100
    est_300 = sec_per_mask * 2 * 300
    report = [
        "SYNTHETIC CORRUPTION BENCHMARK",
        "Synthetic defects only. Percentile cutoffs fix flag counts by design. No threshold proposals.",
        f"Combined volume mode: {combined_mode}.",
        "Consistent mode updates the combined label only at removed organ-id voxels and adds the organ id only into background; existing neighbor labels keep priority.",
        "AUROC uses mid-rank tie handling; equal scores contribute exactly 0.5.",
        "Cause of prior geometry AUROCs: features.py does not emit shape_x/y/z or spacing_x/y/z; run_stage0.py adds these from the NIfTI grid. The earlier synthetic scorer defaulted missing corrupt geometry values to 0, while clean rows held real positive geometry values, creating artificial separation. The scorer now copies unchanged grid metadata exactly from each paired clean row. This also avoids tiny CSV-float serialization differences being magnified by zero MAD; paired geometry values match exactly and mid-rank AUROC is 0.5.",
        "GEOMETRY SINGLE-FEATURE AUROC BY ORGAN AND CORRUPTION (each cell must be 0.5):",
        geometry_text,
        f"Eligible pool before sampling: {setup['eligible_counts']}; sampled: {setup['sampled_counts']}; clean sample selected to look normal (n_components <= 5, lung_overlap_flag=none, technical_error empty).",
        f"Measured wall time: workers={workers}; {elapsed_wall:.3f} seconds total; {sec_per_mask:.3f} measured wall seconds per mask; summed worker task average={sec_per_task:.3f} seconds per mask.",
        f"Estimates at the same worker count ({workers}), processing time only: 100 masks per organ = measured seconds/mask x 200 = {est_100:.1f} seconds; 300 masks per organ = measured seconds/mask x 600 = {est_300:.1f} seconds. Estimates, not measured runs.",
        f"One-time setup seconds: features CSV={setup['read_features_seconds']:.3f}; scored CSV={setup['read_scores_seconds']:.3f}; six forests plus cohort statistics={setup['fit_six_forests_and_stats_seconds']:.3f}.",
        *cohort_lines,
        "Whole-cohort A/Z shares use the stored scored_all.csv trigger columns. Clean-sample false-flag rates use the selected sample and are listed by variant above.",
        "Only applied=true corruptions with successful feature extraction enter detection and AUROC calculations. All detection rates, clean-sample false-flag rates, and A/Z AUROCs in benchmark_metrics.csv have paired-bootstrap 95% intervals from 1,000 resamples with fixed seed 42.",
    ]
    (output_dir / SUMMARY_FILES["report"]).write_text("\n".join(report) + "\n", encoding="utf-8")
    return metrics, feature_auc, report, sec_per_mask, sec_per_task, est_100, est_300


def run_benchmark(n_per_organ=4, workers=4, seed=42, output_dir=OUT_DIR, resume=False, combined_mode="consistent"):
    output_dir = Path(output_dir)
    if combined_mode not in {"consistent", "original"}:
        raise ValueError("combined_mode must be consistent or original")
    if output_dir.exists() and not resume and any(output_dir.iterdir()):
        raise FileExistsError(f"Refusing to overwrite existing output folder: {output_dir}")
    if output_dir.exists() and not resume:
        # Even an empty pre-existing folder is not a new destination.
        raise FileExistsError(f"Refusing to use existing output folder without --resume: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = output_dir / "run_config.txt"
    expected_metadata = f"combined_mode={combined_mode}\nseed={seed}\n"
    if resume and metadata_path.exists():
        if metadata_path.read_text(encoding="utf-8") != expected_metadata:
            raise ValueError("--resume configuration differs from the existing output")
    elif metadata_path.exists():
        raise FileExistsError(f"Refusing to overwrite {metadata_path}")
    else:
        metadata_path.write_text(expected_metadata, encoding="utf-8")
    setup_start = time.perf_counter()
    features, eligible, names, frozen, frozen_rows, base_stats, timing = _read_inputs_and_fit()
    setup = {"total_seconds": time.perf_counter() - setup_start}
    setup["eligible_counts"] = {o: int((eligible.organ == o).sum()) for o in ORGANS}

    existing_sample_path = output_dir / SUMMARY_FILES["sample"]
    prior_sample = []
    if resume and existing_sample_path.exists():
        with existing_sample_path.open(newline="", encoding="utf-8") as f:
            prior_sample = list(csv.DictReader(f))
    prior_n = {o: sum(r.get("organ") == o for r in prior_sample) for o in ORGANS}
    target_n = {o: max(int(n_per_organ), prior_n[o]) for o in ORGANS}
    sample_parts = []
    for organ in ORGANS:
        sample_parts.append(_select_prefix(eligible[eligible.organ == organ], target_n[organ], seed))
    sample = pd.concat(sample_parts, ignore_index=True)
    setup["sampled_counts"] = {o: int((sample.organ == o).sum()) for o in ORGANS}
    sample_rows = _sample_rows(sample, features, frozen, names)
    _rewrite_csv(existing_sample_path, list(sample_rows[0]), sample_rows)

    completed_path = output_dir / RAW_FILES["completed"]
    completed = _completed_keys(completed_path) if resume else set()
    if resume:
        _retain_completed_rows(output_dir / RAW_FILES["corruption_log"], CORRUPTION_FIELDS, completed)
        _retain_completed_rows(output_dir / RAW_FILES["case_scores"], CASE_SCORE_FIELDS, completed)
        _retain_completed_rows(output_dir / RAW_FILES["feature_pairs"], FEATURE_PAIR_FIELDS, completed)
    sample_index = {(r["case_id"], r["organ"]): r for r in sample_rows}
    feature_index = features.set_index(["case_id", "organ"], drop=False)
    tasks = []
    for r in sample.itertuples(index=False):
        key = (str(r.case_id), str(r.organ))
        if key in completed:
            continue
        clean = feature_index.loc[key].to_dict()
        tasks.append({"case_id": key[0], "organ": key[1], "seed": seed,
            "names": names, "frozen": {v: frozen[(key[1], v)] for v in VARIANTS},
            "base_stats": base_stats[key[1]], "clean_features": clean,
            "sample_row": sample_index[key], "combined_mode": combined_mode})
    setup["sampled_counts"] = {o: int((sample.organ == o).sum()) for o in ORGANS}
    print("eligible clean pool before sampling:", setup["eligible_counts"])
    print("sampled clean masks:", setup["sampled_counts"])
    print("one-time setup seconds:", {k: round(v, 3) for k, v in timing.items() if isinstance(v, (int, float))})

    workers_used = min(workers, len(tasks))
    t_wall = time.perf_counter()
    task_seconds = 0.0
    errors = []
    for result in _dispatch_tasks(_process_mask_task, tasks, workers_used):
        _append_rows(output_dir / RAW_FILES["corruption_log"], CORRUPTION_FIELDS, result["logs"])
        _append_rows(output_dir / RAW_FILES["case_scores"], CASE_SCORE_FIELDS, result["scores"])
        _append_rows(output_dir / RAW_FILES["feature_pairs"], FEATURE_PAIR_FIELDS, result["feature_pairs"])
        marker = {"case_id": result["case_id"], "organ": result["organ"],
                  "task_seconds": result["task_seconds"]}
        _append_rows(output_dir / RAW_FILES["completed"], COMPLETED_FIELDS, [marker])
        completed.add((result["case_id"], result["organ"]))
        task_seconds += result["task_seconds"]
        if result.get("error"):
            errors.append(result["error"])
    elapsed_wall = time.perf_counter() - t_wall
    if errors:
        with (output_dir / SUMMARY_FILES["errors"]).open("a", encoding="utf-8") as f:
            for error in errors:
                f.write(error + "\n")

    metrics, feature_auc, report_lines, sec4, task_sec, est100, est300 = _build_summary(
        output_dir, frozen_rows, sample_rows, timing | {"total_seconds": setup["total_seconds"],
        "eligible_counts": setup["eligible_counts"], "sampled_counts": setup["sampled_counts"]},
        workers_used, combined_mode, elapsed_wall, task_seconds, len(tasks))
    # Per-case profile is the first seed-42 sample in each organ; no extra cases are run.
    log_path = output_dir / RAW_FILES["corruption_log"]
    with log_path.open(newline="", encoding="utf-8") as f:
        logs = list(csv.DictReader(f)) if log_path.exists() else []
    profile_rows = []
    for organ in ORGANS:
        first = sample[sample.organ == organ].iloc[0]
        case_id = str(first.case_id)
        subset = [r for r in logs if r["case_id"] == case_id and r["organ"] == organ]
        profile_rows.append(f"PROFILE {case_id} {organ}: load labels={float(subset[0].get('loading_labels_seconds') or 0):.3f}s")
        for row in subset:
            profile_rows.append(
                f"  {row['corruption']}: corrupt={float(row.get('corruption_seconds') or 0):.3f}s; "
                f"extract_features={float(row.get('extract_features_seconds') or 0):.3f}s; "
                f"score={float(row.get('scoring_seconds') or 0):.3f}s; applied={row['applied']}; reason={row['skip_reason']}")
    profile_rows.extend([
        "ONE-TIME SETUP:",
        f"  read features_all.csv={timing['read_features_seconds']:.3f}s",
        f"  read scored_all.csv={timing['read_scores_seconds']:.3f}s",
        f"  fit six forests and cohort statistics={timing['fit_six_forests_and_stats_seconds']:.3f}s",
    ])
    individual = []
    for row in logs:
        for label, col in (("loading labels", "loading_labels_seconds"),
                            ("corruption " + row["corruption"], "corruption_seconds"),
                            ("feature extraction " + row["corruption"], "extract_features_seconds"),
                            ("scoring " + row["corruption"], "scoring_seconds")):
            val = float(row.get(col) or 0)
            if val > 0:
                individual.append((val, row["case_id"], row["organ"], label))
    slowest = sorted(individual, reverse=True)[:3]
    profile_rows.append("THREE SLOWEST MEASURED INDIVIDUAL STEPS:")
    profile_rows.extend(f"  {label}: {sec:.3f}s ({case}/{organ})" for sec, case, organ, label in slowest)
    (output_dir / SUMMARY_FILES["profile"]).write_text("\n".join(profile_rows) + "\n", encoding="utf-8")
    print("\n".join(report_lines))
    print("\nPROFILE DETAILS\n" + "\n".join(profile_rows))
    print(f"actual_workers={workers_used}; measured_wall_seconds_per_mask={sec4:.3f}; summed_task_seconds_per_mask={task_sec:.3f}")
    print(f"estimated_at_same_worker_count_{workers_used}: 100 masks/organ={est100:.1f}s; 300 masks/organ={est300:.1f}s")
    print("combined_mode=" + combined_mode)
    print("outputs:", output_dir)
    return {"metrics": metrics, "feature_auc": feature_auc, "sample": sample_rows,
            "seconds_per_mask": sec4, "profile": profile_rows, "outputs": output_dir}


def _univariate_score(name, value, median, scale):
    z = 0.6745 * (float(value) - float(median)) / (float(scale) if scale > 0 else 1e-12)
    if name in HIGHER_ABNORMAL:
        return z, "higher"
    if name in LOWER_ABNORMAL:
        return -z, "lower"
    return abs(z), "absolute"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--n-per-organ", type=int, default=300)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--combined-mode", choices=("consistent", "original"), default="consistent")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args(argv)
    if args.workers < 1 or args.n_per_organ < 1:
        parser.error("--workers and --n-per-organ must be positive")
    run_benchmark(n_per_organ=args.n_per_organ, workers=args.workers,
                  seed=args.seed, output_dir=args.out, resume=args.resume,
                  combined_mode=args.combined_mode)


if __name__ == "__main__":
    main()
