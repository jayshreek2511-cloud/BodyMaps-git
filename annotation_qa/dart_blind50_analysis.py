"""Read-only DART-Seg blind-50 metric and review analysis.

Reads existing result/review files and writes one text report only under
D:\\PanTS_data\\dart_blind50_full_raw\\analysis\\.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path
from collections import Counter

import numpy as np
from scipy.stats import mannwhitneyu, spearmanr
import nibabel as nib

ROOT = Path(r"D:\PanTS_data")
RAW = ROOT / "dart_blind50_full_raw"
BLIND = ROOT / "blind_block1001_2000"
OUT_DIR = RAW / "analysis"
OUT_FILE = OUT_DIR / "dart_blind50_analysis.txt"
TOL = 1e-4
VERDICTS = ("yes", "no", "cannot tell")
GROUPS = ("P", "C", "S")
SEED = 42
BOOTSTRAPS = 2000


def read_csv(path: Path, encodings=("utf-8-sig", "cp1252")):
    last = None
    for encoding in encodings:
        try:
            with path.open("r", encoding=encoding, newline="") as f:
                return list(csv.DictReader(f)), encoding
        except UnicodeDecodeError as exc:
            last = exc
    raise last


def number(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def fmt(value, digits=4):
    return "NA" if not math.isfinite(value) else f"{value:.{digits}f}"


def load_mask(path: Path):
    # Match the benchmark loader: canonicalize each NIfTI to RAS without resampling.
    img = nib.as_closest_canonical(nib.load(str(path)))
    data = np.asanyarray(img.dataobj)
    return img, data > 0


def grids_match(a, b):
    return tuple(a.shape[:3]) == tuple(b.shape[:3]) and np.allclose(
        np.asarray(a.affine), np.asarray(b.affine), rtol=0, atol=TOL
    )


def bootstrap_spearman(x, y, seed):
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(x) < 3 or len(np.unique(x)) < 2 or len(np.unique(y)) < 2:
        return float("nan"), float("nan"), 0
    rho = float(spearmanr(x, y).statistic)
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(BOOTSTRAPS):
        ix = rng.integers(0, len(x), len(x))
        if len(np.unique(x[ix])) < 2 or len(np.unique(y[ix])) < 2:
            continue
        v = float(spearmanr(x[ix], y[ix]).statistic)
        if math.isfinite(v):
            vals.append(v)
    if not vals:
        return rho, float("nan"), 0
    lo, hi = np.percentile(vals, [2.5, 97.5])
    return rho, (float(lo), float(hi)), len(vals)


def append_metric_table(lines, organ, records):
    lines.append(f"\n{organ.upper()} DICE AND VOLUME RATIO BY GROUP x VERDICT")
    lines.append("group | verdict | n | Dice median/min/max | volume ratio median/min/max")
    for group in GROUPS:
        for verdict in VERDICTS:
            cells = [r for r in records if r["group"] == group and r["verdict"] == verdict]
            dice = np.array([r["dice"] for r in cells if math.isfinite(r["dice"])], dtype=float)
            ratios = np.array([r["ratio"] for r in cells if math.isfinite(r["ratio"])], dtype=float)
            dstat = "NA" if not len(dice) else "/".join(fmt(float(x)) for x in (np.median(dice), np.min(dice), np.max(dice)))
            rstat = "NA" if not len(ratios) else "/".join(fmt(float(x)) for x in (np.median(ratios), np.min(ratios), np.max(ratios)))
            lines.append(f"{group} | {verdict} | {len(cells)} | {dstat} | {rstat}")


def main():
    report = []
    report.append("DART-Seg blind-50 review-linked analysis")
    report.append("The sample was selected by lung position. These are model-agreement statistics, not ground truth.")
    report.append(f"Spearman intervals: paired case bootstrap, percentile 95% CI, {BOOTSTRAPS} resamples, seed {SEED}.")

    metrics, _ = read_csv(RAW / "stomach_colon_metrics.csv")
    reviews, review_encoding = read_csv(BLIND / "sample_blind.csv")
    keys, _ = read_csv(BLIND / "sample_KEY.csv")
    supplement, _ = read_csv(BLIND / "colon_lung_review_supplement.csv")

    if len(reviews) != 50 or len(keys) != 50:
        raise ValueError(f"Expected 50 review/key rows, got {len(reviews)}/{len(keys)}")
    review_map = {r["blind_id"].strip(): r for r in reviews}
    key_map = {r["blind_id"].strip(): r for r in keys}
    if len(review_map) != len(reviews) or len(key_map) != len(keys):
        raise ValueError("Duplicate blind_id in review or key CSV")
    metric_map = {}
    for m in metrics:
        k = (m["blind_id"].strip(), m["organ"].strip().lower())
        if k in metric_map:
            raise ValueError("Duplicate blind_id/organ metric row")
        metric_map[k] = m
    if len(metrics) != 100:
        raise ValueError(f"Expected 100 stomach/colon metric rows, got {len(metrics)}")
    if set(review_map) != set(key_map):
        raise ValueError("Review and key blind IDs do not match")
    for blind_id in review_map:
        if not any(k[0] == blind_id for k in metric_map):
            raise ValueError("A reviewed blind ID has no DART metric rows")

    # S is a case-organ sample; P and C include both organ rows.
    joined = {"colon": [], "stomach": []}
    for (blind_id, organ), m in metric_map.items():
        key = key_map[blind_id]
        group = key["group"].strip().upper()
        if group == "S" and key.get("organ", "").strip().lower() != organ:
            continue
        review = review_map[blind_id]
        verdict_field = "colon_ok" if organ == "colon" else "stomach_ok"
        verdict = (review.get(verdict_field) or "").strip().lower()
        if verdict not in VERDICTS:
            raise ValueError(f"Invalid or missing {verdict_field} value")
        ref = number(m.get("reference_voxels"))
        pred = number(m.get("prediction_voxels"))
        ratio = pred / ref if math.isfinite(ref) and ref > 0 and math.isfinite(pred) else float("nan")
        joined[organ].append({
            "blind_id": blind_id, "case_id": key["case_id"].strip(), "group": group,
            "verdict": verdict, "dice": number(m.get("dice")), "ratio": ratio,
            "metric_status": (m.get("metric_status") or "").strip().lower(),
        })

    report.append(f"Review CSV encoding used: {review_encoding}; metrics rows: {len(metrics)}; analyzed case-organ rows: colon {len(joined['colon'])}, stomach {len(joined['stomach'])}.")
    report.append("S-group inclusion follows sample_KEY organ selection; the unselected organ rows for S cases are excluded.")
    for organ in ("colon", "stomach"):
        vc = Counter(r["verdict"] for r in joined[organ])
        report.append(f"{organ} verdict counts in analyzed rows: yes={vc.get('yes',0)}, no={vc.get('no',0)}, cannot tell={vc.get('cannot tell',0)}.")
    for organ in ("colon", "stomach"):
        append_metric_table(report, organ, joined[organ])

    report.append("\nGROUP P DICE DISTRIBUTIONS AND MANN-WHITNEY")
    report.append("P-group Dice summaries by verdict; Mann-Whitney compares yes vs no only, excluding cannot tell.")
    report.append("organ | verdict | n | median/min/max Dice")
    for organ in ("colon", "stomach"):
        p_rows = [r for r in joined[organ] if r["group"] == "P"]
        for verdict in VERDICTS:
            vals = np.array([r["dice"] for r in p_rows if r["verdict"] == verdict and math.isfinite(r["dice"])])
            stat = "NA" if not len(vals) else "/".join(fmt(float(x)) for x in (np.median(vals), np.min(vals), np.max(vals)))
            report.append(f"{organ} | {verdict} | {len(vals)} | {stat}")
        yes = np.array([r["dice"] for r in p_rows if r["verdict"] == "yes" and math.isfinite(r["dice"])])
        no = np.array([r["dice"] for r in p_rows if r["verdict"] == "no" and math.isfinite(r["dice"])])
        if len(yes) < 2 or len(no) < 2:
            report.append(f"{organ} | yes vs no | n_yes={len(yes)} | n_no={len(no)} | too small to interpret (each group requires at least 2 observations)")
        else:
            test = mannwhitneyu(yes, no, alternative="two-sided", method="auto")
            report.append(f"{organ} | yes vs no | n_yes={len(yes)} | n_no={len(no)} | U={test.statistic:.4g} | two-sided p={test.pvalue:.6g}")

    # Compute DART colon prediction overlap with the union of the two original lung masks.
    report.append("\nDART COLON PREDICTION FRACTION INSIDE LABEL LUNGS")
    report.append("group | verdict | n valid / rows | median fraction | min | max | unavailable")
    overlap_by_id = {}
    overlap_errors = 0
    for r in joined["colon"]:
        bid, cid = r["blind_id"], r["case_id"]
        try:
            pred_path = RAW / "preds" / bid / "colon.nii.gz"
            left_path = ROOT / "labels" / cid / "segmentations" / "lung_left.nii.gz"
            right_path = ROOT / "labels" / cid / "segmentations" / "lung_right.nii.gz"
            pi, pm = load_mask(pred_path)
            li, lm = load_mask(left_path)
            ri, rm = load_mask(right_path)
            if not grids_match(pi, li) or not grids_match(pi, ri) or not grids_match(li, ri):
                raise ValueError("grid mismatch")
            denom = int(pm.sum())
            overlap_by_id[bid] = float((pm & (lm | rm)).sum() / denom) if denom else float("nan")
        except Exception:
            overlap_by_id[bid] = float("nan")
            overlap_errors += 1
    for group in GROUPS:
        for verdict in VERDICTS:
            cells = [r for r in joined["colon"] if r["group"] == group and r["verdict"] == verdict]
            vals = np.array([overlap_by_id[r["blind_id"]] for r in cells if math.isfinite(overlap_by_id[r["blind_id"]])])
            stat = "NA" if not len(vals) else f"{np.median(vals):.6f} | {np.min(vals):.6f} | {np.max(vals):.6f}"
            report.append(f"{group} | {verdict} | {len(vals)}/{len(cells)} | {stat} | {len(cells)-len(vals)}")
    report.append(f"Colon prediction/lung geometry or load unavailable: {overlap_errors} rows (excluded from fraction summaries).")

    report.append("\nSPEARMAN DICE VS VERDICT (yes=0, no=1; cannot tell excluded)")
    report.append("organ | subset | n used | n cannot-tell excluded | rho | bootstrap 95% CI | valid resamples")
    for oi, organ in enumerate(("colon", "stomach")):
        for gi, group in enumerate(("overall", "P", "C")):
            cells = joined[organ] if group == "overall" else [r for r in joined[organ] if r["group"] == group]
            excluded = sum(r["verdict"] == "cannot tell" for r in cells)
            binary = [r for r in cells if r["verdict"] in ("yes", "no") and math.isfinite(r["dice"])]
            x = [r["dice"] for r in binary]
            y = [0 if r["verdict"] == "yes" else 1 for r in binary]
            rho, ci, valid = bootstrap_spearman(x, y, SEED + oi * 10 + gi)
            citxt = "NA" if isinstance(ci, float) and not math.isfinite(ci) else f"[{ci[0]:.4f}, {ci[1]:.4f}]"
            report.append(f"{organ} | {group} | {len(binary)} | {excluded} | {fmt(rho)} | {citxt} | {valid}")
    report.append(f"Cannot-tell rows excluded from binary Spearman within analyzed rows: colon {sum(r['verdict']=='cannot tell' for r in joined['colon'])}; stomach {sum(r['verdict']=='cannot tell' for r in joined['stomach'])}.")
    report.append(f"All 50 review verdicts contain cannot-tell: colon {sum((r.get('colon_ok') or '').strip().lower()=='cannot tell' for r in reviews)}; stomach {sum((r.get('stomach_ok') or '').strip().lower()=='cannot tell' for r in reviews)}. S cases not selected for colon are excluded from colon analysis by the original case-organ sampling design.")

    colon_no = {bid for bid, rv in review_map.items() if (rv.get("colon_ok") or "").strip().lower() == "no"}
    supplement_ids = [r.get("blind_id", "").strip() for r in supplement]
    supp_set = set(supplement_ids)
    dup_supp = len(supplement_ids) - len(supp_set)
    missing = sorted(colon_no - supp_set)
    extra = sorted(supp_set - colon_no)
    report.append("\n12-CASE COLON-NEGATIVE SUPPLEMENT VALIDATION")
    report.append(f"Colon verdict=no: {len(colon_no)}; supplement rows: {len(supplement_ids)}; unique supplement IDs: {len(supp_set)}; duplicate IDs: {dup_supp}.")
    report.append(f"Mismatch count: {len(missing)+len(extra)}.")
    if missing or extra:
        report.append("Mismatched blind IDs (no case-ID mappings): " + ", ".join([f"missing-from-supplement:{x}" for x in missing] + [f"extra-in-supplement:{x}" for x in extra]))
    else:
        report.append("Mismatch list: none; supplement exactly matches the 12 colon=no blind IDs.")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"\nReport saved: {OUT_FILE}")


if __name__ == "__main__":
    main()
