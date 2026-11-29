"""Complete the 94-case DART-Seg A/B/C pilot using RAS reorientation only."""
from __future__ import annotations
import json
from pathlib import Path

import nibabel as nib
import numpy as np
import pandas as pd
from scipy import ndimage
from scipy.stats import wilcoxon

ROOT=Path(r"D:\PanTS_data")
OUTPUT=ROOT/"dart_abc_ras"
PILOT_METRICS=ROOT/"dart_pilot_a"/"pilot_a_metrics.csv"
BLIND_METRICS=ROOT/"dart_blind50_full_raw"/"stomach_colon_metrics.csv"
BLIND_KEY=ROOT/"blind_block1001_2000"/"sample_KEY.csv"
PILOT_PREDS=ROOT/"dart_pilot_a"/"preds"
BLIND_PREDS=ROOT/"dart_blind50_full_raw"/"preds"
BLIND_POST=ROOT/"dart_blind50_full_postprocessed"/"preds"
OLD_PILOT_B=ROOT/"dart_abc"/"postprocessed"
LABELS=ROOT/"labels"
CT_REVIEW=ROOT/"ct_review"
BLIND_CT=ROOT/"blind_block1001_2000"/"ct"
SHORTLIST=ROOT/"visual_validation_shortlist.csv"
MIN_VOXELS=3000
GRID_ATOL=1e-4
BOOTSTRAPS=1000
SEED=42
ORGANS=("stomach","colon")


def canonical_array_and_affine(img):
    """RAS axis permutation/flip via nibabel orientation transforms; never interpolates."""
    ras=nib.as_closest_canonical(img)
    return ras,np.asanyarray(ras.dataobj),np.asarray(ras.affine)


def grids_match(a,b,atol=GRID_ATOL):
    return tuple(a.shape[:3])==tuple(b.shape[:3]) and np.allclose(a.affine,b.affine,rtol=0,atol=atol)


def dice(pred,ref):
    p=np.asarray(pred,bool); r=np.asarray(ref,bool)
    if p.shape!=r.shape: raise ValueError(f"Dice shape mismatch {p.shape} vs {r.shape}")
    npred,nref=int(p.sum()),int(r.sum())
    if npred+nref==0: return 1.0,"both_empty"
    if npred==0: return 0.0,"empty_prediction"
    if nref==0: return 0.0,"empty_reference"
    return 2.0*int(np.count_nonzero(p&r))/(npred+nref),"ok"


def legacy_dice_for_source(pred,ref,source):
    """Match the saved source metric convention for the Phase 1 reproducibility gate."""
    p=np.asarray(pred,bool); r=np.asarray(ref,bool)
    if source=="blind50" and not r.any(): return float("nan")
    return dice(p,r)[0]


def clean_mask(mask):
    """Official DART cleanup: 26-connectivity; keep only components >3000 voxels."""
    binary=np.asarray(mask)>0
    labels,n=ndimage.label(binary,structure=ndimage.generate_binary_structure(3,3))
    sizes=np.bincount(labels.ravel())
    keep=np.flatnonzero(sizes>MIN_VOXELS); keep=keep[keep!=0]
    cleaned=np.isin(labels,keep).astype(np.uint8)
    return cleaned,int(n),int(len(keep)),int(binary.sum()-cleaned.sum())


def component_count(mask):
    if not np.any(mask): return 0
    return int(ndimage.label(mask,structure=ndimage.generate_binary_structure(3,3))[1])


def _surface(mask):
    return mask & ~ndimage.binary_erosion(mask,structure=ndimage.generate_binary_structure(3,1),border_value=0)


def hd95_mm(a,b,spacing):
    """Max of directed surface 95th percentiles, cropped to joint bbox + 1 voxel margin."""
    a=np.asarray(a,bool); b=np.asarray(b,bool)
    if a.shape!=b.shape: raise ValueError("HD95 requires matching grids")
    if not a.any() or not b.any(): return float("nan")
    coords=np.where(a|b)
    crop=tuple(slice(max(0,int(c.min())-1),min(a.shape[i],int(c.max())+2)) for i,c in enumerate(coords))
    sa=_surface(a[crop]); sb=_surface(b[crop])
    if not sa.any() or not sb.any(): return float("nan")
    d_to_b=ndimage.distance_transform_edt(~sb,sampling=spacing)
    d_to_a=ndimage.distance_transform_edt(~sa,sampling=spacing)
    return max(float(np.percentile(d_to_b[sa],95)),float(np.percentile(d_to_a[sb],95)))


def classify_dice_change(delta):
    if delta>=0.001: return "improved"
    if delta<=-0.001: return "worsened"
    return "unchanged"


def classify_hd95_change(delta_b_minus_a):
    if delta_b_minus_a<=-1.0: return "improved"
    if delta_b_minus_a>=1.0: return "worsened"
    return "unchanged"


def holm_adjust(p_values):
    """Holm-Bonferroni adjusted p-values, preserving input positions; NaNs stay NaN."""
    p=np.asarray(p_values,dtype=float); out=np.full(p.shape,np.nan)
    valid=np.flatnonzero(np.isfinite(p))
    if not len(valid): return out
    order=valid[np.argsort(p[valid])]; m=len(order); running=0.0
    for rank,idx in enumerate(order):
        running=max(running,(m-rank)*p[idx]); out[idx]=min(1.0,running)
    return out


def metric_manifest():
    pilot=pd.read_csv(PILOT_METRICS,low_memory=False)
    blind=pd.read_csv(BLIND_METRICS,low_memory=False)
    key=pd.read_csv(BLIND_KEY,usecols=["blind_id","case_id"],low_memory=False)
    if key.blind_id.duplicated().any(): raise ValueError("duplicate blind_id in sample key")
    mapping=dict(zip(key.blind_id.astype(str),key.case_id.astype(str)))
    rows=[]
    for x in pilot.to_dict("records"):
        rows.append({"case_id":str(x["case_id"]),"organ":str(x["organ"]),"source":"pilot_a",
                     "prediction_folder":str(x["case_id"]),"blind_id":"","old_dice":x.get("dice"),
                     "old_status":x.get("error","")})
    for x in blind.to_dict("records"):
        blind_id=str(x["blind_id"])
        if blind_id not in mapping: raise ValueError(f"missing verified blind mapping for {blind_id}")
        rows.append({"case_id":mapping[blind_id],"organ":str(x["organ"]),"source":"blind50",
                     "prediction_folder":blind_id,"blind_id":blind_id,"old_dice":x.get("dice"),
                     "old_status":x.get("metric_status","")})
    manifest=pd.DataFrame(rows)
    if len(manifest)!=188 or manifest.case_id.nunique()!=94: raise ValueError("expected 188 pairs across 94 distinct cases")
    if manifest.duplicated(["case_id","organ"]).any(): raise ValueError("duplicate case-organ pair in metric sources")
    if set(manifest.organ)-set(ORGANS): raise ValueError("unexpected organ in metric sources")
    return manifest,pilot,blind,mapping


def paths(row):
    predroot=PILOT_PREDS if row.source=="pilot_a" else BLIND_PREDS
    raw=predroot/row.prediction_folder/f"{row.organ}.nii.gz"
    label=LABELS/row.case_id/"segmentations"/f"{row.organ}.nii.gz"
    if row.source=="pilot_a":
        n=int(row.case_id.rsplit("_",1)[1])
        ct_candidates=(CT_REVIEW/"shortlist_38"/row.case_id/"ct.nii.gz",CT_REVIEW/str(n)/"ct.nii.gz")
        ct=next((p for p in ct_candidates if p.is_file()),ct_candidates[0])
        old_b=OLD_PILOT_B/row.case_id/f"{row.organ}.nii.gz"
    else:
        ct=BLIND_CT/f"{row.blind_id}.nii.gz"
        old_b=BLIND_POST/row.blind_id/f"{row.organ}.nii.gz"
    return raw,label,ct,old_b


def load_canonical(path):
    img=nib.load(str(path)); ras=nib.as_closest_canonical(img)
    arr=np.asanyarray(ras.dataobj)
    if arr.ndim!=3: raise ValueError(f"not a 3D NIfTI: {path} shape={arr.shape}")
    return ras,arr


def phase1_reproduce(manifest):
    details=[]; maxima={"pilot_a":0.0,"blind50":0.0}; compared={"pilot_a":0,"blind50":0}; missing_saved={"pilot_a":0,"blind50":0}
    for row in manifest.itertuples(index=False):
        raw,label,ct,_=paths(row)
        for p in (raw,label,ct):
            if not p.is_file(): raise FileNotFoundError(f"missing mapped source: {p}")
        pimg,pmask=load_canonical(raw); limg,lmask=load_canonical(label); cimg,_=load_canonical(ct)
        if not grids_match(pimg,limg) or not grids_match(pimg,cimg) or not grids_match(limg,cimg):
            raise RuntimeError(f"RAS grid mismatch for {row.case_id}/{row.organ}; refusing metric calculation")
        new=legacy_dice_for_source(pmask>0,lmask>0,row.source)
        old=float(row.old_dice) if pd.notna(row.old_dice) else float("nan")
        if np.isfinite(old) and np.isfinite(new):
            difference=abs(old-new); maxima[row.source]=max(maxima[row.source],difference); compared[row.source]+=1
        elif np.isfinite(old)!=np.isfinite(new):
            raise RuntimeError(f"saved/recomputed Dice availability differs for {row.case_id}/{row.organ} ({row.source})")
        else: missing_saved[row.source]+=1
        details.append({"case_id":row.case_id,"organ":row.organ,"source":row.source,
                        "saved_dice":old,"recomputed_dice_ras":new,
                        "absolute_difference":abs(old-new) if np.isfinite(old) and np.isfinite(new) else np.nan,
                        "reproducible":(not np.isfinite(old) and not np.isfinite(new)) or (np.isfinite(old) and np.isfinite(new) and abs(old-new)<=0.001)})
    print("PHASE 1 REPRODUCIBILITY")
    for src in ("pilot_a","blind50"):
        print(f"{src}: compared={compared[src]}, both unscored={missing_saved[src]}, maximum absolute Dice difference={maxima[src]:.9g}")
    if any(maxima[s]>0.001 for s in maxima):
        raise RuntimeError("Phase 1 stop: saved-versus-recomputed Dice difference exceeds 0.001")
    return pd.DataFrame(details),maxima,compared,missing_saved


def existing_b_path(row):
    p=paths(row)[3]
    return p if p.is_file() else None


def compute_all(manifest):
    rows=[]; existing_checks=[]
    for row in manifest.itertuples(index=False):
        raw_path,label_path,ct_path,old_b=paths(row)
        aimg,a0=load_canonical(raw_path); cimg,c0=load_canonical(label_path); ctimg,_=load_canonical(ct_path)
        if not (grids_match(aimg,cimg) and grids_match(aimg,ctimg) and grids_match(cimg,ctimg)):
            raise RuntimeError(f"unexplained canonical grid mismatch for {row.case_id}/{row.organ}")
        A=(a0>0).copy(); C=(c0>0).copy(); B,na,nb,removed=clean_mask(A.copy())
        existing=existing_b_path(row)
        existing_status="missing_recomputed"
        if existing:
            bimg,bdata=load_canonical(existing)
            if not grids_match(aimg,bimg):
                existing_status="grid_mismatch"
            else:
                existing_status="equal" if np.array_equal(B,bdata>0) else "voxel_mismatch"
            existing_checks.append({"case_id":row.case_id,"organ":row.organ,"source":row.source,
                                    "existing_B_path":str(existing),"verification":existing_status})
        elif row.source=="blind50":
            # A missing blind B is regenerated from a copy of A, but remain explicit in audit.
            existing_checks.append({"case_id":row.case_id,"organ":row.organ,"source":row.source,
                                    "existing_B_path":"","verification":existing_status})
        spacing=tuple(float(x) for x in aimg.header.get_zooms()[:3]); voxel_ml=float(np.prod(spacing)/1000.0)
        da,dsa=dice(A,C); db,dsb=dice(B,C)
        ha=hd95_mm(A,C,spacing); hb=hd95_mm(B,C,spacing)
        empty_ref=not C.any(); empty_A=not A.any(); empty_B=not B.any()
        rows.append({"case_id":row.case_id,"organ":row.organ,"source":row.source,
                     "raw_prediction_path":str(raw_path),"reference_label_path":str(label_path),"ct_path":str(ct_path),
                     "canonical_shape_x":aimg.shape[0],"canonical_shape_y":aimg.shape[1],"canonical_shape_z":aimg.shape[2],
                     "spacing_x_mm":spacing[0],"spacing_y_mm":spacing[1],"spacing_z_mm":spacing[2],"voxel_volume_ml":voxel_ml,
                     "reference_voxels":int(C.sum()),"A_prediction_voxels":int(A.sum()),"B_prediction_voxels":int(B.sum()),
                     "reference_volume_ml":int(C.sum())*voxel_ml,"A_volume_ml":int(A.sum())*voxel_ml,"B_volume_ml":int(B.sum())*voxel_ml,
                     "voxels_removed":removed,"volume_removed_ml":removed*voxel_ml,"components_A_26":na,"components_B_26":component_count(B),
                     "components_removed":na-nb,"empty_reference":empty_ref,"empty_prediction_A":empty_A,"empty_prediction_B":empty_B,
                     "dice_A_vs_C":da,"dice_B_vs_C":db,"dice_status_A":"empty_reference" if empty_ref else dsa,
                     "dice_status_B":"empty_reference" if empty_ref else dsb,
                     "hd95_A_vs_C_mm":ha,"hd95_B_vs_C_mm":hb,
                     "hd95_status_A":"unavailable_empty_mask" if not np.isfinite(ha) else "ok",
                     "hd95_status_B":"unavailable_empty_mask" if not np.isfinite(hb) else "ok",
                     "dice_change_B_minus_A":db-da,"hd95_change_B_minus_A_mm":hb-ha,
                     "dice_change_classification":classify_dice_change(db-da),
                     "hd95_change_classification":classify_hd95_change(hb-ha) if np.isfinite(ha) and np.isfinite(hb) else "unavailable_empty_mask",
                     "existing_B_prediction_path":str(existing) if existing else "",
                     "existing_B_matches_fresh_recomputation":existing_status})
    bad=[r for r in existing_checks if r["verification"] in ("grid_mismatch","voxel_mismatch")]
    if bad: raise RuntimeError(f"existing B verification failed: {bad[:5]}")
    return pd.DataFrame(rows),pd.DataFrame(existing_checks)


def holm_adjust(p_values):
    p=np.asarray(p_values,float); out=np.full(p.shape,np.nan); idx=np.flatnonzero(np.isfinite(p))
    order=idx[np.argsort(p[idx])]; running=0.0; m=len(order)
    for rank,i in enumerate(order): running=max(running,(m-rank)*p[i]); out[i]=min(1.0,running)
    return out


def bootstrap_median_ci(values,seed,n_boot=BOOTSTRAPS):
    x=np.asarray(values,float); x=x[np.isfinite(x)]
    if not len(x): return (np.nan,np.nan)
    rng=np.random.default_rng(seed); samples=rng.choice(x,(n_boot,len(x)),replace=True)
    return tuple(float(v) for v in np.percentile(np.median(samples,axis=1),[2.5,97.5]))


def voxel_volume_bin(value):
    value=float(value)
    if value < 0.001: return "<0.001 mL"
    if value <= 0.003: return "0.001-0.003 mL"
    return ">0.003 mL"


def summarize(metrics):
    summaries=[]; subgroup=[]
    tests=[]
    for oi,organ in enumerate(ORGANS):
        g=metrics[(metrics.organ==organ)&(~metrics.empty_reference)].copy()
        g["voxel_volume_bin"]=g.voxel_volume_ml.map(voxel_volume_bin)
        for measure,delta_col,cls_col,tol,improve_fn in [
            ("Dice","dice_change_B_minus_A","dice_change_classification",0.001,None),
            ("HD95_mm","hd95_change_B_minus_A_mm","hd95_change_classification",1.0,None)]:
            x=g[delta_col].dropna().to_numpy(float)
            n=len(x)
            if measure=="Dice":
                improved=int((x>=tol).sum()); worsened=int((x<=-tol).sum()); unchanged=int((np.abs(x)<tol).sum())
            else:
                improved=int((x<=-tol).sum()); worsened=int((x>=tol).sum()); unchanged=int((np.abs(x)<tol).sum())
            median=float(np.median(x)) if n else np.nan
            ci=bootstrap_median_ci(x,SEED+oi*10+(0 if measure=="Dice" else 1))
            try: p=float(wilcoxon(x,zero_method="pratt",alternative="two-sided").pvalue) if n else np.nan
            except ValueError: p=1.0 if n else np.nan
            tests.append((organ,measure,p))
            summaries.append({"organ":organ,"measure":measure,"n_case_organ_pairs":n,"improved":improved,"unchanged":unchanged,"worsened":worsened,
                              "median_paired_change_B_minus_A":median,"bootstrap_95ci_low":ci[0],"bootstrap_95ci_high":ci[1],"wilcoxon_raw_p":p})
            for bi,label in enumerate(("<0.001 mL","0.001-0.003 mL",">0.003 mL")):
                q=g[g.voxel_volume_bin.astype(str)==label]
                vals=q[delta_col].dropna().to_numpy(float); k=len(vals)
                if measure=="Dice": imp=int((vals>=tol).sum()); wor=int((vals<=-tol).sum()); un=int((np.abs(vals)<tol).sum())
                else: imp=int((vals<=-tol).sum()); wor=int((vals>=tol).sum()); un=int((np.abs(vals)<tol).sum())
                subgroup.append({"organ":organ,"voxel_volume_bin":label,"measure":measure,"n_case_organ_pairs":k,
                                 "improved":imp,"unchanged":un,"worsened":wor,
                                 "median_paired_change_B_minus_A":float(np.median(vals)) if k else np.nan})
    pvals=holm_adjust([x[2] for x in tests])
    for row,padj in zip(summaries,pvals): row["wilcoxon_holm_adjusted_p"]=float(padj) if np.isfinite(padj) else np.nan
    return pd.DataFrame(summaries),pd.DataFrame(subgroup)


def write_report(out,manifest,phase1,metrics,summary,subgroup,checks,maxima,compared,missing_saved):
    lines=["DART-Seg A/B/C 94-case pilot after RAS canonicalization",
           "No inference was run. Original predictions, labels, CTs, and existing CSVs were read only.",
           "RAS canonicalization consists only of voxel-axis permutation and flip; no interpolation or resampling.",
           "A=raw DART prediction; B=independent 26-connected cleanup retaining components strictly >3000 voxels; C=original reference annotation.",
           "Analysis unit: case-organ pair. Stomach and colon from one case are not independent observations.",
           "The 94-case sample includes 44 Pilot A and 50 blind-50 cases; 38 of the 94 were selected through the lung-pattern review process.",
           "Results represent agreement with existing labels in a selected sample, not the full PanTSMini population. Existing labels are references, not independently verified ground truth. Improved Dice does not establish fewer annotation errors.",
           "\nPhase 1 saved-versus-recomputed A/C Dice:"]
    for source in ("pilot_a","blind50"):
        lines.append(f"{source}: compared={compared[source]}, both unscored={missing_saved[source]}, max absolute difference={maxima[source]:.12g}")
    lines.append(f"Phase 1 passed the 0.001 maximum-difference gate: {max(maxima.values())<=0.001}.")
    lines.append(f"\nGeometry: rows={len(metrics)}, unique cases={metrics.case_id.nunique()}, case-organ keys={metrics[['case_id','organ']].drop_duplicates().shape[0]}, canonical CT/prediction/reference grids all validated.")
    lines.append("\nExisting cleaned B checks:")
    if checks.empty: lines.append("none found; B recomputed from copies of A")
    else:
        for k,v in checks.verification.value_counts().items(): lines.append(f"{k}: {v}")
    lines.append("\nPer-organ paired summaries (B-A; classifications use user-specified thresholds):")
    lines.append(summary.to_string(index=False))
    lines.append("\nVoxel-volume subgroup summaries:")
    lines.append(subgroup.to_string(index=False))
    lines.append("\nVoxel-volume bin case-organ counts:")
    for organ in ORGANS:
        g=metrics[(metrics.organ==organ)&(~metrics.empty_reference)]
        lines.append(f"{organ}: "+", ".join(f"{lab}={int(((g.voxel_volume_ml<0.001) if lab=='<0.001 mL' else ((g.voxel_volume_ml>=0.001)&(g.voxel_volume_ml<=0.003) if lab=='0.001-0.003 mL' else g.voxel_volume_ml>0.003)).sum())}" for lab in ("<0.001 mL","0.001-0.003 mL",">0.003 mL")))
    lines.append("\nEmpty-mask accounting:")
    lines.append(f"empty reference rows={int(metrics.empty_reference.sum())}; empty A predictions={int(metrics.empty_prediction_A.sum())}; empty B predictions={int(metrics.empty_prediction_B.sum())}")
    lines.append("Completely emptied predictions:")
    emptied=metrics[metrics.empty_prediction_B & ~metrics.empty_prediction_A]
    if emptied.empty: lines.append("none")
    else: lines.extend(f"{r.case_id},{r.organ}: A voxels={int(r.A_prediction_voxels)}, removed={int(r.voxels_removed)}" for r in emptied.itertuples(index=False))
    removed=metrics.volume_removed_ml.dropna()
    lines.append(f"total volume removed across all pairs={removed.sum():.9g} mL; median per pair={removed.median():.9g} mL; largest single removal={removed.max():.9g} mL")
    lines.append("\nHD95: binary mask minus binary erosion surface; directed 95th-percentile nearest-surface distances in mm; symmetric value is the larger direction. Computed in the combined mask bbox plus one-voxel margin. Any empty A, B, or C makes that HD95 unavailable (blank in CSV), not zero.")
    lines.append("Wilcoxon p-values are raw two-sided signed-rank tests; Holm adjustment covers the four organ-by-measure tests. Bootstrap intervals are percentile intervals from 1,000 paired case-organ resamples with fixed seed.")
    return "\n".join(lines)+"\n"


def run():
    if OUTPUT.exists(): raise FileExistsError(f"Refusing to overwrite existing output folder: {OUTPUT}")
    for p in (PILOT_METRICS,BLIND_METRICS,BLIND_KEY):
        if not p.is_file(): raise FileNotFoundError(p)
    manifest,pilot,blind,mapping=metric_manifest()
    # Reproducibility is the hard gate and runs before any new A/B/C output is made.
    repro,maxima,compared,missing_saved=phase1_reproduce(manifest)
    metrics,checks=compute_all(manifest)
    summary,subgroup=summarize(metrics)
    # Optional shortlist coverage count: only case_id is read; no score/group field is used.
    shortlist_count=None
    if SHORTLIST.is_file():
        short=pd.read_csv(SHORTLIST,usecols=["case_id"],low_memory=False)
        shortlist_count=len(set(short.case_id.astype(str)) & set(manifest.case_id.astype(str)))
    OUTPUT.mkdir(parents=True)
    metrics.to_csv(OUTPUT/"dart_abc_case_metrics.csv",index=False)
    repro.to_csv(OUTPUT/"dice_reproducibility.csv",index=False)
    summary.to_csv(OUTPUT/"organ_summary.csv",index=False)
    for organ in ORGANS: summary[summary.organ.eq(organ)].to_csv(OUTPUT/f"{organ}_summary.csv",index=False)
    subgroup.to_csv(OUTPUT/"voxel_size_subgroup_analysis.csv",index=False)
    emptied=metrics[metrics.empty_prediction_B & ~metrics.empty_prediction_A][["case_id","organ","A_prediction_voxels","voxels_removed","volume_removed_ml"]]
    emptied.to_csv(OUTPUT/"emptied_predictions.csv",index=False)
    checks.to_csv(OUTPUT/"existing_B_verification.csv",index=False)
    report=write_report(OUTPUT,manifest,repro,metrics,summary,subgroup,checks,maxima,compared,missing_saved)
    if shortlist_count is not None: report += f"Shortlist overlap in this cohort (case IDs only): {shortlist_count} distinct cases.\n"
    (OUTPUT/"dart_abc_report.txt").write_text(report,encoding="utf-8")
    print(report)
    print("Output directory:",OUTPUT)

if __name__=="__main__": run()
