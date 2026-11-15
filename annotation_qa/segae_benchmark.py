from __future__ import annotations

import argparse
import csv
import math
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import nibabel as nib
import numpy as np
import torch
from scipy import ndimage
from sklearn.metrics import roc_auc_score

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from config import LABEL_IDS
from io_utils import load_nifti
from segae_wrapper import ORGAN_IDS, SegAEWrapper, _crop_pair, sample_mask_slices
from synthetic_benchmark import CORRUPTIONS, _rng_seed, _stable_seed, apply_corruption

DATA_ROOT = Path(r"D:\PanTS_data")
BLIND_ROOT = DATA_ROOT / "blind_block1001_2000"
OUT_DEFAULT = DATA_ROOT / "segae_benchmark" / "scores.csv"
REPORT_NAME = "segae_benchmark_report.txt"
EXTRA_CORRUPTIONS = (
    "dilate_1mm", "dilate_2mm", "dilate_3mm", "dilate_10mm",
    "erode_1mm", "mirror_left_right", "wrong_organ_liver_as_stomach",
    "wrong_organ_stomach_as_colon",
)
ALL_CORRUPTIONS = tuple(CORRUPTIONS) + EXTRA_CORRUPTIONS


def corruptions_for_organ(organ):
    wrong = "wrong_organ_liver_as_stomach" if organ == "stomach" else "wrong_organ_stomach_as_colon"
    return tuple(name for name in ALL_CORRUPTIONS if not name.startswith("wrong_organ_")) + (wrong,)


FIELDS = [
    "case_id", "organ", "source", "review_verdict", "variant", "applied",
    "skip_reason", "score", "clean_score", "score_drop", "seconds_per_mask",
    "peak_gpu_memory_mb",
]


def normalize_case_id(value):
    value = str(value).strip()
    if value.startswith("PanTS_"):
        return value
    if value.isdigit():
        return f"PanTS_{int(value):08d}"
    raise ValueError(f"invalid case id: {value!r}")


def parse_cases(value):
    if not value:
        return None
    selected = set()
    for item in value.split(","):
        item = item.strip()
        if "-" in item:
            lo, hi = item.split("-", 1)
            selected.update(normalize_case_id(str(n)) for n in range(int(lo), int(hi) + 1))
        elif item:
            selected.add(normalize_case_id(item))
    return selected


def build_manifest(data_root=DATA_ROOT):
    """Return local CT cases from DART pilot plus keyed blind CTs; never reads group data."""
    manifest = {}
    pilot_dirs = data_root / "dart_pilot_a" / "preds"
    pilot_names = sorted(p.name for p in pilot_dirs.iterdir() if p.is_dir()) if pilot_dirs.exists() else []
    review_root = data_root / "ct_review"
    pilot_found = 0
    for case_id in pilot_names:
        number = str(int(case_id.split("_")[-1]))
        candidates = (
            review_root / "shortlist_38" / case_id / "ct.nii.gz",
            review_root / number / "ct.nii.gz",
            review_root / case_id / "ct.nii.gz",
        )
        ct = next((p for p in candidates if p.is_file()), None)
        if ct is not None:
            manifest[case_id] = {"ct_path": ct, "source": "dart_pilot", "blind_id": ""}
            pilot_found += 1

    key_path = BLIND_ROOT / "sample_KEY.csv"
    blind_root = BLIND_ROOT / "ct"
    blind_found = 0
    if key_path.is_file():
        with key_path.open("r", encoding="utf-8-sig") as stream:
            header = stream.readline().rstrip("\r\n").split(",")
            if header[:2] != ["blind_id", "case_id"]:
                raise ValueError("sample_KEY.csv must begin with blind_id,case_id columns")
            for line in stream:
                fields = line.rstrip("\r\n").split(",", 1)
                if len(fields) < 2:
                    continue
                blind_id = fields[0].strip()
                raw_case_id = fields[1].partition(",")[0].strip()
                if not blind_id or not raw_case_id:
                    continue
                case_id = normalize_case_id(raw_case_id)
                ct = blind_root / f"{blind_id}.nii.gz"
                if not ct.is_file():
                    continue
                if case_id not in manifest:
                    manifest[case_id] = {"ct_path": ct, "source": "blind", "blind_id": blind_id}
                else:
                    manifest[case_id]["blind_id"] = blind_id
                    manifest[case_id]["source"] = "dart_pilot+blind"
                blind_found += 1
    print(f"Local CT manifest: DART-pilot={pilot_found}; blind-mapped={blind_found}; unique cases={len(manifest)}")
    return manifest


def read_technical_errors(path):
    result = {}
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"case_id", "organ", "technical_error"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"scored file missing columns: {sorted(required - set(reader.fieldnames or []))}")
        for row in reader:
            error = row["technical_error"].strip()
            result[(row["case_id"].strip(), row["organ"].strip())] = "" if error.lower() in {"", "nan", "none"} else error
    return result


def read_verdicts(data_root=DATA_ROOT):
    """Read only blind IDs, case IDs, and stomach/colon verdict cells; no group fields."""
    key_path = BLIND_ROOT / "sample_KEY.csv"
    review_path = BLIND_ROOT / "sample_blind.csv"
    case_to_blind = {}
    if key_path.is_file():
        with key_path.open("r", encoding="utf-8-sig") as stream:
            header = stream.readline().rstrip("\r\n").split(",")
            if header[:2] != ["blind_id", "case_id"]:
                raise ValueError("sample_KEY.csv must begin with blind_id,case_id columns")
            for line in stream:
                fields = line.rstrip("\r\n").split(",", 1)
                if len(fields) >= 2 and fields[0].strip():
                    raw_case_id = fields[1].partition(",")[0].strip()
                    if raw_case_id:
                        case_to_blind[normalize_case_id(raw_case_id)] = fields[0].strip()
    by_blind = {}
    if review_path.is_file():
        with review_path.open("r", encoding="cp1252", newline="") as stream:
            reader = csv.reader(stream)
            header = next(reader, [])
            indexes = {name: header.index(name) for name in ("blind_id", "stomach_ok", "colon_ok") if name in header}
            if len(indexes) != 3:
                raise ValueError("sample_blind.csv needs blind_id, stomach_ok, colon_ok")
            for row in reader:
                if len(row) <= max(indexes.values()):
                    continue
                bid = row[indexes["blind_id"]].strip()
                by_blind[bid] = {
                    "stomach": _normalize_verdict(row[indexes["stomach_ok"]]),
                    "colon": _normalize_verdict(row[indexes["colon_ok"]]),
                }
    return {case: by_blind.get(bid, {}) for case, bid in case_to_blind.items()}


def _normalize_verdict(value):
    text = (value or "").strip().lower()
    return text if text in {"yes", "no", "cannot tell"} else ""


def _affine(path):
    return np.asarray(nib.as_closest_canonical(nib.load(str(path))).affine, dtype=np.float64)


def load_case_arrays(case_id, organ, entry):
    case_dir = DATA_ROOT / "labels" / case_id
    ct, spacing, error = load_nifti(entry["ct_path"])
    if error:
        raise ValueError(f"CT unreadable: {error}")
    combined_path = case_dir / "combined_labels.nii.gz"
    combined, combined_spacing, error = load_nifti(combined_path)
    if error:
        raise ValueError(f"combined label unreadable: {error}")
    mask_path = case_dir / "segmentations" / f"{organ}.nii.gz"
    mask, mask_spacing, error = load_nifti(mask_path)
    if error:
        raise ValueError(f"{organ} mask unreadable: {error}")
    ref_aff = _affine(entry["ct_path"])
    for name, path, array, sp in (("combined", combined_path, combined, combined_spacing),
                                  (organ, mask_path, mask, mask_spacing)):
        if array.shape != ct.shape or not np.allclose(_affine(path), ref_aff, rtol=0, atol=1e-4):
            raise ValueError(f"geometry mismatch between CT and {name}")
        if not np.allclose(sp, spacing, rtol=0, atol=1e-4):
            raise ValueError(f"spacing mismatch between CT and {name}")
    companion = "stomach" if organ == "colon" else None
    companion_mask = None
    if companion:
        p = case_dir / "segmentations" / "stomach.nii.gz"
        companion_mask, sp, error = load_nifti(p)
        if error:
            raise ValueError(f"stomach mask unreadable for wrong-organ variant: {error}")
        if companion_mask.shape != ct.shape or not np.allclose(_affine(p), ref_aff, rtol=0, atol=1e-4):
            raise ValueError("geometry mismatch for stomach mask")
    return ct, combined, mask.astype(bool), companion_mask.astype(bool) if companion_mask is not None else None, spacing


def _custom_corruption(mask, corruption, spacing, combined, companion, case_id, organ, seed):
    if corruption in CORRUPTIONS:
        rng = np.random.default_rng(_rng_seed(case_id, organ, corruption, seed))
        return apply_corruption(mask, corruption, spacing, combined, rng)
    if corruption.startswith("dilate_"):
        radius = float(corruption.split("_")[1].removesuffix("mm"))
        return ndimage.distance_transform_edt(~mask, sampling=spacing) <= radius
    if corruption.startswith("erode_"):
        radius = float(corruption.split("_")[1].removesuffix("mm"))
        return ndimage.distance_transform_edt(mask, sampling=spacing) > radius
    if corruption == "mirror_left_right":
        return np.flip(mask, axis=0).copy()  # canonical RAS X axis
    if corruption == "wrong_organ_liver_as_stomach":
        if organ != "stomach":
            raise ValueError("liver replacement is defined only for stomach")
        return np.asarray(combined == int(LABEL_IDS["liver"]), dtype=bool)
    if corruption == "wrong_organ_stomach_as_colon":
        if organ != "colon" or companion is None:
            raise ValueError("stomach replacement is defined only for colon")
        return companion.copy()
    raise ValueError(f"unknown corruption {corruption}")


def score_corruption_pair(clean_mask, corrupt_mask, score_fn, clean_score=None):
    """Shared clean/corrupt scoring path used by the benchmark and synthetic test."""
    if clean_score is None:
        clean_score = score_fn(clean_mask)
    corrupt_score = score_fn(corrupt_mask)
    return float(clean_score), float(corrupt_score), float(clean_score - corrupt_score)


def score_mask_batched(wrapper, ct_zyx, mask_zyx, organ, lock, batch_size=10):
    """Run all sampled slices for one mask as a tensor batch through one loaded model."""
    if not np.any(mask_zyx):
        return float("nan"), 0.0, float("nan")
    start = time.perf_counter()
    indices = sample_mask_slices(mask_zyx)
    image_tensors = []
    for z in indices:
        ct_crop, mask_crop = _crop_pair(ct_zyx[z], mask_zyx[z] > 0)
        ct_window = (np.clip(ct_crop.astype(np.float32), -200.0, 200.0) + 200.0) / 400.0
        ct_tensor = wrapper.ct_transform(ct_window.astype(np.float32))
        mask_tensor = wrapper.mask_transform(mask_crop.astype(np.float32))
        image_tensors.append(torch.cat((ct_tensor, mask_tensor), dim=0))
    class_id = ORGAN_IDS[organ]
    embedding = wrapper.embeddings[class_id].reshape(1, 512).to(wrapper.device)
    predictions = []
    with lock:
        if wrapper.device.type == "cuda":
            torch.cuda.reset_peak_memory_stats(wrapper.device)
        with torch.inference_mode():
            for start_ix in range(0, len(image_tensors), batch_size):
                batch = torch.stack(image_tensors[start_ix:start_ix + batch_size]).to(wrapper.device)
                emb = embedding.expand(batch.shape[0], -1)
                predictions.extend(wrapper.model(batch, emb).reshape(-1).detach().cpu().tolist())
        if wrapper.device.type == "cuda":
            torch.cuda.synchronize(wrapper.device)
        peak = torch.cuda.max_memory_allocated(wrapper.device) / (1024 ** 2) if wrapper.device.type == "cuda" else float("nan")
    elapsed = time.perf_counter() - start
    return float(np.clip(np.mean(predictions), 0.0, 1.0)), elapsed, peak


def _score_row(case_id, organ, source, verdict, variant, applied, reason, score, clean_score, seconds, peak):
    return {
        "case_id": case_id, "organ": organ, "source": source, "review_verdict": verdict,
        "variant": variant, "applied": str(bool(applied)).lower(), "skip_reason": reason,
        "score": "" if score is None or not np.isfinite(score) else f"{float(score):.9g}",
        "clean_score": "" if clean_score is None or not np.isfinite(clean_score) else f"{float(clean_score):.9g}",
        "score_drop": "" if score is None or clean_score is None or not np.isfinite(score) or not np.isfinite(clean_score) else f"{float(clean_score-score):.9g}",
        "seconds_per_mask": f"{seconds:.6f}",
        "peak_gpu_memory_mb": "" if not np.isfinite(peak) else f"{peak:.3f}",
    }


def run_case_organ(case_id, organ, entry, verdicts, wrapper, lock, seed, prior_keys, prior_clean):
    verdict = verdicts.get(case_id, {}).get(organ, "")
    source = entry["source"]
    try:
        ct_xyz, combined, clean_xyz, companion_xyz, spacing = load_case_arrays(case_id, organ, entry)
        if not clean_xyz.any():
            raise ValueError("empty separate-organ mask")
        ct = np.transpose(ct_xyz, (2, 1, 0))
        clean = np.transpose(clean_xyz, (2, 1, 0)).astype(bool)
        # Synthetic corruption helpers operate in canonical RAS array order X,Y,Z.
        companion = companion_xyz
        clean_key = (case_id, organ, "clean")
        clean_score = prior_clean.get((case_id, organ))
        rows = []
        if clean_score is None:
            score, seconds, peak = score_mask_batched(wrapper, ct, clean, organ, lock)
            clean_score = score
            if clean_key not in prior_keys:
                rows.append(_score_row(case_id, organ, source, verdict, "clean", True, "", score, score, seconds, peak))
        for corruption in corruptions_for_organ(organ):
            key = (case_id, organ, corruption)
            if key in prior_keys:
                continue
            try:
                corrupt_xyz = _custom_corruption(clean_xyz.astype(bool), corruption, spacing, combined, companion, case_id, organ, seed)
                if corrupt_xyz.shape != clean_xyz.shape:
                    raise ValueError("corruption changed array shape")
                applied = not np.array_equal(corrupt_xyz, clean_xyz)
                if not applied:
                    rows.append(_score_row(case_id, organ, source, verdict, corruption, False, "no_voxel_change", None, clean_score, 0.0, float("nan")))
                    continue
                corrupt_zyx = np.transpose(corrupt_xyz, (2, 1, 0)).astype(bool)
                timing = {}
                def score_fn(mask_to_score):
                    value, elapsed, peak_memory = score_mask_batched(wrapper, ct, mask_to_score, organ, lock)
                    timing["seconds"] = elapsed
                    timing["peak"] = peak_memory
                    return value
                _, corrupt_score, _ = score_corruption_pair(clean, corrupt_zyx, score_fn, clean_score=clean_score)
                rows.append(_score_row(case_id, organ, source, verdict, corruption, True, "", corrupt_score, clean_score, timing.get("seconds", 0.0), timing.get("peak", float("nan"))))
            except Exception as exc:
                rows.append(_score_row(case_id, organ, source, verdict, corruption, False, f"{type(exc).__name__}: {exc}", None, clean_score, 0.0, float("nan")))
        return rows
    except Exception as exc:
        return [_score_row(case_id, organ, source, verdict, variant, False, f"case_skipped: {type(exc).__name__}: {exc}", None, None, 0.0, float("nan")) for variant in ("clean",) + corruptions_for_organ(organ) if (case_id, organ, variant) not in prior_keys]


def _existing_state(path):
    keys, clean = set(), {}
    if not path.exists():
        return keys, clean
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        for row in reader:
            key = (row.get("case_id", ""), row.get("organ", ""), row.get("variant", ""))
            keys.add(key)
            if key[2] == "clean" and row.get("score"):
                try: clean[key[:2]] = float(row["score"])
                except ValueError: pass
    return keys, clean


def _append_rows(path, rows):
    if not rows:
        return
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        if new: writer.writeheader()
        for row in rows:
            writer.writerow(row)
            stream.flush()


def _read_score_rows(path):
    if not path.exists(): return []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _bootstrap_auc(clean, corrupt, rng, n_resamples=1000):
    clean, corrupt = np.asarray(clean, dtype=float), np.asarray(corrupt, dtype=float)
    if not len(clean): return float("nan"), float("nan"), float("nan")
    auc = float(roc_auc_score(np.r_[np.ones(len(clean)), np.zeros(len(corrupt))], np.r_[clean, corrupt]))
    values = np.empty(n_resamples, dtype=float)
    n = len(clean)
    for i in range(n_resamples):
        ix = rng.integers(0, n, size=n)
        values[i] = roc_auc_score(np.r_[np.ones(n), np.zeros(n)], np.r_[clean[ix], corrupt[ix]])
    lo, hi = np.percentile(values, [2.5, 97.5])
    return auc, float(lo), float(hi)


def write_report(path, manifest_count, pilot_count, blind_count, rows):
    lines = [
        "SegAE mask-corruption benchmark",
        "All values are SegAE predicted Dice scores, not ground truth.",
        f"Local CT manifest cases: {manifest_count} (DART-pilot={pilot_count}; blind-mapped={blind_count}).",
        "The clean set includes non-empty separate-organ masks without a technical_error in scored_all.csv; no visual-normality filter was applied.",
        "Corruption results are paired by case. AUROC CI uses 1,000 case-paired bootstrap resamples with fixed seed 42.",
        "Chance-level is marked when the AUROC 95% CI includes 0.5.",
        "",
    ]
    valid = [r for r in rows if r.get("variant") == "clean" and r.get("score")]
    for organ in ORGAN_IDS:
        clean_rows = [r for r in valid if r["organ"] == organ]
        clean_vals = np.array([float(r["score"]) for r in clean_rows], dtype=float)
        if clean_vals.size:
            q05, q50, q95 = np.percentile(clean_vals, [5, 50, 95])
            lines.append(f"{organ} clean scores: n={len(clean_vals)}; P05={q05:.4f}; median={q50:.4f}; P95={q95:.4f}.")
        else:
            lines.append(f"{organ} clean scores: n=0.")
        lines.append(f"{organ} by corruption: n | median(clean-corrupt) | share(clean>corrupt) | AUROC [95% CI] | chance-level")
        clean_map = {(r["case_id"],r["organ"]):float(r["score"]) for r in clean_rows}
        for corruption in corruptions_for_organ(organ):
            pairs=[]
            for row in rows:
                if row.get("organ") != organ or row.get("variant") != corruption or row.get("applied") != "true" or not row.get("score"): continue
                key=(row["case_id"],organ)
                if key in clean_map: pairs.append((key[0],clean_map[key],float(row["score"])))
            if not pairs:
                lines.append(f"  {corruption}: n=0 | NA | NA | NA | NA")
                continue
            clean_pair=np.array([x[1] for x in pairs]); corrupt_pair=np.array([x[2] for x in pairs])
            drops=clean_pair-corrupt_pair
            rng=np.random.default_rng(42+_stable_seed(organ,corruption))
            auc,lo,hi=_bootstrap_auc(clean_pair,corrupt_pair,rng)
            chance="yes" if lo <= 0.5 <= hi else "no"
            lines.append(f"  {corruption}: n={len(pairs)} | {np.median(drops):.4f} | {np.mean(clean_pair>corrupt_pair):.4f} | {auc:.4f} [{lo:.4f},{hi:.4f}] | {chance}")
    lines.extend(["", "Blind review verdicts (clean masks only; no group fields read or reported):"])
    for organ in ORGAN_IDS:
        lines.append(f"{organ}:")
        for verdict in ("yes", "no", "cannot tell"):
            scores=[float(r["score"]) for r in valid if r["organ"]==organ and r.get("review_verdict")==verdict]
            if scores:
                lines.append(f"  {verdict}: n={len(scores)}; mean={np.mean(scores):.4f}; median={np.median(scores):.4f}")
            else:
                lines.append(f"  {verdict}: n=0; mean=NA; median=NA")
    Path(path).write_text("\n".join(lines)+"\n",encoding="utf-8")


def run(args):
    out=Path(args.out).resolve()
    report=out.parent/REPORT_NAME
    if out.exists() and not args.resume:
        raise FileExistsError(f"output exists; pass --resume or choose a new --out: {out}")
    if report.exists() and not args.resume:
        raise FileExistsError(f"report exists; pass --resume or choose a new output directory: {report}")
    out.parent.mkdir(parents=True,exist_ok=True)
    manifest=build_manifest()
    pilot_count=sum(v["source"].startswith("dart_pilot") for v in manifest.values())
    blind_count=sum(bool(v["blind_id"]) for v in manifest.values())
    case_filter=parse_cases(args.cases)
    if case_filter is not None:
        manifest={k:v for k,v in manifest.items() if k in case_filter}
    technical=read_technical_errors(DATA_ROOT/"scored_all.csv")
    verdicts=read_verdicts()
    tasks=[]
    for case_id,entry in sorted(manifest.items()):
        for organ in ORGAN_IDS:
            # Rows absent from scored_all are not confirmed eligible; non-empty is checked from the real mask.
            if (case_id,organ) not in technical or technical[(case_id,organ)]:
                continue
            tasks.append((case_id,organ,entry))
    print(f"Candidate case-organ pairs after technical-error filtering: {len(tasks)}; no normality filters applied.")
    wrapper=SegAEWrapper()
    lock=threading.Lock()
    prior_keys,prior_clean=_existing_state(out) if args.resume else (set(),{})
    pending=[]
    for case_id,organ,entry in tasks:
        expected={"clean",*corruptions_for_organ(organ)}
        if args.resume and all((case_id,organ,v) in prior_keys for v in expected):
            continue
        pending.append((case_id,organ,entry))
    print(f"Tasks to process: {len(pending)}; workers={args.workers}; one model instance loaded; slice batching enabled.")
    started=time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(run_case_organ,c,o,e,verdicts,wrapper,lock,args.seed,prior_keys,prior_clean) for c,o,e in pending]
        for future in as_completed(futures):
            rows=future.result()
            _append_rows(out,rows)
            for row in rows:
                prior_keys.add((row["case_id"],row["organ"],row["variant"]))
                if row["variant"]=="clean" and row["score"]:
                    prior_clean[(row["case_id"],row["organ"])]=float(row["score"])
            print(f"completed task rows={len(rows)}; output={out}")
    elapsed=time.perf_counter()-started
    all_rows=_read_score_rows(out)
    write_report(report,len(build_manifest()),pilot_count,blind_count,all_rows)
    print(f"Processed {len(pending)} case-organ tasks in {elapsed:.1f}s")
    print(f"Scores CSV: {out}")
    print(f"Report: {report}")


def main(argv=None):
    parser=argparse.ArgumentParser(description="Paired SegAE mask-corruption benchmark on local CT cases")
    parser.add_argument("--out",default=str(OUT_DEFAULT),help="scores CSV; default D:/PanTS_data/segae_benchmark/scores.csv")
    parser.add_argument("--resume",action="store_true",help="skip case-organ variants already present in the output CSV")
    parser.add_argument("--workers",type=int,default=1,help="parallel case-organ preparation tasks; one shared model is used")
    parser.add_argument("--cases",default=None,help="optional comma-separated case numbers/IDs or numeric range, e.g. 1,40,170")
    parser.add_argument("--seed",type=int,default=42)
    args=parser.parse_args(argv)
    if args.workers<1: parser.error("--workers must be at least 1")
    run(args)


if __name__ == "__main__":
    main()
