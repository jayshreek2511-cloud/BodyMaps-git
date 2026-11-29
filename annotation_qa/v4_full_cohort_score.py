"""Apply the frozen V4 A2a/A2b scorers to full-cohort features.

The Isolation Forest and percentile reference cohort exactly match V4: all
non-empty rows per organ, including rows carrying technical_error. Such rows
and empty masks are retained in the output but their V4 score fields are blank.
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Iterable

import numpy as np

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from config import (ISOLATION_CONTAMINATION, ISOLATION_RANDOM_STATE,
                    ISOLATION_TOP_FRACTION, PERCENTILE_ANOMALY)
from score_stage0 import numeric_features
from synthetic_benchmark import A_CUTOFF, Z_CUTOFF, _variant_names, freeze_variant

DATA = Path(r"D:\PanTS_data")
FEATURES_DEFAULT = DATA / "features_all.csv"
SCORED_DEFAULT = DATA / "scored_all.csv"
BENCHMARK_DEFAULT = DATA / "synthetic_benchmark_n100_v4"
OUT_DEFAULT = DATA / "v4_full_cohort"
VARIANTS = ("V_A2a", "V_A2b")
EXPECTED_NONEMPTY = {"stomach": 9546, "colon": 9507}
EXPECTED_ROWS = 19802


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError(f"CSV has no header: {path}")
        return list(reader.fieldnames), list(reader)


def _unique_map(rows: list[dict[str, str]], key_fields: tuple[str, ...], source: str):
    result = {}
    for row in rows:
        key = tuple(row.get(field, "") for field in key_fields)
        if not all(key):
            raise ValueError(f"Blank join key in {source}: {key}")
        if key in result:
            raise ValueError(f"Duplicate key in {source}: {key}")
        result[key] = row
    return result


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes"}


def _finite_matrix(rows: list[dict[str, str]], columns: list[str]) -> np.ndarray:
    matrix = np.empty((len(rows), len(columns)), dtype=np.float64)
    for i, row in enumerate(rows):
        for j, name in enumerate(columns):
            raw = row.get(name, "")
            if raw is None or not str(raw).strip():
                raise ValueError(f"Missing V4 feature {name} at row {i}")
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError(f"Non-finite V4 feature {name} at row {i}: {raw}")
            matrix[i, j] = value
    return matrix


def _check_frozen_statistics(organ: str, variant: str, names: list[str],
                             matrix: np.ndarray, frozen_map: dict) -> float:
    """Require saved V4 cohort stats to match the exact current fit population."""
    n = len(matrix)
    median = np.median(matrix, axis=0)
    mad = np.median(np.abs(matrix - median), axis=0)
    fallback = 1.2533 * np.mean(np.abs(matrix - median), axis=0)
    max_diff = 0.0
    for i, feature in enumerate(names):
        key = (organ, variant, feature)
        if key not in frozen_map:
            raise ValueError(f"Missing frozen statistic: {key}")
        saved = frozen_map[key]
        if int(saved["cohort_n"]) != n:
            raise ValueError(f"Frozen cohort_n mismatch for {key}: {saved['cohort_n']} vs {n}")
        if not _bool(saved["included_in_variant"]):
            raise ValueError(f"Frozen-stat feature unexpectedly excluded: {key}")
        if variant == "V_A2b":
            scale = np.where(mad > 0, mad, fallback)
            active = scale > 0
        else:
            scale = np.where(mad > 0, mad, 1e-12)
            active = np.ones(len(names), dtype=bool)
        expected = {
            "median": median[i],
            "mad": mad[i],
            "mad_fallback_scale": fallback[i],
            "scale_used": scale[i] if active[i] else 0.0,
        }
        if _bool(saved["active_after_fallback"]) != bool(active[i]):
            raise ValueError(f"Frozen active-feature mismatch for {key}")
        for field, value in expected.items():
            observed = float(saved[field])
            diff = abs(observed - float(value))
            max_diff = max(max_diff, diff)
            if not np.isclose(observed, value, rtol=1e-9, atol=5e-9):
                raise ValueError(f"Frozen-stat mismatch for {key}/{field}: {observed} vs {value}")
    return max_diff


def _check_benchmark_reproduction(organ: str, variant: str, cohort_rows,
                                  result: dict, benchmark_rows: list[dict[str, str]]) -> tuple[int, float, float, int]:
    """Check refit raw scores and flags against V4's saved clean-mask sample."""
    index = {row["case_id"]: i for i, row in enumerate(cohort_rows)}
    refs = {}
    for row in benchmark_rows:
        if row.get("organ") != organ or row.get("variant") != variant:
            continue
        # case_scores repeats the same clean score on each applied corruption row.
        key = row["case_id"]
        current = (float(row["clean_a_raw"]), float(row["clean_z_raw"]),
                   _bool(row["clean_a_flag"]), _bool(row["clean_z_flag"]))
        if key in refs and refs[key] != current:
            raise ValueError(f"Inconsistent repeated V4 clean score for {organ}/{variant}/{key}")
        refs[key] = current
    if len(refs) != 100:
        raise ValueError(f"Expected 100 saved clean references for {organ}/{variant}; found {len(refs)}")
    da, dz, flag_mismatches = [], [], 0
    for case_id, stored in refs.items():
        if case_id not in index:
            raise ValueError(f"V4 clean reference case absent from full cohort: {case_id}")
        i = index[case_id]
        da.append(abs(result["raw_a"][i] - stored[0]))
        dz.append(abs(result["raw_z"][i] - stored[1]))
        flag_mismatches += int(bool(result["flag_a"][i]) != stored[2])
        flag_mismatches += int(bool(result["flag_z"][i]) != stored[3])
    max_a, max_z = max(da), max(dz)
    if max_a > 1e-9 or max_z > 1e-9 or flag_mismatches:
        raise ValueError(
            f"V4 deterministic refit check failed for {organ}/{variant}: "
            f"max raw A diff={max_a}, max raw Z diff={max_z}, flag mismatches={flag_mismatches}"
        )
    return len(refs), max_a, max_z, flag_mismatches


def _variant_prefix(variant: str) -> str:
    return variant.lower().replace("_", "")


def build_joined_rows(feature_rows: list[dict[str, str]],
                      existing_map: dict[tuple[str, str], dict[str, str]],
                      scores_by_key: dict[tuple[str, str], dict[str, dict]],
                      feature_names: list[str]) -> list[dict]:
    """Keep every source row; withhold V4 scores for empty/technical-error rows."""
    output = []
    for feature in feature_rows:
        key = (feature["case_id"], feature["organ"])
        if key not in existing_map:
            raise ValueError(f"Missing Existing QA row for {key}")
        old = existing_map[key]
        volume = float(feature.get("volume_ml") or 0.0)
        feature_error = (feature.get("technical_error") or "").strip()
        old_error = (old.get("technical_error") or "").strip()
        if feature_error != old_error:
            raise ValueError(f"technical_error mismatch for {key}: {feature_error!r} vs {old_error!r}")
        if volume <= 0:
            status = "empty_mask_not_scored"
            reason = "empty_mask"
        elif old_error:
            status = "technical_error_not_scored"
            reason = old_error
        else:
            status = "scored"
            reason = ""
            if key not in scores_by_key:
                raise ValueError(f"Missing computed V4 scores for eligible row {key}")
        row = {
            "case_id": key[0], "organ": key[1], "volume_ml": volume,
            "v4_status": status, "v4_status_reason": reason,
            "v4_training_population_included": volume > 0,
            "existing_qa_technical_error": old_error,
            "existing_qa_stage0_status": old.get("stage0_status", ""),
            "existing_qa_a": old.get("a", ""),
            "existing_qa_z": old.get("z", ""),
            "existing_qa_a_triggered": old.get("a_triggered", ""),
            "existing_qa_z_triggered": old.get("z_triggered", ""),
            "existing_qa_n_triggered": old.get("n_triggered", ""),
            "existing_qa_lung_overlap_flag": old.get("lung_overlap_flag", ""),
            "existing_qa_suspicious_flag": old.get("stage0_status") == "suspicious",
        }
        if status == "scored":
            for variant in VARIANTS:
                value = scores_by_key[key][variant]
                prefix = _variant_prefix(variant)
                row.update({
                    f"{prefix}_raw_a": value["raw_a"],
                    f"{prefix}_a_percentile": value["pct_a"],
                    f"{prefix}_a_flag": bool(value["flag_a"]),
                    f"{prefix}_raw_z": value["raw_z"],
                    f"{prefix}_z_percentile": value["pct_z"],
                    f"{prefix}_z_flag": bool(value["flag_z"]),
                    f"{prefix}_final_flag": bool(value["flag_a"] or value["flag_z"]),
                })
        else:
            for variant in VARIANTS:
                prefix = _variant_prefix(variant)
                for suffix in ("raw_a", "a_percentile", "a_flag", "raw_z",
                               "z_percentile", "z_flag", "final_flag"):
                    row[f"{prefix}_{suffix}"] = ""
        output.append(row)
    return output


def _flag_summary(rows: list[dict], organ: str) -> dict:
    eligible = [r for r in rows if r["organ"] == organ and r["v4_status"] == "scored"]
    if not eligible:
        raise ValueError(f"No score-eligible rows for {organ}")
    existing = np.array([_bool(r["existing_qa_suspicious_flag"]) for r in eligible])
    a2a = np.array([_bool(r["va2a_final_flag"]) for r in eligible])
    a2b = np.array([_bool(r["va2b_final_flag"]) for r in eligible])
    def ctab(a, b):
        return {"both": int(np.sum(a & b)), "left_only": int(np.sum(a & ~b)),
                "right_only": int(np.sum(~a & b)), "neither": int(np.sum(~a & ~b))}
    return {
        "n": len(eligible),
        "existing": int(existing.sum()), "a2a": int(a2a.sum()), "a2b": int(a2b.sum()),
        "a2a_a": sum(_bool(r["va2a_a_flag"]) for r in eligible),
        "a2a_z": sum(_bool(r["va2a_z_flag"]) for r in eligible),
        "a2b_a": sum(_bool(r["va2b_a_flag"]) for r in eligible),
        "a2b_z": sum(_bool(r["va2b_z_flag"]) for r in eligible),
        "existing_vs_a2a": ctab(existing, a2a),
        "existing_vs_a2b": ctab(existing, a2b),
        "a2a_vs_a2b": ctab(a2a, a2b),
        "existing_only_a2a": [r["case_id"] for r, x, y in zip(eligible, existing, a2a) if x and not y],
        "a2a_only_existing": [r["case_id"] for r, x, y in zip(eligible, existing, a2a) if y and not x],
        "existing_only_a2b": [r["case_id"] for r, x, y in zip(eligible, existing, a2b) if x and not y],
        "a2b_only_existing": [r["case_id"] for r, x, y in zip(eligible, existing, a2b) if y and not x],
    }


def _validate_output(rows: list[dict], expected_keys: set[tuple[str, str]]) -> None:
    keys = [(r["case_id"], r["organ"]) for r in rows]
    if len(keys) != len(set(keys)) or set(keys) != expected_keys:
        raise ValueError("Output case-organ keys are not a one-to-one copy of features_all.csv")
    for row in rows:
        if row["v4_status"] != "scored":
            continue
        for variant in VARIANTS:
            prefix = _variant_prefix(variant)
            for field in ("raw_a", "a_percentile", "raw_z", "z_percentile"):
                if not math.isfinite(float(row[f"{prefix}_{field}"])):
                    raise ValueError(f"Non-finite eligible score: {row['case_id']}/{row['organ']}/{prefix}/{field}")


def run(features_path: Path = FEATURES_DEFAULT, scored_path: Path = SCORED_DEFAULT,
        benchmark_dir: Path = BENCHMARK_DEFAULT, out_dir: Path = OUT_DEFAULT) -> dict:
    out_dir = Path(out_dir)
    if out_dir.exists():
        raise FileExistsError(f"Refusing to use existing output directory: {out_dir}")
    feature_header, feature_rows = _read_csv(features_path)
    scored_header, scored_rows = _read_csv(scored_path)
    if len(feature_rows) != EXPECTED_ROWS or len(scored_rows) != EXPECTED_ROWS:
        raise ValueError(f"Expected {EXPECTED_ROWS} feature and Existing QA rows")
    feature_map = _unique_map(feature_rows, ("case_id", "organ"), str(features_path))
    existing_map = _unique_map(scored_rows, ("case_id", "organ"), str(scored_path))
    expected_keys = set(feature_map)
    if expected_keys != set(existing_map):
        raise ValueError("features_all.csv and scored_all.csv do not have identical pair keys")
    if "volume_ml" not in feature_header or "technical_error" not in feature_header:
        raise ValueError("features_all.csv is missing volume_ml or technical_error")
    nonempty = [r for r in feature_rows if float(r.get("volume_ml") or 0.0) > 0]
    by_organ = {o: [r for r in nonempty if r["organ"] == o] for o in EXPECTED_NONEMPTY}
    counts = {o: len(by_organ[o]) for o in EXPECTED_NONEMPTY}
    if counts != EXPECTED_NONEMPTY:
        raise ValueError(f"Non-empty cohort differs from V4: {counts}")
    base_names = numeric_features(nonempty)
    if len(base_names) != 40:
        raise ValueError(f"Expected 40 V4 base features, found {len(base_names)}")
    variant_names = _variant_names(base_names)
    if any(len(variant_names[v]) != 32 for v in VARIANTS):
        raise ValueError("V_A2a/V_A2b feature set differs from the frozen 32-feature definition")
    frozen_header, frozen_rows = _read_csv(Path(benchmark_dir) / "frozen_cohort_stats.csv")
    frozen_map = {(r["organ"], r["variant"], r["feature"]): r for r in frozen_rows}
    if len(frozen_map) != len(frozen_rows):
        raise ValueError("Duplicate entries in frozen_cohort_stats.csv")
    _, benchmark_rows = _read_csv(Path(benchmark_dir) / "case_scores.csv")
    scores_by_key: dict[tuple[str, str], dict[str, dict]] = {}
    stat_diffs, ref_checks = [], []
    for organ in ("stomach", "colon"):
        organ_rows = by_organ[organ]
        for variant in VARIANTS:
            names = variant_names[variant]
            matrix = _finite_matrix(organ_rows, names)
            stat_diffs.append(_check_frozen_statistics(organ, variant, names, matrix, frozen_map))
            result = freeze_variant(matrix, names, variant)
            refs = _check_benchmark_reproduction(organ, variant, organ_rows, result, benchmark_rows)
            ref_checks.append((organ, variant, *refs))
            for i, row in enumerate(organ_rows):
                key = (row["case_id"], organ)
                scores_by_key.setdefault(key, {})[variant] = {
                    "raw_a": float(result["raw_a"][i]), "pct_a": float(result["pct_a"][i]),
                    "flag_a": bool(result["flag_a"][i]), "raw_z": float(result["raw_z"][i]),
                    "pct_z": float(result["pct_z"][i]), "flag_z": bool(result["flag_z"][i]),
                }
    output_rows = build_joined_rows(feature_rows, existing_map, scores_by_key, base_names)
    _validate_output(output_rows, expected_keys)
    eligible_by_organ = {o: sum(r["organ"] == o and r["v4_status"] == "scored" for r in output_rows)
                         for o in EXPECTED_NONEMPTY}
    expected_eligible = {"stomach": 9282, "colon": 8363}
    if eligible_by_organ != expected_eligible:
        raise ValueError(f"Unexpected eligible output counts: {eligible_by_organ}")
    summary = {o: _flag_summary(output_rows, o) for o in EXPECTED_NONEMPTY}
    status_counts = {o: dict(Counter(r["v4_status"] for r in output_rows if r["organ"] == o))
                     for o in EXPECTED_NONEMPTY}
    report_lines = [
        "V4 FULL-COHORT FEATURE SCORING",
        "V_A2a and V_A2b only; V_base is not presented as independent because it overlaps Existing QA.",
        "No DART-Seg or SegAE inference was run. Original masks, labels, and source CSVs were not changed.",
        "",
        "INPUT AND JOIN VALIDATION",
        f"features_all.csv rows: {len(feature_rows)}; scored_all.csv rows: {len(scored_rows)}.",
        f"Unique case-organ keys: {len(expected_keys)}; exact one-to-one join: PASS.",
        f"Non-empty cohort: stomach {counts['stomach']}; colon {counts['colon']}; total {len(nonempty)}.",
        f"V4 score-output eligibility (non-empty and no technical_error): stomach {eligible_by_organ['stomach']}; colon {eligible_by_organ['colon']}; total {sum(eligible_by_organ.values())}.",
        f"Output status counts: stomach {status_counts['stomach']}; colon {status_counts['colon']}.",
        "Empty and technical-error rows are retained. Their V4 score/flag fields are blank.",
        "The exact V4 fit/rank population is all non-empty rows per organ, including non-empty rows with technical_error, because that is the population recorded in the original V4 cohort statistics. Scores are withheld for technical-error rows in the output; those rows still contribute to the frozen fit and percentile reference distribution, matching V4.",
        "",
        "SCORING DEFINITION REPRODUCED",
        f"Base feature order came from score_stage0.numeric_features: {len(base_names)} features.",
        f"V_A2a/V_A2b each use {len(variant_names['V_A2a'])} features after excluding overlap_top1_label, overlap_top2_label, shape_x/y/z, and spacing_x/y/z.",
        "Robust z = 0.6745 * (feature - cohort median) / MAD; V_A2a uses 1e-12 when MAD is zero.",
        "V_A2b replaces zero MAD with 1.2533 * mean absolute deviation from the median and drops a feature only if that scale is also zero.",
        "A raw score is the mean of the top five absolute robust-z values. Z raw score is -IsolationForest.decision_function.",
        f"IsolationForest: n_estimators=200, contamination={ISOLATION_CONTAMINATION}, random_state={ISOLATION_RANDOM_STATE}; fit separately per organ and variant on the complete non-empty feature cohort.",
        f"Stable rank percentile is rank/(N-1), with mergesort order, per organ over the non-empty cohort. A flag: percentile >= {A_CUTOFF}; Z flag: percentile >= {Z_CUTOFF}.",
        "Final V4 flag is A OR Z.",
        f"Maximum absolute difference between recomputed and saved frozen statistics: {max(stat_diffs):.3g}.",
        "Deterministic refit check against V4 saved clean-sample raw scores/flags:",
    ]
    for organ, variant, nref, da, dz, mismatch in ref_checks:
        report_lines.append(f"  {organ}/{variant}: {nref} reference masks; max raw-A diff={da:.3g}; max raw-Z diff={dz:.3g}; flag mismatches={mismatch}.")
    report_lines.extend(["", "FLAG COMPARISON", "Denominator is V4 score-output-eligible pairs (non-empty and no technical_error), per organ. Existing QA flag means scored_all.stage0_status == suspicious; it includes the Existing QA status logic, not just its A/Z flags."])
    for organ, result in summary.items():
        n = result["n"]
        report_lines.append(f"\n{organ.upper()} (N={n})")
        for name, count in (("Existing QA suspicious", result["existing"]), ("V_A2a A", result["a2a_a"]),
                            ("V_A2a Z", result["a2a_z"]), ("V_A2a final (A or Z)", result["a2a"]),
                            ("V_A2b A", result["a2b_a"]), ("V_A2b Z", result["a2b_z"]),
                            ("V_A2b final (A or Z)", result["a2b"])):
            report_lines.append(f"  {name}: {count}/{n} ({100*count/n:.2f}%).")
        report_lines.append(f"  Existing vs V_A2a (both / Existing only / V4 only / neither): {result['existing_vs_a2a']['both']} / {result['existing_vs_a2a']['left_only']} / {result['existing_vs_a2a']['right_only']} / {result['existing_vs_a2a']['neither']}.")
        report_lines.append(f"  Existing vs V_A2b (both / Existing only / V4 only / neither): {result['existing_vs_a2b']['both']} / {result['existing_vs_a2b']['left_only']} / {result['existing_vs_a2b']['right_only']} / {result['existing_vs_a2b']['neither']}.")
        report_lines.append(f"  V_A2a vs V_A2b (both / A2a only / A2b only / neither): {result['a2a_vs_a2b']['both']} / {result['a2a_vs_a2b']['left_only']} / {result['a2a_vs_a2b']['right_only']} / {result['a2a_vs_a2b']['neither']}.")
        for key, title in (("existing_only_a2a", "Existing QA suspicious but not V_A2a"),
                           ("a2a_only_existing", "V_A2a suspicious but not Existing QA"),
                           ("existing_only_a2b", "Existing QA suspicious but not V_A2b"),
                           ("a2b_only_existing", "V_A2b suspicious but not Existing QA")):
            cases = result[key]
            report_lines.append(f"  {title}: {len(cases)} case-organ rows: " + (", ".join(cases) if cases else "none"))
    report_lines.extend([
        "",
        "LIMITATIONS",
        "A V4 anomaly flag is not a confirmed annotation error. Fewer or more flags do not establish fewer or more genuine defects.",
        "Existing QA A/Z flags use the existing Stage 0 scores; V4 ranks only the non-empty cohort. The comparison is restricted to rows with no technical_error, but the percentile reference populations differ by definition.",
        "V4 variants were tested on synthetic corruptions. This full-cohort application creates real-feature anomaly scores; it does not provide human-validated accuracy or clinical validation.",
        "Human review is needed to assess false positives and missed defects.",
    ])
    report_text = "\n".join(report_lines) + "\n"
    fields = [
        "case_id", "organ", "volume_ml", "v4_status", "v4_status_reason",
        "v4_training_population_included", "existing_qa_technical_error", "existing_qa_stage0_status",
        "existing_qa_a", "existing_qa_z", "existing_qa_a_triggered", "existing_qa_z_triggered",
        "existing_qa_n_triggered", "existing_qa_lung_overlap_flag", "existing_qa_suspicious_flag",
    ]
    for variant in VARIANTS:
        p = _variant_prefix(variant)
        fields.extend([f"{p}_raw_a", f"{p}_a_percentile", f"{p}_a_flag",
                       f"{p}_raw_z", f"{p}_z_percentile", f"{p}_z_flag", f"{p}_final_flag"])
    out_dir.mkdir(parents=True, exist_ok=False)
    csv_path = out_dir / "v4_full_cohort_scores.csv"
    report_path = out_dir / "v4_full_cohort_report.txt"
    with csv_path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(output_rows)
    with report_path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(report_text)
    print(f"Wrote {len(output_rows)} rows to {csv_path}")
    print(f"Wrote report to {report_path}")
    for organ, result in summary.items():
        print(f"{organ}: eligible={result['n']}; Existing QA={result['existing']}; V_A2a={result['a2a']}; V_A2b={result['a2b']}")
    return {"rows": output_rows, "summary": summary, "csv": csv_path, "report": report_path}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features", type=Path, default=FEATURES_DEFAULT)
    parser.add_argument("--scored", type=Path, default=SCORED_DEFAULT)
    parser.add_argument("--benchmark-dir", type=Path, default=BENCHMARK_DEFAULT)
    parser.add_argument("--out-dir", type=Path, default=OUT_DEFAULT)
    args = parser.parse_args(argv)
    run(args.features, args.scored, args.benchmark_dir, args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
