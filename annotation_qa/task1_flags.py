"""Build the Task 1 flag-family table from copied, read-only source CSVs.

The lung/kidney relation uses the documented RAS z-coordinate rule from
blind_sample.py. Flags are screening indicators, not adjudicated defects.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

OUTPUT_ROOT = Path(r"D:\PanTS_data\task1_v1")
SOURCE_FILES = {
    "status_taxonomy.csv": Path(r"D:\PanTS_data\status_v2\status_taxonomy.csv"),
    "v4_full_cohort_scores.csv": Path(r"D:\PanTS_data\v4_full_cohort\v4_full_cohort_scores.csv"),
    "lung_audit_all.csv": Path(r"D:\PanTS_data\lung_audit_all.csv"),
    "component_features_all.csv": Path(r"D:\PanTS_data\component_features_all.csv"),
    "scored_all.csv": Path(r"D:\PanTS_data\scored_all.csv"),
    "features_all.csv": Path(r"D:\PanTS_data\features_all.csv"),
}
KEYS = ["case_id", "organ"]
FAMILIES = ["F_geometry", "F_existing", "F_lung", "F_small", "F_range"]
LUNG_FLAGS = ["F_lung_overlap_high", "F_lung_kidney_near", "F_lung_centroid_below_liver"]


def as_bool(value) -> bool:
    if pd.isna(value):
        return False
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    return str(value).strip().lower() in {"true", "1", "yes", "y"}


def as_float(value):
    try:
        value = float(value)
        return value if np.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def thickness_bin(value):
    """Round spacing_z to 3 decimals, then use the established right-closed bins."""
    value = as_float(value)
    if value is None:
        return "unknown"
    value = round(value, 3)
    if value <= 1:
        return "<=1"
    if value <= 3:
        return "(1,3]"
    if value <= 5:
        return "(3,5]"
    return ">5"


def lung_kidney_near(row):
    """Return (flag, explanation) using blind_sample.py's RAS z-mm rule."""
    lung_mins = [as_float(row.get(k)) for k in ("lung_left_z_min_mm", "lung_right_z_min_mm")]
    kidney_mins = [as_float(row.get(k)) for k in ("kidney_left_z_min_mm", "kidney_right_z_min_mm")]
    lung_mins = [v for v in lung_mins if v is not None]
    kidney_mins = [v for v in kidney_mins if v is not None]
    extents = []
    for side in ("kidney_left", "kidney_right"):
        lo, hi = as_float(row.get(f"{side}_z_min_mm")), as_float(row.get(f"{side}_z_max_mm"))
        if lo is not None and hi is not None:
            extents.append(hi - lo)
    if not lung_mins or not kidney_mins or not extents:
        return False, "insufficient_lung_or_kidney_z_bounds"
    gap_mm = min(lung_mins) - min(kidney_mins)
    extent_mm = max(extents)
    flag = gap_mm <= 20 and extent_mm >= 60
    return flag, f"gap_mm={gap_mm:.3f}; kidney_extent_mm={extent_mm:.3f}; rule=gap<=20_and_extent>=60"


def _merge_unique(left, right, name):
    if right.duplicated(KEYS).any():
        dup = right.loc[right.duplicated(KEYS, keep=False), KEYS].head().to_dict("records")
        raise ValueError(f"{name} has duplicate keys, examples={dup}")
    return left.merge(right, on=KEYS, how="left", validate="one_to_one", suffixes=("", f"_{name}"))


def build_flags(joined: pd.DataFrame) -> pd.DataFrame:
    """Derive requested flags from already-joined source fields."""
    rows = []
    for r in joined.to_dict("records"):
        cid, organ = r["case_id"], r["organ"]
        status = str(r.get("status_v2", ""))
        volume = as_float(r.get("volume_ml"))
        empty = status == "not_assessable" or volume == 0 or as_bool(r.get("empty_mask"))
        spacing = as_float(r.get("spacing_z"))
        flags = {name: False for name in FAMILIES + LUNG_FLAGS}
        reasons = {}
        if empty:
            for name in flags:
                reasons[name] = "not_assessable_empty_mask"
        else:
            geometry = as_bool(r.get("va2a_final_flag"))
            flags["F_geometry"] = geometry
            reasons["F_geometry"] = "V_A2a final flag=true" if geometry else "V_A2a final flag=false or unavailable"

            existing = as_bool(r.get("a_triggered")) or as_bool(r.get("z_triggered"))
            flags["F_existing"] = existing
            reasons["F_existing"] = f"a_triggered={as_bool(r.get('a_triggered'))}; z_triggered={as_bool(r.get('z_triggered'))}"

            overlap_high = str(r.get("lung_overlap_flag", "")).strip().lower() == "high"
            near, near_detail = lung_kidney_near(r)
            below_values = [r.get("lung_left_centroid_below_liver"), r.get("lung_right_centroid_below_liver")]
            known_below = [as_bool(v) for v in below_values if not pd.isna(v)]
            below_liver = any(known_below)
            flags["F_lung_overlap_high"] = overlap_high
            flags["F_lung_kidney_near"] = near
            flags["F_lung_centroid_below_liver"] = below_liver
            reasons["F_lung_overlap_high"] = f"lung_overlap_flag={r.get('lung_overlap_flag', '')}"
            reasons["F_lung_kidney_near"] = near_detail
            reasons["F_lung_centroid_below_liver"] = (
                f"left={r.get('lung_left_centroid_below_liver')}; right={r.get('lung_right_centroid_below_liver')}"
            )
            flags["F_lung"] = overlap_high or near or below_liver
            reasons["F_lung"] = "; ".join(
                f"{k}={flags[k]}" for k in LUNG_FLAGS
            )

            edge_min, edge_max = r.get("touches_scan_edge_z_min"), r.get("touches_scan_edge_z_max")
            small = (
                volume is not None and 0 < volume < 50 and status == "provisional_ok"
                and not as_bool(edge_min) and not as_bool(edge_max)
                and not pd.isna(edge_min) and not pd.isna(edge_max)
            )
            flags["F_small"] = small
            reasons["F_small"] = (
                f"volume_ml={volume}; status_v2={status}; z_min_edge={edge_min}; z_max_edge={edge_max}"
            )
            tech = r.get("technical_error")
            tech_text = "" if pd.isna(tech) else str(tech)
            flags["F_range"] = status == "range_warning"
            reasons["F_range"] = tech_text if flags["F_range"] else f"status_v2={status}"

        n_families = sum(flags[name] for name in FAMILIES)
        active_reasons = [f"{name}: {reasons[name]}" for name in FAMILIES if flags[name]]
        rows.append({
            "case_id": cid, "organ": organ, "status_v2": status,
            "spacing_z": spacing, "thickness_bin": thickness_bin(spacing),
            "technical_error": "" if pd.isna(r.get("technical_error")) else str(r.get("technical_error")),
            **{name: bool(flags[name]) for name in FAMILIES},
            **{f"{name}_reason": reasons[name] for name in FAMILIES},
            **{name: bool(flags[name]) for name in LUNG_FLAGS},
            **{f"{name}_reason": reasons[name] for name in LUNG_FLAGS},
            "n_families": int(n_families),
            "reasons": " | ".join(active_reasons) if active_reasons else ("not_assessable_empty_mask" if empty else "none"),
        })
    return pd.DataFrame(rows)


def prepare_join(copies: dict[str, Path]) -> pd.DataFrame:
    status = pd.read_csv(copies["status_taxonomy.csv"], low_memory=False)
    v4 = pd.read_csv(copies["v4_full_cohort_scores.csv"], low_memory=False)
    lung = pd.read_csv(copies["lung_audit_all.csv"], low_memory=False)
    scored = pd.read_csv(copies["scored_all.csv"], low_memory=False)
    features = pd.read_csv(copies["features_all.csv"], low_memory=False)
    # component_features is copied and integrity checked as a requested input; it has no flag source field.
    component = pd.read_csv(copies["component_features_all.csv"], usecols=KEYS, low_memory=False)
    base = status[KEYS + ["status_v2", "empty_mask"]].copy()
    if base.duplicated(KEYS).any():
        raise ValueError("status_taxonomy has duplicate (case_id, organ) keys")
    if len(base) != 19802:
        raise ValueError(f"Expected 19,802 status rows, found {len(base)}")
    for name, frame in (("V4", v4), ("scored", scored), ("features", features), ("component", component)):
        if set(map(tuple, base[KEYS].astype(str).to_numpy())) != set(map(tuple, frame[KEYS].astype(str).to_numpy())):
            raise ValueError(f"{name} keys do not exactly match status_taxonomy")
    joined = base
    joined = _merge_unique(joined, v4[KEYS + ["va2a_final_flag"]], "v4")
    joined = _merge_unique(joined, scored[KEYS + ["a_triggered", "z_triggered", "lung_overlap_flag", "technical_error"]], "scored")
    joined = _merge_unique(joined, features[KEYS + ["spacing_z", "volume_ml", "touches_scan_edge_z_min", "touches_scan_edge_z_max"]], "features")
    # Case-level audit has one row per case. Attach it to every organ row.
    if lung["case_id"].duplicated().any():
        raise ValueError("lung_audit_all has duplicate case_id rows")
    lung_cols = ["case_id", "error", "lung_left_z_min_mm", "lung_right_z_min_mm",
                 "kidney_left_z_min_mm", "kidney_right_z_min_mm", "kidney_left_z_max_mm", "kidney_right_z_max_mm",
                 "lung_left_centroid_below_liver", "lung_right_centroid_below_liver"]
    joined = joined.merge(lung[lung_cols], on="case_id", how="left", validate="many_to_one")
    return joined


def summarize(result: pd.DataFrame) -> str:
    lines = [f"Rows: {len(result)}", f"Unique (case_id, organ) keys: {result[KEYS].drop_duplicates().shape[0]}"]
    nonempty = result[result.status_v2 != "not_assessable"]
    lines.append("\nPer-organ flag counts / percent of non-empty masks:")
    for organ, g in result.groupby("organ", sort=True):
        denom = int((g.status_v2 != "not_assessable").sum())
        lines.append(f"{organ}: non-empty={denom}")
        for fam in FAMILIES:
            n = int(g[fam].sum())
            lines.append(f"  {fam}: {n} / {denom} ({100*n/denom:.2f}%)" if denom else f"  {fam}: {n} / 0 (n/a)")
    lines.append("\nPairwise family overlap counts:")
    lines.append("family," + ",".join(FAMILIES))
    for a in FAMILIES:
        lines.append(a + "," + ",".join(str(int((result[a] & result[b]).sum())) for b in FAMILIES))
    for dimension, col in (("thickness bin", "thickness_bin"), ("case-ID block", "case_block")):
        temp = result.copy()
        if col == "case_block":
            nums = temp.case_id.astype(str).str.extract(r"(\d+)$", expand=False)
            num = pd.to_numeric(nums, errors="coerce")
            starts = ((num - 1) // 1000) * 1000 + 1
            ends = starts + 999
            temp[col] = [f"{int(a):04d}-{int(b):04d}" if pd.notna(a) else "unknown" for a,b in zip(starts, ends)]
        lines.append(f"\nCounts by {dimension}:")
        for key, g in temp.groupby(col, dropna=False, sort=True):
            lines.append(f"{key}: rows={len(g)}; " + ", ".join(f"{fam}={int(g[fam].sum())}" for fam in FAMILIES))
    counts = result.n_families
    lines.append("\nRows by number of true families:")
    for label, mask in (("0", counts == 0), ("1", counts == 1), ("2", counts == 2), ("3+", counts >= 3)):
        lines.append(f"{label}: {int(mask.sum())}")
    lines.append("\nPercentile-based component flags retain their fixed ranking-based rates by design; composite family rates are observed counts.")
    return "\n".join(lines)


def run():
    output_root = OUTPUT_ROOT
    if output_root.exists():
        raise FileExistsError(f"Refusing to overwrite existing output folder: {output_root}")
    missing = [str(src) for src in SOURCE_FILES.values() if not src.is_file()]
    if missing:
        raise FileNotFoundError("Missing inputs: " + ", ".join(missing))
    output_root.mkdir(parents=True)
    input_dir = output_root / "inputs"
    input_dir.mkdir()
    copies = {}
    for name, source in SOURCE_FILES.items():
        destination = input_dir / name
        shutil.copy2(source, destination)
        copies[name] = destination
    joined = prepare_join(copies)
    result = build_flags(joined)
    out_csv = output_root / "task1_flags.csv"
    result.to_csv(out_csv, index=False)
    report = summarize(result)
    (output_root / "task1_flags_summary.txt").write_text(report + "\n", encoding="utf-8")
    print(report)
    print(f"\nOutput: {out_csv}")
    print(f"Copied source inputs: {input_dir}")
    return result


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    run()


if __name__ == "__main__":
    main()
