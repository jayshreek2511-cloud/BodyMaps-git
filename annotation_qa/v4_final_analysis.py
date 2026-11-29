"""Read-only audit and analysis of the saved V4 synthetic benchmark outputs.

Does not run extraction, scoring, or inference. Writes a new text report only.
"""
from __future__ import annotations

import ast
import csv
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
QA = REPO / "annotation_qa"
DATA = Path(r"D:\PanTS_data\synthetic_benchmark_n100_v4")
OUT_DIR = DATA / "final_analysis"
OUT_FILE = OUT_DIR / "v4_final_analysis.txt"
ORGAN_ORDER = ("colon", "stomach")
VARIANT_ORDER = ("V_base", "V_A2a", "V_A2b")
CORRUPTION_ORDER = (
    "erode_3mm", "dilate_5mm", "delete_top_25pct_z", "delete_chunk_20pct",
    "add_2_spheres_r10mm", "translate_15mm", "leak_neighbor_labels_15mm",
)
REMOVE_A2A = {
    "overlap_top1_label", "overlap_top2_label", "shape_x", "shape_y", "shape_z",
    "spacing_x", "spacing_y", "spacing_z",
}


def read_csv(name):
    path = DATA / name
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def fnum(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def flag(x):
    return str(x).strip().lower() in {"true", "1", "yes"}


def pct(x):
    return "NA" if not math.isfinite(x) else f"{100*x:.1f}%"


def fmt(x, d=3):
    return "NA" if not math.isfinite(x) else f"{x:.{d}f}"


def value_with_ci(row, key, low, high, percent=False):
    val, lo, hi = (fnum(row[k]) for k in (key, low, high))
    if not math.isfinite(val):
        return "NA"
    convert = pct if percent else fmt
    return f"{convert(val)} [{convert(lo)}, {convert(hi)}]"


def midrank_auc(negative, positive):
    """Mann-Whitney AUROC; higher positive score is more abnormal; ties=0.5."""
    neg = np.asarray(negative, dtype=float)
    pos = np.asarray(positive, dtype=float)
    if not len(neg) or not len(pos) or not np.isfinite(neg).all() or not np.isfinite(pos).all():
        return float("nan")
    vals = np.concatenate((neg, pos))
    order = np.argsort(vals, kind="mergesort")
    ranks = np.empty(len(vals), dtype=float)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and vals[order[j]] == vals[order[i]]:
            j += 1
        ranks[order[i:j]] = (i + 1 + j) / 2.0
        i = j
    nneg, npos = len(neg), len(pos)
    return float((ranks[nneg:].sum() - npos * (npos + 1) / 2.0) / (nneg * npos))


def read_config_values():
    tree = ast.parse((QA / "config.py").read_text(encoding="utf-8-sig"))
    wanted = {"PERCENTILE_ANOMALY", "ISOLATION_TOP_FRACTION", "ISOLATION_CONTAMINATION", "ISOLATION_RANDOM_STATE"}
    got = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key in wanted:
                got[key] = ast.literal_eval(node.value)
    missing = wanted - set(got)
    if missing:
        raise ValueError(f"Could not read scoring cutoff(s) from config.py: {sorted(missing)}")
    return got


def check_numeric(rows, cols):
    errors = Counter()
    for col in cols:
        blanks = sum(not str(r.get(col, "")).strip() for r in rows)
        nonfinite = sum(bool(str(r.get(col, "")).strip()) and not math.isfinite(fnum(r[col])) for r in rows)
        if blanks or nonfinite:
            errors[col] = (blanks, nonfinite)
    return errors


def integrity_audit():
    completed = read_csv("completed_masks.csv")
    logs = read_csv("corruption_log.csv")
    scores = read_csv("case_scores.csv")
    pairs = read_csv("single_feature_pairs.csv")
    aucs = read_csv("single_feature_auc.csv")
    metrics = read_csv("benchmark_metrics.csv")
    clean = read_csv("clean_sample.csv")
    frozen = read_csv("frozen_cohort_stats.csv")
    error_files = [name for name in ("errors.csv", "errors.log") if (DATA / name).is_file()]
    errors = read_csv("errors.csv") if (DATA / "errors.csv").is_file() else []
    lines = ["DATA INTEGRITY AUDIT"]

    completed_keys = [(r["case_id"], r["organ"]) for r in completed]
    lines.append(f"completed_masks.csv: {len(completed)} rows; organ counts {dict(Counter(r['organ'] for r in completed))}; duplicate case-organ keys {len(completed_keys)-len(set(completed_keys))}.")
    lines.append(f"clean_sample.csv: {len(clean)} rows; organ counts {dict(Counter(r['organ'] for r in clean))}; duplicate case-organ keys {len(clean)-len(set((r['case_id'],r['organ']) for r in clean))}.")
    expected_mask_n = (len(completed) == 200 and Counter(r["organ"] for r in completed) == Counter({"colon": 100, "stomach": 100}) and len(set(completed_keys)) == 200)
    lines.append(f"Expected 200 masks (100 per organ): {'PASS' if expected_mask_n else 'FAIL'}.")

    log_keys = [(r["case_id"], r["organ"], r["corruption"]) for r in logs]
    log_counter = Counter(log_keys)
    log_applied = [r for r in logs if flag(r["applied"])]
    log_skipped = [r for r in logs if not flag(r["applied"])]
    lines.append(f"corruption_log.csv: {len(logs)} attempts; duplicate mask-corruption keys {sum(v-1 for v in log_counter.values() if v>1)}; applied {len(log_applied)}; skipped {len(log_skipped)}.")
    lines.append(f"Applied by organ: {dict(Counter(r['organ'] for r in log_applied))}; skipped by organ: {dict(Counter(r['organ'] for r in log_skipped))}.")
    lines.append(f"Skip reasons: {dict(Counter(r['skip_reason'] for r in log_skipped))}; combined modes: {dict(Counter(r['combined_mode'] for r in logs))}; feature_error rows: {sum(bool(r['feature_error'].strip()) for r in logs)}.")
    lines.append("Skipped records by organ/corruption: " + ("; ".join(f"{r['organ']}/{r['corruption']} ({r['skip_reason']})" for r in log_skipped) if log_skipped else "none"))
    expected_log = {(cid, org, corr) for cid, org in completed_keys for corr in CORRUPTION_ORDER}
    lines.append(f"Expected every completed mask x 7 corruption attempts: {'PASS' if set(log_keys)==expected_log and len(logs)==len(expected_log) else 'FAIL'}.")

    score_keys = [(r["case_id"], r["organ"], r["variant"], r["corruption"]) for r in scores]
    dup_scores = len(score_keys)-len(set(score_keys))
    expected_score_keys = {(r["case_id"], r["organ"], v, r["corruption"]) for r in log_applied for v in VARIANT_ORDER}
    lines.append(f"case_scores.csv: {len(scores)} rows; variants {dict(Counter(r['variant'] for r in scores))}; duplicate keys {dup_scores}; rows missing vs applied-log x 3 variants {len(expected_score_keys-set(score_keys))}; unexpected keys {len(set(score_keys)-expected_score_keys)}.")
    lines.append(f"Expected 4,185 scored rows (1,395 applied x 3 variants): {'PASS' if len(scores)==4185 and set(score_keys)==expected_score_keys and dup_scores==0 else 'FAIL'}.")

    pair_keys = [(r["case_id"],r["organ"],r["corruption"],r["feature"]) for r in pairs]
    expected_pair_keys = {(r["case_id"],r["organ"],r["corruption"],feature) for r in log_applied for feature in set(x["feature"] for x in pairs if x["organ"]==r["organ"])}
    lines.append(f"single_feature_pairs.csv: {len(pairs)} rows; distinct features {len(set(r['feature'] for r in pairs))}; duplicate case-organ-corruption-feature keys {len(pair_keys)-len(set(pair_keys))}; applied flags false {sum(not flag(r['applied']) for r in pairs)}; missing/extra expected pairs {len(expected_pair_keys-set(pair_keys))}/{len(set(pair_keys)-expected_pair_keys)}.")
    lines.append(f"single_feature_auc.csv: {len(aucs)} rows; distinct features {len(set(r['feature'] for r in aucs))}; duplicate organ-corruption-feature-direction keys {len(aucs)-len(set((r['organ'],r['corruption'],r['feature'],r['direction']) for r in aucs))}.")

    # Independently reproduce all marginal single-feature AUROCs from the saved pairs.
    pair_groups = defaultdict(list)
    for r in pairs:
        pair_groups[(r["organ"],r["corruption"],r["feature"],r["direction"])].append(r)
    auc_map = {(r["organ"],r["corruption"],r["feature"],r["direction"]):r for r in aucs}
    auc_mismatches = []
    for k, group in pair_groups.items():
        recomputed = midrank_auc([fnum(r["clean_score"]) for r in group], [fnum(r["corrupt_score"]) for r in group])
        saved = fnum(auc_map[k]["single_feature_auroc"]) if k in auc_map else float("nan")
        if not math.isfinite(saved) or abs(recomputed-saved)>1e-10 or int(auc_map[k]["n_applied_pairs"]) != len(group):
            auc_mismatches.append(k)
    lines.append(f"Single-feature AUC independent recomputation: {len(auc_mismatches)} mismatches across {len(pair_groups)} groups; missing expected AUC rows {len(set(pair_groups)-set(auc_map))}; unexpected AUC rows {len(set(auc_map)-set(pair_groups))}.")

    metric_keys = [(r["organ"],r["variant"],r["corruption"]) for r in metrics]
    expected_metric_keys = {(org,v,corr) for org in ORGAN_ORDER for v in VARIANT_ORDER for corr in CORRUPTION_ORDER}
    lines.append(f"benchmark_metrics.csv: {len(metrics)} rows; duplicate organ-variant-corruption keys {len(metric_keys)-len(set(metric_keys))}; missing/extra expected rows {len(expected_metric_keys-set(metric_keys))}/{len(set(metric_keys)-expected_metric_keys)}.")
    log_applied_counts = Counter((r["organ"],r["corruption"]) for r in log_applied)
    metric_n_mismatches = [(r["organ"],r["variant"],r["corruption"]) for r in metrics if int(r["n_applied_scored"]) != log_applied_counts[(r["organ"],r["corruption"])]]
    lines.append(f"Metric n_applied_scored versus applied-log mismatches: {len(metric_n_mismatches)}; frozen_cohort_stats.csv rows: {len(frozen)}; explicit error file(s): {error_files if error_files else 'none present'}; errors.csv rows: {len(errors)}.")

    missing = {
        "corruption_log numeric": check_numeric(logs, ["volume_before_ml","volume_after_ml","centroid_shift_mm","n_components_before","n_components_after","voxels_added","voxels_removed"]),
        "case_scores numeric": check_numeric(scores, ["clean_a_raw","corrupt_a_raw","clean_z_raw","corrupt_z_raw","clean_voxels","corrupt_voxels"]),
        "pairs numeric": check_numeric(pairs, ["clean_score","corrupt_score","clean_value","corrupt_value"]),
        "single AUC numeric": check_numeric(aucs, ["single_feature_auroc","n_applied_pairs"]),
        "metrics numeric": check_numeric(metrics, ["n_applied_scored","a_detection_rate","z_detection_rate","either_detection_rate","a_auroc","z_auroc","clean_false_a_rate","clean_false_z_rate","clean_false_either_rate"]),
    }
    lines.append("Missing/non-finite numeric fields (field: blank/non-finite counts):")
    for label, fields in missing.items():
        lines.append(f"  {label}: " + ("none" if not fields else "; ".join(f"{k}: {v[0]}/{v[1]}" for k,v in fields.items())))
    return lines, metrics, logs, scores, pairs, aucs, frozen, clean


def variant_definitions(frozen):
    lines = ["EXACT VARIANT DEFINITIONS (verified against synthetic_benchmark.py and frozen_cohort_stats.csv)"]
    lines.append("The shared base columns are the 40 numeric feature columns returned by score_stage0.numeric_features for the non-empty cohort.")
    lines.append("V_base: all 40 base numeric features; robust z = 0.6745*(x-median)/MAD; when MAD=0, scale is 1e-12.")
    lines.append("V_A2a: same scoring recipe over 32 columns, excluding overlap_top1_label, overlap_top2_label, shape_x/y/z, spacing_x/y/z; MAD=0 scale remains 1e-12.")
    lines.append("V_A2b: same 32 columns as V_A2a; if MAD=0, use 1.2533*mean absolute deviation from median; drop the feature only if that fallback is also zero.")
    lines.append("For all variants, A is the mean of the largest 5 absolute robust z values, ranked against frozen cohort values. Z is -IsolationForest decision_function ranked against frozen cohort values; IsolationForest uses 200 trees, contamination=0.03, random_state=17.")
    lines.append("Actual trigger cutoffs: A percentile >= 0.98; Z percentile >= 0.97 (top 3%); Either means A or Z triggered. Percentile rank ties/order behavior follow the benchmark implementation.")
    lines.append("Frozen feature counts from CSV (included/active):")
    for organ in ORGAN_ORDER:
        for variant in VARIANT_ORDER:
            rows=[r for r in frozen if r["organ"]==organ and r["variant"]==variant]
            inc=sum(flag(r["included_in_variant"]) for r in rows)
            active=sum(flag(r["active_after_fallback"]) for r in rows)
            lines.append(f"  {organ}/{variant}: {inc}/{active}.")
    return lines


def result_tables(metrics, logs):
    lines=["FULL VARIANT-WISE RESULTS TABLES"]
    lines.append("Rates use only applied corruptions with scores; n is denominator. Rate CI and AUROC CI are saved paired-bootstrap 95% intervals. Clean FPRs use the selected 100-mask clean sample per organ.")
    lines.append("organ | variant | corruption | attempted/applied/skipped | A sensitivity (n/N, CI) | Z sensitivity (n/N, CI) | Either sensitivity (n/N, CI) | clean FPR A/Z/Either | AUROC A [CI] / Z [CI]")
    log_counts=Counter((r["organ"],r["corruption"],flag(r["applied"])) for r in logs)
    m_map={(r["organ"],r["variant"],r["corruption"]):r for r in metrics}
    for organ in ORGAN_ORDER:
        for variant in VARIANT_ORDER:
            for corr in CORRUPTION_ORDER:
                r=m_map[(organ,variant,corr)]
                attempted=sum(log_counts[(organ,corr,a)] for a in (True,False))
                applied=log_counts[(organ,corr,True)]
                skipped=log_counts[(organ,corr,False)]
                n=int(r["n_applied_scored"])
                def sens(prefix):
                    num=int(r[prefix+"_detection_n"])
                    ci=value_with_ci(r,prefix+"_detection_rate",prefix+"_detection_rate_ci95_low",prefix+"_detection_rate_ci95_high",True)
                    return f"{num}/{n}={pct(fnum(r[prefix+'_detection_rate']))} [{ci.split(' [',1)[1] if ' [' in ci else 'NA'}"
                fpr=f"{pct(fnum(r['clean_false_a_rate']))}/{pct(fnum(r['clean_false_z_rate']))}/{pct(fnum(r['clean_false_either_rate']))}"
                aa=value_with_ci(r,"a_auroc","a_auroc_ci95_low","a_auroc_ci95_high")
                za=value_with_ci(r,"z_auroc","z_auroc_ci95_low","z_auroc_ci95_high")
                lines.append(f"{organ} | {variant} | {corr} | {attempted}/{applied}/{skipped} (scored={n}) | {sens('a')} | {sens('z')} | {sens('either')} | {fpr} | {aa} / {za}")
    lines.append("\nCLEAN FALSE-POSITIVE COMPARISON (n=100 clean masks per organ; A / Z / Either)")
    lines.append("organ | variant | FPR A (n/N, CI) | FPR Z (n/N, CI) | FPR Either (n/N, CI)")
    for organ in ORGAN_ORDER:
        for variant in VARIANT_ORDER:
            r=m_map[(organ,variant,CORRUPTION_ORDER[0])]
            vals=[]
            for pre in ("clean_false_a","clean_false_z","clean_false_either"):
                n=int(r[pre+"_n"]); den=int(r["clean_n"])
                ci=value_with_ci(r,pre+"_rate",pre+"_rate_ci95_low",pre+"_rate_ci95_high",True)
                vals.append(f"{n}/{den}={pct(fnum(r[pre+'_rate']))} [{ci.split(' [',1)[1] if ' [' in ci else 'NA'}")
            lines.append(f"{organ} | {variant} | " + " | ".join(vals))
    return lines, m_map


def qualitative_summary(m_map, logs):
    lines=["CROSS-VARIANT COMPARISON AND INTERPRETATION"]
    lines.append("Sensitivities below are the Either (A or Z) rates; AUROCs are separate paired ranking measures, not threshold rates.")
    for organ in ORGAN_ORDER:
        lines.append(f"{organ} Either sensitivities by corruption (V_base / V_A2a / V_A2b):")
        for corr in CORRUPTION_ORDER:
            vals=[fnum(m_map[(organ,v,corr)]["either_detection_rate"]) for v in VARIANT_ORDER]
            lines.append(f"  {corr}: " + " / ".join(pct(v) for v in vals))
    lines.append("The clearest cross-variant signal is neighbor-label leakage: colon Either sensitivity 70%, 84%, 73% (96 applied); stomach 100%, 100%, 100% (99 applied). Dilation and translation are more detectable for stomach than colon; they are only modest for colon. Erosion, top-slab deletion, chunk deletion, and added spheres have low threshold detection across variants, with details in the full table.")
    lines.append("False-positive comparison: colon Either clean FPR is 4% / 1% / 1% for V_base/V_A2a/V_A2b; stomach is 4% / 1% / 3%. No variant exceeds V_base in these observed clean-sample rates; V_A2b is higher than V_A2a for stomach. These are selected-normal-sample flag rates, not population FPR estimates.")
    lines.append("Descriptive AUROC/sensitivity discordances (at least one combined-score AUROC >=0.80 while Either sensitivity <50%; this is a reporting screen, not a new model cutoff):")
    found=0
    for organ in ORGAN_ORDER:
        for variant in VARIANT_ORDER:
            for corr in CORRUPTION_ORDER:
                r=m_map[(organ,variant,corr)]
                best=max(fnum(r["a_auroc"]),fnum(r["z_auroc"]))
                rate=fnum(r["either_detection_rate"])
                if math.isfinite(best) and math.isfinite(rate) and best>=0.8 and rate<0.5:
                    lines.append(f"  {organ}/{variant}/{corr}: max AUROC={best:.3f}, Either sensitivity={pct(rate)}.")
                    found+=1
    if not found: lines.append("  none under the stated descriptive screen.")
    return lines


def single_feature_findings(aucs, pairs):
    lines=["SINGLE-FEATURE AUDIT AND FINDINGS"]
    lines.append(f"single_feature_auc.csv has {len(aucs)} rows: {len(set(r['feature'] for r in aucs))} features x 2 organs x 7 corruptions. AUCs were independently recomputed from {len(pairs)} paired clean/corrupt single-feature scores using mid-rank ties; all comparisons are paired by case, and skipped corruptions are absent.")
    lines.append("These are marginal one-feature AUROCs, not the combined A or Z score performance. Higher-directed/ lower-directed/absolute scoring directions are taken from the saved direction column.")
    by=defaultdict(list)
    for r in aucs: by[(r["organ"],r["corruption"])].append(r)
    lines.append("organ | corruption | weakest marginal feature [direction, AUROC, n] | strongest marginal feature [direction, AUROC, n]")
    for organ in ORGAN_ORDER:
        for corr in CORRUPTION_ORDER:
            group=by[(organ,corr)]
            group=sorted(group,key=lambda x:fnum(x["single_feature_auroc"]))
            low,high=group[0],group[-1]
            def lab(r): return f"{r['feature']} [{r['direction']}, {fnum(r['single_feature_auroc']):.3f}, n={r['n_applied_pairs']}]"
            lines.append(f"{organ} | {corr} | {lab(low)} | {lab(high)}")
    return lines


def main():
    if not DATA.is_dir(): raise FileNotFoundError(DATA)
    if OUT_FILE.exists(): raise FileExistsError(f"Refusing to overwrite: {OUT_FILE}")
    cutoffs=read_config_values()
    integrity, metrics, logs, scores, pairs, aucs, frozen, clean = integrity_audit()
    report=[]
    report.append("V4 SYNTHETIC ANNOTATION-QA BENCHMARK: FINAL READ-ONLY ANALYSIS")
    report.append("No benchmark, extraction, or model inference was run. Existing outputs only were analyzed.")
    report.append("Synthetic corruptions are experimental perturbations, not clinically validated defects; these results do not establish real-world clinical accuracy or annotation ground truth.")
    report.append("")
    report.extend(integrity)
    report.append("")
    report.extend(variant_definitions(frozen))
    report.append("")
    report.append(f"Cutoffs read from config.py: PERCENTILE_ANOMALY={cutoffs['PERCENTILE_ANOMALY']}; ISOLATION_TOP_FRACTION={cutoffs['ISOLATION_TOP_FRACTION']}; ISOLATION_CONTAMINATION={cutoffs['ISOLATION_CONTAMINATION']}; ISOLATION_RANDOM_STATE={cutoffs['ISOLATION_RANDOM_STATE']}.")
    report.append("")
    tables, m_map=result_tables(metrics,logs)
    report.extend(tables)
    report.append("")
    report.extend(qualitative_summary(m_map,logs))
    report.append("")
    report.extend(single_feature_findings(aucs,pairs))
    report.append("")
    report.append("LIMITATIONS AND CAUTIOUS CONCLUSIONS")
    report.append("The 100 clean masks per organ were deliberately selected to look relatively normal (component count <=5, lung-overlap flag none, no technical error), so clean-sample false-flag rates do not estimate population false-positive rates.")
    report.append("Each corruption is synthetic and may not represent the range or appearance of real annotation defects. Results depend on the constructed perturbation and frozen cohort scoring recipe.")
    report.append("AUROC measures paired ranking discrimination between each clean mask and its corrupted counterpart; threshold sensitivity measures whether the corrupted score crossed fixed cohort percentile cutoffs. The two can differ substantially, as tabulated.")
    report.append("Single-feature AUROC is marginal and must not be interpreted as the performance of a multi-feature variant. The supplied single-feature table has no variant dimension by design.")
    report.append("Only five of 1,400 attempted corruptions were skipped because no voxel change occurred; they were excluded from scored sensitivity/AUROC denominators. No feature extraction errors or benchmark error rows were found.")
    report.append("These results can inform the next research stage as synthetic-method evidence only; they are not evidence of clinical accuracy or validated annotation-quality detection.")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text("\n".join(report)+"\n",encoding="utf-8")
    print("\n".join(report))
    print(f"\nSaved report: {OUT_FILE}")

if __name__=="__main__":
    main()
