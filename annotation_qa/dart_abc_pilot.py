"""Paired DART-Seg raw-versus-official-component-cleanup pilot (no inference)."""
from __future__ import annotations
import shutil
from pathlib import Path

import nibabel as nib
import numpy as np
import pandas as pd
from scipy import ndimage
from scipy.stats import wilcoxon

ROOT = Path(r"D:\PanTS_data")
OUTPUT = ROOT / "dart_abc"
MODEL_DIR = ROOT / "dart_seg"
PILOT_METRICS = ROOT / "dart_pilot_a" / "pilot_a_metrics.csv"
BLIND_METRICS = ROOT / "dart_blind50_full_raw" / "stomach_colon_metrics.csv"
BLIND_KEY = ROOT / "blind_block1001_2000" / "sample_KEY.csv"
PILOT_PREDS = ROOT / "dart_pilot_a" / "preds"
BLIND_PREDS = ROOT / "dart_blind50_full_raw" / "preds"
BLIND_POST = ROOT / "dart_blind50_full_postprocessed" / "preds"
LABELS = ROOT / "labels"
MIN_VOXELS = 3000
CONNECTIVITY = 3  # 26 connectivity
GRID_ATOL = 1e-4
ORGANS = ("stomach", "colon")


def clean_mask(mask):
    """Official rule: independently retain 26-connected components strictly >3000 voxels."""
    binary = np.asarray(mask) > 0
    structure = ndimage.generate_binary_structure(3, 3)
    labels, n = ndimage.label(binary, structure=structure)
    sizes = np.bincount(labels.ravel())
    keep = np.flatnonzero(sizes > MIN_VOXELS)
    keep = keep[keep != 0]
    cleaned = np.isin(labels, keep).astype(np.uint8)
    return cleaned, int(n), int(len(keep)), int(binary.sum() - cleaned.sum())


def dice_score(pred, ref):
    p, r = np.asarray(pred, bool), np.asarray(ref, bool)
    if p.shape != r.shape:
        raise ValueError("Dice requires matching array shapes")
    npred, nref = int(p.sum()), int(r.sum())
    if npred == 0 and nref == 0:
        return float("nan"), "both_empty"
    if npred == 0:
        return 0.0, "empty_prediction"
    if nref == 0:
        return 0.0, "empty_reference"
    return 2.0 * int(np.count_nonzero(p & r)) / (npred + nref), "ok"


def _surface(mask):
    structure = ndimage.generate_binary_structure(3, 1)
    return mask & ~ndimage.binary_erosion(mask, structure=structure, border_value=0)


def hd95_mm(a, b, spacing):
    """Symmetric max of directed surface 95th percentiles; surfaces cropped to joint bbox + 1 voxel."""
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    if a.shape != b.shape:
        raise ValueError("HD95 requires matching array shapes")
    if not a.any() or not b.any():
        return float("nan")
    union = a | b
    coords = np.where(union)
    slices = tuple(slice(max(0, int(x.min()) - 1), min(a.shape[i], int(x.max()) + 2)) for i, x in enumerate(coords))
    ac, bc = a[slices], b[slices]
    sa, sb = _surface(ac), _surface(bc)
    if not sa.any() or not sb.any():
        return float("nan")
    dist_to_b = ndimage.distance_transform_edt(~sb, sampling=spacing)
    dist_to_a = ndimage.distance_transform_edt(~sa, sampling=spacing)
    directed_ab = float(np.percentile(dist_to_b[sa], 95))
    directed_ba = float(np.percentile(dist_to_a[sb], 95))
    return max(directed_ab, directed_ba)


def grid_equal(path_a, path_b):
    try:
        a, b = nib.load(str(path_a)), nib.load(str(path_b))
        return (a.shape == b.shape and np.allclose(a.affine, b.affine, rtol=0, atol=GRID_ATOL))
    except Exception:
        return False


def load_binary(path):
    img = nib.load(str(path))
    arr = np.asanyarray(img.dataobj)
    if arr.ndim != 3:
        raise ValueError(f"expected 3D volume, got {arr.shape}")
    return img, arr > 0


def manifest():
    pilot = pd.read_csv(PILOT_METRICS, low_memory=False)
    blind = pd.read_csv(BLIND_METRICS, low_memory=False)
    key = pd.read_csv(BLIND_KEY, usecols=["blind_id", "case_id"], low_memory=False)
    if key.blind_id.duplicated().any():
        raise ValueError("blind key has duplicate blind_id")
    blind = blind.merge(key, on="blind_id", how="left", validate="many_to_one")
    if blind.case_id.isna().any():
        raise ValueError("one or more blind metric rows have no case mapping")
    records = []
    for r in pilot.to_dict("records"):
        records.append({"case_id": str(r["case_id"]), "organ": str(r["organ"]), "source": "pilot_a",
                        "prediction_folder": str(r["case_id"]), "existing_metric": r.get("dice"),
                        "existing_metric_status": r.get("error", ""),
                        "reference_voxels": (float(r.get("label_volume_ml", 0) or 0))})
    for r in blind.to_dict("records"):
        records.append({"case_id": str(r["case_id"]), "organ": str(r["organ"]), "source": "blind50",
                        "prediction_folder": str(r["blind_id"]), "existing_metric": r.get("dice"),
                        "existing_metric_status": r.get("metric_status", ""),
                        "reference_voxels": r.get("reference_voxels", np.nan)})
    df = pd.DataFrame(records)
    if df.duplicated(["case_id", "organ"]).any():
        raise ValueError("Pilot and blind metrics contain duplicate case-organ keys")
    return df, pilot, blind


def paths_for(row):
    pred_root = PILOT_PREDS if row.source == "pilot_a" else BLIND_PREDS
    raw = pred_root / row.prediction_folder / f"{row.organ}.nii.gz"
    label = LABELS / row.case_id / "segmentations" / f"{row.organ}.nii.gz"
    post = BLIND_POST / row.prediction_folder / f"{row.organ}.nii.gz" if row.source == "blind50" else None
    return raw, label, post


def audit(man):
    rows = []
    for r in man.itertuples(index=False):
        raw, label, post = paths_for(r)
        raw_ok, label_ok, post_ok = raw.is_file(), label.is_file(), bool(post and post.is_file())
        match = grid_equal(raw, label) if raw_ok and label_ok else False
        post_match = grid_equal(post, raw) if post_ok and raw_ok else False
        empty_ref = bool(pd.notna(r.reference_voxels) and float(r.reference_voxels) == 0)
        usable = raw_ok and label_ok and match
        rows.append({"case_id": r.case_id, "organ": r.organ, "source": r.source,
                     "raw_prediction_path": str(raw) if raw_ok else "",
                     "label_path": str(label) if label_ok else "",
                     "postprocessed_path": str(post) if post_ok else "",
                     "raw_prediction_exists": raw_ok, "label_exists": label_ok,
                     "postprocessed_exists": post_ok, "empty_reference": bool(empty_ref),
                     "raw_label_grid_match": match, "post_raw_grid_match": post_match,
                     "usable_no_resampling": usable,
                     "existing_metric_present": pd.notna(r.existing_metric),
                     "existing_metric_status": str(r.existing_metric_status or "")})
    return pd.DataFrame(rows)


def audit_existing_post(man, inventory):
    checks=[]
    subset=man[man.source.eq("blind50")]
    for r in subset.itertuples(index=False):
        raw, _, post=paths_for(r)
        if not post or not post.is_file():
            checks.append((r.case_id,r.organ,"missing")); continue
        try:
            raw_img, raw_mask=load_binary(raw)
            post_img, post_mask=load_binary(post)
            if raw_img.shape != post_img.shape or not np.allclose(raw_img.affine,post_img.affine,rtol=0,atol=GRID_ATOL):
                checks.append((r.case_id,r.organ,"grid_mismatch"))
            else:
                fresh,_,_,_=clean_mask(raw_mask)
                checks.append((r.case_id,r.organ,"equal" if np.array_equal(fresh,post_mask) else "voxel_mismatch"))
        except Exception as exc:
            checks.append((r.case_id,r.organ,"read_error:"+type(exc).__name__))
    return checks


def component_count(mask):
    if not np.any(mask): return 0
    _, n=ndimage.label(mask,structure=ndimage.generate_binary_structure(3,3))
    return int(n)


def process_pairs(man, inventory, output):
    bykey={(r.case_id,r.organ):r for r in inventory.itertuples(index=False)}
    metric_rows=[]; emptied=[]
    for r in man.itertuples(index=False):
        arow=bykey[(r.case_id,r.organ)]
        base={"case_id":r.case_id,"organ":r.organ,"source":r.source,
              "raw_prediction_path":arow.raw_prediction_path,"label_path":arow.label_path,
              "pair_status":"usable" if arow.usable_no_resampling else "excluded_not_same_grid_or_missing",
              "empty_reference":bool(arow.empty_reference),"A_pred_voxels":np.nan,"B_pred_voxels":np.nan,
              "reference_voxels":np.nan,"spacing_x_mm":np.nan,"spacing_y_mm":np.nan,"spacing_z_mm":np.nan,
              "voxel_volume_ml":np.nan,"A_pred_volume_ml":np.nan,"B_pred_volume_ml":np.nan,"reference_volume_ml":np.nan,
              "A_components_26":np.nan,"B_components_26":np.nan,"components_removed":np.nan,"voxels_removed":np.nan,
              "emptied_by_cleaning":False,"dice_A_vs_C":np.nan,"dice_B_vs_C":np.nan,
              "dice_status_A":"not_computed","dice_status_B":"not_computed",
              "hd95_A_vs_C_mm":np.nan,"hd95_B_vs_C_mm":np.nan,
              "hd95_status_A":"not_computed","hd95_status_B":"not_computed"}
        if not arow.usable_no_resampling:
            metric_rows.append(base); continue
        img,a=load_binary(arow.raw_prediction_path); refimg,c=load_binary(arow.label_path)
        spacing=tuple(float(v) for v in img.header.get_zooms()[:3])
        if a.shape != c.shape: raise AssertionError("grid audit and loaded mask shape disagree")
        b,na,nb,removed=clean_mask(a)
        _,n_after=ndimage.label(b,structure=ndimage.generate_binary_structure(3,3)) if b.any() else (None,0)
        voxel_ml=float(np.prod(spacing)/1000.0)
        da,sa=dice_score(a,c); db,sb=dice_score(b,c)
        ha=hd95_mm(a,c,spacing); hb=hd95_mm(b,c,spacing)
        hsa="ok" if np.isfinite(ha) else "empty_or_invalid_surface"
        hsb="ok" if np.isfinite(hb) else "empty_or_invalid_surface"
        base.update({"spacing_x_mm":spacing[0],"spacing_y_mm":spacing[1],"spacing_z_mm":spacing[2],
                     "voxel_volume_ml":voxel_ml,"A_pred_voxels":int(a.sum()),"B_pred_voxels":int(b.sum()),
                     "reference_voxels":int(c.sum()),"A_pred_volume_ml":int(a.sum())*voxel_ml,
                     "B_pred_volume_ml":int(b.sum())*voxel_ml,"reference_volume_ml":int(c.sum())*voxel_ml,
                     "A_components_26":na,"B_components_26":int(n_after),
                     "components_removed":na-nb,"voxels_removed":removed,"emptied_by_cleaning":bool(a.any() and not b.any()),
                     "dice_A_vs_C":da,"dice_B_vs_C":db,"dice_status_A":sa,"dice_status_B":sb,
                     "hd95_A_vs_C_mm":ha,"hd95_B_vs_C_mm":hb,"hd95_status_A":hsa,"hd95_status_B":hsb})
        if base["emptied_by_cleaning"]: emptied.append((r.case_id,r.organ,int(a.sum())))
        # Save only newly cleaned masks beneath the new output folder.
        dest=output/"postprocessed"/r.case_id/f"{r.organ}.nii.gz"
        dest.parent.mkdir(parents=True,exist_ok=True)
        hdr=img.header.copy(); hdr.set_data_dtype(np.uint8)
        nib.save(nib.Nifti1Image(b,img.affine,hdr),str(dest))
        metric_rows.append(base)
    return pd.DataFrame(metric_rows),emptied


def bootstrap_median_ci(values, seed=42, n_boot=1000):
    x=np.asarray(values,dtype=float); x=x[np.isfinite(x)]
    if not len(x): return (np.nan,np.nan)
    rng=np.random.default_rng(seed)
    samples=rng.choice(x,size=(n_boot,len(x)),replace=True)
    meds=np.median(samples,axis=1)
    return tuple(float(v) for v in np.percentile(meds,[2.5,97.5]))


def paired_summary(metrics):
    usable=metrics[metrics.pair_status.eq("usable")].copy()
    # Paired postprocessing changes; explicitly retain usable Dice pairs and non-empty Hausdorff pairs.
    usable["dDice_B_minus_A"]=usable.dice_B_vs_C-usable.dice_A_vs_C
    usable["dHD95_B_minus_A_mm"]=usable.hd95_B_vs_C_mm-usable.hd95_A_vs_C_mm
    usable["voxel_volume_bin"]=pd.cut(usable.voxel_volume_ml,[-np.inf,0.001,0.003,np.inf],labels=["<0.001 mL","0.001-0.003 mL",">0.003 mL"],right=True,include_lowest=True)
    usable.loc[usable.voxel_volume_ml.lt(0.001),"voxel_volume_bin"]="<0.001 mL"
    lines=["PAIRED DART-Seg POSTPROCESSING PILOT", "B is the official optional cleanup applied to A; C is the existing reference label.",
           "No inference was run. Comparisons use only identical shape and affine grids (atol 1e-4); no resampling.",
           "Dice is agreement with existing labels, not annotation correctness.",
           "HD95 definition: for each direction, compute the 95th percentile of physical nearest-surface distances; report the larger directed percentile. Surface distance uses header voxel spacing and masks cropped to the joint foreground bounding box plus one voxel.",
           "Change classification is B minus A: Dice improved if >0.001, worsened if <-0.001, unchanged if |change|<0.001. HD95 improved if change<-1 mm, worsened if >1 mm, unchanged if |change|<1 mm.",
           f"Usable pair rows: {len(usable)}; non-usable rows retained in CSV: {len(metrics)-len(usable)}.",
           "Voxel-volume bins use actual image-header spacing: <0.001 mL; 0.001-0.003 mL (including 0.003); >0.003 mL."]
    for organ in ORGANS:
        g=usable[usable.organ.eq(organ)]
        lines.append(f"\nORGAN: {organ}; usable={len(g)}")
        for metric, col, tol, direction in (("Dice","dDice_B_minus_A",0.001,"higher"),("HD95 mm","dHD95_B_minus_A_mm",1.0,"lower")):
            x=g[col].dropna().to_numpy(float)
            if metric=="Dice":
                imp=int((x>tol).sum()); wors=int((x< -tol).sum()); same=int((np.abs(x)<tol).sum())
            else:
                imp=int((x< -tol).sum()); wors=int((x>tol).sum()); same=int((np.abs(x)<tol).sum())
            med=float(np.median(x)) if len(x) else np.nan
            ci=bootstrap_median_ci(x,seed=42+(0 if organ=="colon" else 100)+(0 if metric=="Dice" else 1))
            try:
                p=float(wilcoxon(x,zero_method="pratt",alternative="two-sided").pvalue) if len(x) else np.nan
            except ValueError: p=1.0 if len(x) else np.nan
            lines.append(f"{metric}: n={len(x)}, improved={imp}, unchanged={same}, worsened={wors}, median B-A={med:.6g}, bootstrap 95% CI=[{ci[0]:.6g},{ci[1]:.6g}], Wilcoxon two-sided p={p:.6g}")
        lines.append("By voxel-volume bin (same comparison; counts/median delta):")
        for b in ("<0.001 mL","0.001-0.003 mL",">0.003 mL"):
            q=g[g.voxel_volume_bin.astype(str).eq(b)]
            dd=q.dDice_B_minus_A.dropna(); dh=q.dHD95_B_minus_A_mm.dropna()
            lines.append(f"  {b}: n={len(q)}, Dice median delta={dd.median() if len(dd) else np.nan:.6g} (n={len(dd)}), HD95 median delta={dh.median() if len(dh) else np.nan:.6g} mm (n={len(dh)})")
    lines.append("\nB emptied predictions:")
    empty=metrics[metrics.emptied_by_cleaning.eq(True)]
    lines.extend(f"  {r.case_id},{r.organ}: raw voxels={int(r.A_pred_voxels)}" for r in empty.itertuples(index=False))
    if empty.empty: lines.append("  none")
    lines.append("\nRows with empty reference/prediction and their Dice statuses are explicit in the case CSV. HD95 is left blank whenever either mask is empty.")
    return "\n".join(lines)


def run():
    if OUTPUT.exists(): raise FileExistsError(f"Refusing to overwrite existing output directory: {OUTPUT}")
    for p in (MODEL_DIR/"README.md",MODEL_DIR/"dart_seg.py",PILOT_METRICS,BLIND_METRICS,BLIND_KEY):
        if not p.is_file(): raise FileNotFoundError(p)
    # Save the exact official cleanup text in the audit report before any comparisons.
    readme=(MODEL_DIR/"README.md").read_text(encoding="utf-8",errors="replace")
    dartcode=(MODEL_DIR/"dart_seg.py").read_text(encoding="utf-8",errors="replace")
    man,pilot,blind=manifest()
    OUTPUT.mkdir(parents=True)
    inventory=audit(man)
    inventory.to_csv(OUTPUT/"dart_abc_pair_inventory.csv",index=False)
    existing_b=audit_existing_post(man,inventory)
    metrics,emptied=process_pairs(man,inventory,OUTPUT)
    metrics.to_csv(OUTPUT/"dart_abc_case_metrics.csv",index=False)
    summary=paired_summary(metrics)
    post_counts=pd.Series([x[2] for x in existing_b]).value_counts().to_dict()
    audit_lines=["SOURCE AND POSTPROCESSING AUDIT",f"README: {MODEL_DIR/'README.md'}",f"Implementation: {MODEL_DIR/'dart_seg.py'}",
                 "Official rule: ndimage.generate_binary_structure(3,3) = 26-connectivity; MIN_VOXELS=3000; retain components with size strictly greater than 3000, so 3000 and fewer are removed. The official snippet loops over every saved .nii.gz file, so cleanup is per prompt/organ prediction file, independently. It reads that prediction's own array grid and saves the same affine; no resampling is performed.",
                 f"Source metrics: Pilot A {len(pilot)} rows/{pilot.case_id.nunique()} cases; blind stomach/colon {len(blind)} rows/{blind.case_id.nunique()} mapped cases; union {man.case_id.nunique()} cases, {len(man)} unique case-organ rows.",
                 f"Availability: usable raw+label same-grid pairs={int(inventory.usable_no_resampling.sum())}; missing predictions={int((~inventory.raw_prediction_exists).sum())}; missing labels={int((~inventory.label_exists).sum())}; empty references={int(inventory.empty_reference.sum())}; raw-label grid mismatches={int((inventory.raw_prediction_exists & inventory.label_exists & ~inventory.raw_label_grid_match).sum())}; postprocessed blind files={int(inventory.postprocessed_exists.sum())}.",
                 f"Existing blind-50 B equality check (recomputed official cleanup vs existing file): {post_counts}.",
                 "\nEXACT README TEXT\n"+readme,"\nEXACT dart_seg.py TEXT\n"+dartcode,"\n"+summary]
    report="\n\n".join(audit_lines)+"\n"
    (OUTPUT/"dart_abc_report.txt").write_text(report,encoding="utf-8")
    print(f"Case-organ rows={len(man)}; distinct cases={man.case_id.nunique()}; usable={int(inventory.usable_no_resampling.sum())}; missing predictions={int((~inventory.raw_prediction_exists).sum())}; missing labels={int((~inventory.label_exists).sum())}; empty refs={int(inventory.empty_reference.sum())}; grid mismatches={int((inventory.raw_prediction_exists & inventory.label_exists & ~inventory.raw_label_grid_match).sum())}")
    print("Existing blind B checks:",post_counts)
    print(summary)
    print("Metrics:",OUTPUT/"dart_abc_case_metrics.csv")
    print("Report:",OUTPUT/"dart_abc_report.txt")

if __name__ == "__main__": run()
