"""Read-only A/Z score ablation on non-empty Stage 0 feature rows."""
from __future__ import annotations

import csv
import math
import sys
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import IsolationForest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from config import (ISOLATION_CONTAMINATION, ISOLATION_RANDOM_STATE,
                    ISOLATION_TOP_FRACTION, PERCENTILE_ANOMALY)
from score_stage0 import numeric_features, percentile

FEATURES_CSV = Path(r"D:\PanTS_data\features_all.csv")
ORIGINAL_SCORES_CSV = Path(r"D:\PanTS_data\scored_all.csv")
SAMPLE_KEY_CSV = Path(r"D:\PanTS_data\blind_block1001_2000\sample_KEY.csv")
OUT_DIR = Path(r"D:\PanTS_data\score_sensitivity\corrected")
OUTPUT_NAMES = (
    "variant_metrics.csv", "z_flags_by_thickness.csv",
    "top5_focus_cases.csv", "reviewed_flag_changes.csv",
    "score_sensitivity_report.txt",
)

REMOVE_A2A = {
    "overlap_top1_label", "overlap_top2_label",
    "shape_x", "shape_y", "shape_z",
    "spacing_x", "spacing_y", "spacing_z",
}
FOCUS_CASES = ("PanTS_00001283", "PanTS_00001991")
THICKNESS_BINS = ("<=1", "(1,3]", "(3,5]", ">5")
VARIANTS = ("V_base", "V_A2a", "V_A2b")


def refuse_existing_outputs(paths: Iterable[Path]) -> None:
    existing = [str(path) for path in paths if path.exists()]
    if existing:
        raise FileExistsError("Refusing to overwrite existing output(s): " + ", ".join(existing))


def _float_or_zero(value) -> float:
    return float(value or 0)


def robust_z_matrix(matrix: np.ndarray, names: list[str], fallback: bool = False):
    """Return robust-z matrix, active names, and original zero-MAD names.

    V_base/V_A2a keep zero-MAD columns with the source scorer's 1e-12 scale.
    V_A2b uses 1.2533 * mean absolute deviation when MAD is zero and drops
    a column for this organ if that fallback scale is also zero.
    """
    x = np.asarray(matrix, dtype=float)
    if x.ndim != 2 or x.shape[1] != len(names):
        raise ValueError("matrix shape and feature names disagree")
    median = np.median(x, axis=0)
    mad = np.median(np.abs(x - median), axis=0)
    sparse = {names[i] for i in np.flatnonzero(mad == 0)}
    scale = mad.copy()
    active = np.ones(len(names), dtype=bool)
    if fallback:
        fallback_scale = 1.2533 * np.mean(np.abs(x - median), axis=0)
        is_zero_mad = mad == 0
        scale[is_zero_mad] = fallback_scale[is_zero_mad]
        active[is_zero_mad & (fallback_scale == 0)] = False
    else:
        scale = np.where(mad > 0, mad, 1e-12)
    if not np.any(active):
        raise ValueError("no active features remain for this organ")
    z = 0.6745 * (x[:, active] - median[active]) / scale[active]
    return z, [name for name, keep in zip(names, active) if keep], sparse


def top_five(z: np.ndarray, names: list[str], matrix: np.ndarray):
    """Return mean top-five absolute robust z and per-row selected feature names/values."""
    count = min(5, z.shape[1])
    raw_score = np.mean(np.sort(np.abs(z), axis=1)[:, -count:], axis=1)
    selected = []
    for row_i in range(z.shape[0]):
        inds = np.argsort(-np.abs(z[row_i]), kind="stable")[:count]
        selected.append([(names[j], float(matrix[row_i, j]), float(z[row_i, j])) for j in inds])
    return raw_score, selected


def score_variant(matrix: np.ndarray, names: list[str], fallback: bool = False):
    """Calculate A percentile and IsolationForest Z percentile for one organ."""
    rz, active_names, sparse = robust_z_matrix(matrix, names, fallback=fallback)
    active_indices = [names.index(name) for name in active_names]
    active_x = np.asarray(matrix, dtype=float)[:, active_indices]
    a_raw, selected = top_five(rz, active_names, active_x)
    a = percentile(a_raw)
    model = IsolationForest(
        contamination=ISOLATION_CONTAMINATION,
        random_state=ISOLATION_RANDOM_STATE,
        n_estimators=200,
    )
    model.fit(active_x)
    z_raw = -model.decision_function(active_x)
    z = percentile(z_raw)
    return {
        "a": a, "z": z, "a_raw": a_raw, "z_raw": z_raw,
        "a_flag": a >= PERCENTILE_ANOMALY,
        "z_flag": z >= 1 - ISOLATION_TOP_FRACTION,
        "feature_names": active_names, "sparse_names": sparse,
        "top5": selected,
    }


def thickness_bin(values: pd.Series) -> pd.Series:
    rounded = pd.to_numeric(values, errors="coerce").round(3)
    return pd.cut(rounded, [-np.inf, 1, 3, 5, np.inf],
                  labels=THICKNESS_BINS, right=True, include_lowest=True).astype("string")


def _safe_spearman(a, b):
    x = pd.to_numeric(pd.Series(a), errors="coerce")
    y = pd.to_numeric(pd.Series(b), errors="coerce")
    valid = x.notna() & y.notna()
    if int(valid.sum()) < 2:
        return float("nan"), int(valid.sum())
    rho = spearmanr(x[valid], y[valid]).statistic
    return float(rho), int(valid.sum())


def _bool(value) -> bool:
    if pd.isna(value):
        return False
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    return str(value).strip().lower() in ("true", "1", "yes")


def _write_new_csv(frame: pd.DataFrame, path: Path) -> None:
    with path.open("x", newline="", encoding="utf-8") as stream:
        frame.to_csv(stream, index=False)


def run_analysis(features_path: Path = FEATURES_CSV,
                 original_scores_path: Path = ORIGINAL_SCORES_CSV,
                 sample_key_path: Path = SAMPLE_KEY_CSV,
                 out_dir: Path = OUT_DIR) -> dict:
    """Run ablation on non-empty rows and write new outputs without overwriting."""
    out_dir = Path(out_dir)
    outputs = [out_dir / name for name in OUTPUT_NAMES]
    refuse_existing_outputs(outputs)

    # The original score CSV is only a read-only reference for comparisons/flags.
    with Path(features_path).open(newline="", encoding="utf-8") as stream:
        raw_all = list(csv.DictReader(stream))
    if not raw_all:
        raise ValueError("features CSV is empty")
    raw = [row for row in raw_all if _float_or_zero(row.get("volume_ml")) > 0]
    features = pd.DataFrame(raw).copy(deep=True)
    if len(features) != 19053:
        raise ValueError(f"Expected 19,053 non-empty feature rows; got {len(features)}")
    key_cols = ["case_id", "organ"]
    if features.duplicated(key_cols).any():
        raise ValueError("Duplicate (case_id, organ) in non-empty features")
    names = numeric_features(raw)
    if not names:
        raise ValueError("No numeric features selected")
    Xdf = features[names].apply(pd.to_numeric, errors="coerce").fillna(0.0)
    features[names] = Xdf

    original = pd.read_csv(original_scores_path).copy(deep=True)
    original["case_id"] = original.case_id.astype(str)
    features["case_id"] = features.case_id.astype(str)
    original["organ"] = original.organ.astype(str)
    features["organ"] = features.organ.astype(str)
    original = original[original[key_cols].apply(tuple, axis=1).isin(set(map(tuple, features[key_cols].to_numpy())))].copy()
    if len(original) != len(features) or original.duplicated(key_cols).any():
        raise ValueError("Original scored rows do not exactly match non-empty feature rows")
    ref = features[key_cols].merge(
        original[key_cols + ["a", "z", "a_triggered", "z_triggered", "technical_error_triggered"]],
        on=key_cols, how="left", validate="one_to_one", sort=False,
    )
    if ref[["a", "z"]].isna().any().any():
        raise ValueError("Missing original a/z reference values")
    features = features.merge(ref, on=key_cols, how="left", validate="one_to_one", sort=False)

    variants: dict[tuple[str, str], dict] = {}
    metric_rows = []
    zbin_rows = []
    focus_rows = []
    change_rows = []
    # Original MAD-zero set is defined by V_base on this non-empty cohort.
    for organ in sorted(features.organ.unique()):
        org = features[features.organ == organ].reset_index(drop=True)
        base_names = list(names)
        base_x = org[base_names].to_numpy(float)
        base_rz, _, base_sparse = robust_z_matrix(base_x, base_names, fallback=False)
        variants_names = {
            "V_base": base_names,
            "V_A2a": [n for n in base_names if n not in REMOVE_A2A],
            "V_A2b": [n for n in base_names if n not in REMOVE_A2A],
        }
        for variant in VARIANTS:
            vn = variants_names[variant]
            vx = org[vn].to_numpy(float)
            result = score_variant(vx, vn, fallback=(variant == "V_A2b"))
            variants[(organ, variant)] = result
            selected = result["top5"]
            sparse_hits = sum(any(name in base_sparse for name, _, _ in row) for row in selected)
            n = len(org)
            rho_a, rho_n_a = _safe_spearman(result["a"], org["a"])
            rho_z, rho_n_z = _safe_spearman(result["z"], org["z"])
            top_a_n = max(1, math.ceil(0.02 * n))
            top_z_n = max(1, math.ceil(0.03 * n))
            old_a_values = pd.to_numeric(org.a, errors="coerce").to_numpy(float)
            old_z_values = pd.to_numeric(org.z, errors="coerce").to_numpy(float)
            old_a_order = np.argsort(-old_a_values, kind="stable")[:top_a_n]
            old_z_order = np.argsort(-old_z_values, kind="stable")[:top_z_n]
            new_a_order = np.argsort(-result["a"], kind="stable")[:top_a_n]
            new_z_order = np.argsort(-result["z"], kind="stable")[:top_z_n]
            case_ids = org.case_id.to_numpy()
            old_a_set = set(case_ids[old_a_order]); new_a_set = set(case_ids[new_a_order])
            old_z_set = set(case_ids[old_z_order]); new_z_set = set(case_ids[new_z_order])
            overlap_a = len(old_a_set & new_a_set)
            overlap_z = len(old_z_set & new_z_set)
            metric_rows.append({
                "organ": organ, "variant": variant, "n_rows": n,
                "n_features": len(result["feature_names"]),
                "rows_top5_include_original_MAD_zero": sparse_hits,
                "share_top5_include_original_MAD_zero": sparse_hits / n,
                "spearman_a_vs_original": rho_a, "n_spearman_a": rho_n_a,
                "spearman_z_vs_original": rho_z, "n_spearman_z": rho_n_z,
                "a_old_top_n": len(old_a_set), "a_variant_top_n": len(new_a_set),
                "a_top_overlap_n": overlap_a,
                "a_old_top_retained_share": overlap_a / len(old_a_set) if old_a_set else np.nan,
                "z_old_top_n": len(old_z_set), "z_variant_top_n": len(new_z_set),
                "z_top_overlap_n": overlap_z,
                "z_old_top_retained_share": overlap_z / len(old_z_set) if old_z_set else np.nan,
            })
            bins = thickness_bin(org.spacing_z)
            for bin_name in THICKNESS_BINS:
                mask = bins.astype(str).eq(bin_name).to_numpy()
                denom = int(mask.sum()); flagged = int(np.count_nonzero(result["z_flag"] & mask))
                zbin_rows.append({"organ": organ, "variant": variant,
                                  "thickness_bin": bin_name, "n_rows": denom,
                                  "z_flagged_n": flagged})
            for cid in FOCUS_CASES:
                idxs = np.flatnonzero(org.case_id.to_numpy() == cid)
                if organ == "colon" and len(idxs):
                    i = int(idxs[0])
                    for rank, (fname, value, robust) in enumerate(result["top5"][i], 1):
                        focus_rows.append({"case_id": cid, "organ": organ,
                                           "variant": variant, "rank": rank,
                                           "feature": fname, "value": value,
                                           "robust_z": robust})
            # Reviewed-case trigger flag changes, compared to stored original a/z flags.
            sample_keys = pd.read_csv(sample_key_path, encoding="cp1252").copy(deep=True)
            for r in sample_keys.itertuples(index=False):
                if str(r.group) in ("P", "C"):
                    if organ not in ("colon", "stomach"):
                        continue
                elif str(r.group) == "S":
                    if pd.isna(r.organ) or str(r.organ) != organ:
                        continue
                else:
                    continue
                matches = np.flatnonzero(org.case_id.to_numpy() == str(r.case_id))
                if not len(matches):
                    raise ValueError(f"Reviewed key missing from non-empty cohort: {r.case_id}/{organ}")
                i = int(matches[0]); old_a = _bool(org.iloc[i].a_triggered); old_z = _bool(org.iloc[i].z_triggered)
                new_a = bool(result["a_flag"][i]); new_z = bool(result["z_flag"][i])
                if (old_a, old_z) != (new_a, new_z):
                    change_rows.append({"blind_id": r.blind_id, "case_id": r.case_id,
                                        "group": r.group, "organ": organ, "variant": variant,
                                        "old_a_triggered": old_a, "new_a_triggered": new_a,
                                        "old_z_triggered": old_z, "new_z_triggered": new_z,
                                        "any_a_z_flag_changed": True})

    metrics = pd.DataFrame(metric_rows)
    z_bins = pd.DataFrame(zbin_rows)
    focus = pd.DataFrame(focus_rows)
    changes = pd.DataFrame(change_rows, columns=["blind_id", "case_id", "group", "organ", "variant",
        "old_a_triggered", "new_a_triggered", "old_z_triggered", "new_z_triggered", "any_a_z_flag_changed"])

    # Build a concise report with exact per-organ/variant values and all reviewed changes.
    report = [
        "A/Z SCORE SENSITIVITY - NON-EMPTY ROWS ONLY",
        f"Rows={len(features)}; organs={', '.join(sorted(features.organ.unique()))}.",
        "V_base/V_A2a use score_stage0 numeric feature ordering, robust z with 1e-12 for MAD=0, mean top-five absolute robust z, source percentile ranking, and IsolationForest contamination/random_state/n_estimators from the original scorer/config.",
        "V_A2a removes overlap_top1_label, overlap_top2_label, shape_x/y/z and spacing_x/y/z. V_A2b additionally uses 1.2533 x mean absolute deviation when MAD=0 and drops a feature for that organ if the fallback scale is also zero.",
        "Original scores in scored_all.csv were calculated over the original full cohort; this run fits variants on the requested non-empty cohort and compares them with stored original scores on matching non-empty keys.",
        "Top-set overlap uses rank-defined top ceil(2% x n) A rows and top ceil(3% x n) Z rows in the original stored scores and each variant. Trigger flags are reported separately.",
        "Percentile-rule flag counts within each organ/cohort are fixed by design (apart from percentile tie/order behavior). Flag-count equality is not evidence of accuracy.",
        "No accuracy comparison was made.",
        "VARIANT METRICS (shares are rows / n; top overlaps are counts / old top-set size):",
        metrics.to_string(index=False),
        "Z FLAGS BY THICKNESS BIN (count / rows):",
        z_bins.assign(count_over_n=z_bins.z_flagged_n.astype(str)+"/"+z_bins.n_rows.astype(str)).to_string(index=False),
        "TOP FIVE ROBUST-Z FEATURES AND RAW VALUES FOR COLON FOCUS CASES:",
        focus.to_string(index=False),
        "REVIEWED CASES WITH A/Z FLAG STATUS CHANGES (no verdict analysis):",
        (changes.to_string(index=False) if len(changes) else "None; no reviewed case-organ row changed either A or Z flag in any variant."),
    ]
    report_text = "\n".join(report) + "\n"
    out_dir.mkdir(parents=True, exist_ok=True)
    # Recheck immediately before creating any deliverable.
    refuse_existing_outputs(outputs)
    _write_new_csv(metrics, outputs[0])
    _write_new_csv(z_bins, outputs[1])
    _write_new_csv(focus, outputs[2])
    _write_new_csv(changes, outputs[3])
    with outputs[4].open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(report_text)
    print(report_text)
    print("Output files:")
    for path in outputs:
        print(path)
    return {"metrics": metrics, "z_bins": z_bins, "focus": focus,
            "changes": changes, "outputs": outputs, "report": report_text}


if __name__ == "__main__":
    run_analysis()
