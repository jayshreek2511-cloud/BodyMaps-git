"""Read-only geometry audit for raw DART predictions versus reference NIfTIs."""
from __future__ import annotations
import json
from pathlib import Path

import nibabel as nib
import numpy as np
import pandas as pd

ROOT=Path(r"D:\PanTS_data")
OUTPUT=ROOT/"dart_abc_grid_audit"
INVENTORY=ROOT/"dart_abc"/"dart_abc_pair_inventory.csv"
CT_REVIEW=ROOT/"ct_review"
BLIND_CT=ROOT/"blind_block1001_2000"/"ct"
BLIND_KEY=ROOT/"blind_block1001_2000"/"sample_KEY.csv"
PILOT_PREDS=ROOT/"dart_pilot_a"/"preds"
BLIND_PREDS=ROOT/"dart_blind50_full_raw"/"preds"
LABELS=ROOT/"labels"
ATOL=1e-4


def same_grid(shape_a, affine_a, shape_b, affine_b, atol=ATOL):
    return tuple(shape_a[:3])==tuple(shape_b[:3]) and np.allclose(affine_a,affine_b,rtol=0,atol=atol)


def corners_world(shape, affine):
    """RAS-world coordinates of the 8 voxel-edge corners (no voxel data access)."""
    bounds=[(-0.5,float(n)-0.5) for n in shape[:3]]
    ijk=np.array([[x,y,z,1.0] for x in bounds[0] for y in bounds[1] for z in bounds[2]])
    xyz=(np.asarray(affine,dtype=float)@ijk.T).T[:,:3]
    return xyz.min(axis=0),xyz.max(axis=0)


def classify_geometry(native_equal, canonical_equal, canonical_ct_equal, orientation_pred, orientation_ref,
                       spacing_pred, spacing_ref, origin_equal, fov_equal):
    if native_equal:
        return "already_same_grid"
    if canonical_equal and canonical_ct_equal:
        return "stored_orientation_axis_order_only"
    reasons=[]
    if tuple(orientation_pred)!=tuple(orientation_ref): reasons.append("orientation")
    if not np.allclose(spacing_pred,spacing_ref,rtol=0,atol=ATOL): reasons.append("voxel_spacing")
    if not origin_equal: reasons.append("origin")
    if not fov_equal: reasons.append("physical_fov")
    if not reasons: reasons.append("affine_or_shape_difference")
    return "unresolved_"+"_and_".join(reasons)


def ct_path_for(row):
    if str(row.source)=="pilot_a":
        cid=str(row.case_id); number=int(cid.rsplit("_",1)[1])
        options=(CT_REVIEW/"shortlist_38"/cid/"ct.nii.gz",CT_REVIEW/str(number)/"ct.nii.gz")
        return next((p for p in options if p.is_file()),options[0])
    folder=Path(str(row.raw_prediction_path)).parent.name
    return BLIND_CT/f"{folder}.nii.gz"


def pair_audit(row):
    pred_path=Path(row.raw_prediction_path); label_path=Path(row.label_path); ct_path=ct_path_for(row)
    result={"case_id":str(row.case_id),"organ":str(row.organ),"source":str(row.source),
            "raw_prediction_path":str(pred_path),"reference_label_path":str(label_path),
            "ct_path":str(ct_path),"raw_prediction_exists":pred_path.is_file(),
            "reference_label_exists":label_path.is_file(),"ct_exists":ct_path.is_file()}
    if not pred_path.is_file() or not label_path.is_file() or not ct_path.is_file():
        result.update({"audit_status":"missing_source_file","mismatch_type":"unresolved_missing_source",
                       "reason":"one or more case-mapped NIfTI files are missing"})
        return result
    try:
        p=nib.load(str(pred_path)); l=nib.load(str(label_path)); c=nib.load(str(ct_path))
        pc=nib.as_closest_canonical(p); lc=nib.as_closest_canonical(l); cc=nib.as_closest_canonical(c)
    except Exception as exc:
        result.update({"audit_status":"unreadable","mismatch_type":"unresolved_unreadable",
                       "reason":f"{type(exc).__name__}: {exc}"})
        return result
    pa,la,ca=np.asarray(p.affine),np.asarray(l.affine),np.asarray(c.affine)
    pshape,lshape,cshape=tuple(p.shape[:3]),tuple(l.shape[:3]),tuple(c.shape[:3])
    psp=np.asarray(p.header.get_zooms()[:3],float); lsp=np.asarray(l.header.get_zooms()[:3],float); csp=np.asarray(c.header.get_zooms()[:3],float)
    pdirs=np.linalg.norm(pa[:3,:3],axis=0); ldirs=np.linalg.norm(la[:3,:3],axis=0); cdirs=np.linalg.norm(ca[:3,:3],axis=0)
    pmin,pmax=corners_world(pshape,pa); lmin,lmax=corners_world(lshape,la); cmin,cmax=corners_world(cshape,ca)
    native=same_grid(pshape,pa,lshape,la)
    canonical=same_grid(pc.shape,pc.affine,lc.shape,lc.affine)
    pred_ct=same_grid(pc.shape,pc.affine,cc.shape,cc.affine)
    label_ct=same_grid(lc.shape,lc.affine,cc.shape,cc.affine)
    pbox=np.r_[pmin,pmax]; lbox=np.r_[lmin,lmax]; cbox=np.r_[cmin,cmax]
    fov_equal=np.allclose(pbox,lbox,rtol=0,atol=ATOL)
    origin_equal=np.allclose(pa[:3,3],la[:3,3],rtol=0,atol=ATOL)
    mismatch=classify_geometry(native,canonical,pred_ct,nib.aff2axcodes(pa),nib.aff2axcodes(la),pdirs,ldirs,origin_equal,fov_equal)
    same_canonical_ct=pred_ct and label_ct
    if native: audit_status="already_same_grid"
    elif canonical and same_canonical_ct: audit_status="verified_common_ras_grid"
    else: audit_status="not_safely_comparable"
    # Details distinguish stored-array orientation from physical geometry.
    if mismatch=="stored_orientation_axis_order_only":
        detail=(f"Native stored axes differ: prediction {pshape}/{nib.aff2axcodes(pa)} vs label "
                f"{lshape}/{nib.aff2axcodes(la)}; after RAS canonicalization both exactly match the "
                f"corresponding CT grid. Physical bounds agree; no resampling needed to establish the grid.")
    else:
        detail=(f"Native shape_equal={pshape==lshape}; affine_equal={np.allclose(pa,la,rtol=0,atol=ATOL)}; "
                f"canonical_pred_label={canonical}; pred_ct={pred_ct}; label_ct={label_ct}; "
                f"origin_equal={origin_equal}; physical_fov_equal={fov_equal}.")
    result.update({
        "audit_status":audit_status,"mismatch_type":mismatch,"reason":detail,
        "prediction_shape_native":json.dumps(pshape),"label_shape_native":json.dumps(lshape),"ct_shape_native":json.dumps(cshape),
        "prediction_affine_native":json.dumps(pa.tolist()),"label_affine_native":json.dumps(la.tolist()),"ct_affine_native":json.dumps(ca.tolist()),
        "prediction_spacing_header_mm":json.dumps(psp.tolist()),"label_spacing_header_mm":json.dumps(lsp.tolist()),"ct_spacing_header_mm":json.dumps(csp.tolist()),
        "prediction_spacing_affine_mm":json.dumps(pdirs.tolist()),"label_spacing_affine_mm":json.dumps(ldirs.tolist()),"ct_spacing_affine_mm":json.dumps(cdirs.tolist()),
        "prediction_axcodes_native":"".join(nib.aff2axcodes(pa)),"label_axcodes_native":"".join(nib.aff2axcodes(la)),"ct_axcodes_native":"".join(nib.aff2axcodes(ca)),
        "prediction_origin_ras_mm":json.dumps(pa[:3,3].tolist()),"label_origin_ras_mm":json.dumps(la[:3,3].tolist()),"ct_origin_ras_mm":json.dumps(ca[:3,3].tolist()),
        "prediction_bounds_ras_mm":json.dumps(np.r_[pmin,pmax].tolist()),"label_bounds_ras_mm":json.dumps(np.r_[lmin,lmax].tolist()),"ct_bounds_ras_mm":json.dumps(np.r_[cmin,cmax].tolist()),
        "native_shape_equal":pshape==lshape,"native_affine_equal":bool(np.allclose(pa,la,rtol=0,atol=ATOL)),
        "native_orientation_equal":nib.aff2axcodes(pa)==nib.aff2axcodes(la),"native_spacing_equal":bool(np.allclose(psp,lsp,rtol=0,atol=ATOL)),
        "native_origin_equal":bool(origin_equal),"native_physical_fov_equal":bool(fov_equal),
        "canonical_prediction_shape":json.dumps(tuple(pc.shape[:3])),"canonical_label_shape":json.dumps(tuple(lc.shape[:3])),"canonical_ct_shape":json.dumps(tuple(cc.shape[:3])),
        "canonical_prediction_affine":json.dumps(pc.affine.tolist()),"canonical_label_affine":json.dumps(lc.affine.tolist()),"canonical_ct_affine":json.dumps(cc.affine.tolist()),
        "canonical_prediction_label_match":bool(canonical),"canonical_prediction_ct_match":bool(pred_ct),"canonical_label_ct_match":bool(label_ct),
        "potential_common_physical_grid":bool(canonical and same_canonical_ct),
    })
    return result


def build_report(all_rows, mismatch_rows):
    df=pd.DataFrame(all_rows); mm=pd.DataFrame(mismatch_rows)
    lines=["DART A/B/C PREDICTION-REFERENCE GRID AUDIT",f"All metric pairs audited: {len(df)}",
           f"Direct native-grid mismatches: {len(mm)}",f"Missing or unreadable source rows: {int((df.audit_status.isin(['missing_source_file','unreadable'])).sum())}",
           "Comparison convention: NIfTI affine coordinates are interpreted in RAS world millimetres. Grid equality uses shape plus affine absolute tolerance 1e-4, with relative tolerance zero. Native source files were not changed or resampled.",
           "\nMismatch-type counts:"]
    for typ,n in mm.mismatch_type.value_counts(dropna=False).items(): lines.append(f"  {typ}: {n}")
    lines.append("\nCanonical source-grid counts among native mismatches:")
    for col,label in (("canonical_prediction_label_match","prediction-label canonical exact"),("canonical_prediction_ct_match","prediction-CT canonical exact"),("canonical_label_ct_match","label-CT canonical exact"),("potential_common_physical_grid","common prediction/label/CT RAS grid established")):
        lines.append(f"  {label}: {int(mm[col].fillna(False).sum())}/{len(mm)}")
    lines.append("\nExamples by mismatch type:")
    for typ,g in mm.groupby("mismatch_type",dropna=False):
        lines.append(f"  {typ}: "+", ".join(f"{r.case_id}/{r.organ}" for r in g.head(5).itertuples(index=False)))
    lines.append("\nPairs potentially alignable from verified source geometry:")
    good=mm[mm.potential_common_physical_grid.fillna(False)]
    lines.extend(f"  {r.case_id},{r.organ}" for r in good.itertuples(index=False))
    if good.empty: lines.append("  none")
    lines.append("\nPairs not currently safe to compare:")
    bad=mm[~mm.potential_common_physical_grid.fillna(False)]
    lines.extend(f"  {r.case_id},{r.organ}: {r.mismatch_type}; {r.reason}" for r in bad.itertuples(index=False))
    if bad.empty: lines.append("  none")
    lines.append("\nAssessment scope: headers and physical geometry only. No inference, voxel resampling, or segmentation-quality interpretation was performed.")
    return "\n".join(lines)


def validate_case_mapping(inv):
    key=pd.read_csv(BLIND_KEY,usecols=["blind_id","case_id"],low_memory=False)
    if key.blind_id.duplicated().any(): raise ValueError("sample_KEY has duplicate blind_id values")
    blind_map=dict(zip(key.blind_id.astype(str),key.case_id.astype(str)))
    for r in inv.itertuples(index=False):
        cid,organ,source=str(r.case_id),str(r.organ),str(r.source)
        if organ not in {"stomach","colon"}: raise ValueError(f"unexpected organ {organ}")
        raw=Path(r.raw_prediction_path)
        if source=="pilot_a":
            if raw.parent.name!=cid: raise ValueError(f"Pilot prediction folder does not match case_id for {cid}/{organ}")
            expected_raw=PILOT_PREDS/cid/f"{organ}.nii.gz"
        elif source=="blind50":
            blind_id=raw.parent.name
            if blind_map.get(blind_id)!=cid: raise ValueError(f"blind mapping does not verify for {blind_id}/{organ}")
            expected_raw=BLIND_PREDS/blind_id/f"{organ}.nii.gz"
        else: raise ValueError(f"unknown prediction source {source}")
        expected_label=LABELS/cid/"segmentations"/f"{organ}.nii.gz"
        if raw.resolve()!=expected_raw.resolve(): raise ValueError(f"unexpected raw prediction path for {cid}/{organ}")
        if Path(r.label_path).resolve()!=expected_label.resolve(): raise ValueError(f"unexpected reference label path for {cid}/{organ}")


def run():
    if OUTPUT.exists(): raise FileExistsError(f"Refusing to overwrite {OUTPUT}")
    if not INVENTORY.is_file(): raise FileNotFoundError(INVENTORY)
    inv=pd.read_csv(INVENTORY,low_memory=False)
    required={"case_id","organ","source","raw_prediction_path","label_path","raw_label_grid_match"}
    missing=required-set(inv.columns)
    if missing: raise ValueError(f"inventory missing columns {sorted(missing)}")
    mismatch=inv[~inv.raw_label_grid_match.astype(bool)].copy()
    if len(inv)!=188 or len(mismatch)!=162: raise ValueError(f"Expected 188 pairs and 162 direct grid mismatches, found {len(inv)} and {len(mismatch)}")
    validate_case_mapping(inv)
    results=[pair_audit(r) for r in mismatch.itertuples(index=False)]
    # Reuse the detailed rows above; inspect only the 26 already-matching pairs additionally.
    mismatch_keys={(r["case_id"],r["organ"]):r for r in results}
    all_results=[]
    for r in inv.itertuples(index=False):
        k=(str(r.case_id),str(r.organ))
        all_results.append(mismatch_keys[k] if k in mismatch_keys else pair_audit(r))
    all_df=pd.DataFrame(all_results); mm_df=pd.DataFrame(results)
    OUTPUT.mkdir(parents=True)
    all_df.to_csv(OUTPUT/"dart_abc_grid_audit_all_pairs.csv",index=False)
    mm_df.to_csv(OUTPUT/"dart_abc_grid_audit.csv",index=False)
    report=build_report(all_results,results)
    (OUTPUT/"dart_abc_grid_audit_report.txt").write_text(report+"\n",encoding="utf-8")
    print(report)
    print("Case-level CSV:",OUTPUT/"dart_abc_grid_audit.csv")
    print("All-pairs header audit:",OUTPUT/"dart_abc_grid_audit_all_pairs.csv")
    print("Report:",OUTPUT/"dart_abc_grid_audit_report.txt")

if __name__=="__main__": run()
