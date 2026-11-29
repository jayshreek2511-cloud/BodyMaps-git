from __future__ import annotations
import csv, json
from pathlib import Path
import numpy as np, SimpleITK as sitk
from scipy import ndimage as ndi

ROOT=Path(__file__).parent
MANIFEST=Path(r"D:\PanTS_data\dart_candidate_full_2068_v1\analysis\consolidated_1942\correction_priority_all_1942.csv")
FEATURES=Path(r"D:\PanTS_data\features_all.csv")
DATA=Path(r"D:\PanTS_data")
OUT_CSV=ROOT/"scan_coverage_audit_final_v2.csv"
OUT_MANIFEST=ROOT/"selected_case_manifest_final_v2.csv"
OUT_REPORT=ROOT/"control_and_scan_audit_final_v2.md"
SELECTED=[("P4","stomach","PanTS_00002628"),("P4","colon","PanTS_00004170"),("P3","stomach","PanTS_00003360"),("P3","colon","PanTS_00007350"),("P1","stomach","PanTS_00005444"),("P1","colon","PanTS_00002532"),("P1","colon","PanTS_00003091"),("P1","stomach","PanTS_00000950"),("P2","stomach","PanTS_00001826"),("P2","colon","PanTS_00008534")]
for p in (OUT_CSV,OUT_MANIFEST,OUT_REPORT):
    if p.exists(): raise SystemExit(f"Refusing to overwrite {p}")

def native_geom(im):
    return {"size_xyz":list(im.GetSize()),"shape_zyx":list(sitk.GetArrayViewFromImage(im).shape),"spacing_xyz_mm":list(im.GetSpacing()),"origin_lps_mm":list(im.GetOrigin()),"direction":list(im.GetDirection()),"orientation_code":sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(im.GetDirection())}
def close(a,b,tol=1e-4): return len(a)==len(b) and max((abs(float(x)-float(y)) for x,y in zip(a,b)),default=0)<=tol
def same_grid(a,b): return tuple(a.GetSize())==tuple(b.GetSize()) and close(a.GetSpacing(),b.GetSpacing()) and close(a.GetOrigin(),b.GetOrigin()) and close(a.GetDirection(),b.GetDirection())
def edges(mask):
    b=np.zeros(mask.shape,bool); b[0]=mask[0];b[-1]|=mask[-1];b[:,0]|=mask[:,0];b[:,-1]|=mask[:,-1];b[:,:,0]|=mask[:,:,0];b[:,:,-1]|=mask[:,:,-1]
    d={"axis0_min":int(mask[0].sum()),"axis0_max":int(mask[-1].sum()),"axis1_min":int(mask[:,0,:].sum()),"axis1_max":int(mask[:,-1,:].sum()),"axis2_min":int(mask[:,:,0].sum()),"axis2_max":int(mask[:,:,-1].sum())}
    return d,int(np.count_nonzero(b))
def bounds(mask,im):
    ix=np.where(mask)
    if not ix[0].size:return None
    lo=[int(x.min()) for x in ix];hi=[int(x.max()) for x in ix]
    pts=[im.TransformIndexToPhysicalPoint((x,y,z)) for z in (lo[0],hi[0]) for y in (lo[1],hi[1]) for x in (lo[2],hi[2])]
    a=np.asarray(pts)
    return {"index_zyx_min":lo,"index_zyx_max":hi,"physical_lps_min_mm":a.min(0).tolist(),"physical_lps_max_mm":a.max(0).tolist()}

def read_csv(p):
    with p.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
mr=read_csv(MANIFEST); fr=read_csv(FEATURES); mm={(r['case_id'],r['organ']):r for r in mr};fm={(r['case_id'],r['organ']):r for r in fr}
if len(mm)!=len(mr): raise SystemExit('Duplicate keys in candidate manifest')
results=[]; chosen=[]
for priority,organ,cid in SELECTED:
    r=mm.get((cid,organ));f=fm.get((cid,organ))
    if r is None or f is None or r['priority']!=priority: raise SystemExit(f"Priority/key mismatch: {priority} {cid} {organ}")
    if priority in ("P3","P4") and f.get('any_edge_touch','').lower() not in ('false','0'): raise SystemExit(f"Selected P3/P4 reference touches scan edge: {cid} {organ}")
    paths={"ct":Path(r['ct_path']),"reference":Path(r['existing_annotation_path']),"dart_raw":Path(r['raw_prediction_path']),"dart_clean":Path(r['postprocessed_prediction_path']),"viewer_ct":DATA/".."/"PanTS_view"/"image_only"/cid/"ct.nii.gz","combined":DATA/"labels"/cid/"combined_labels.nii.gz"}
    paths['viewer_ct']=Path(r'D:\PanTS_view')/'image_only'/cid/'ct.nii.gz'
    native={}
    for k,p in paths.items():
        if not p.is_file():
            if k in ('viewer_ct','combined'): native[k]={'exists':False};continue
            raise SystemExit(f"Missing {k}: {p}")
        native[k]=native_geom(sitk.ReadImage(str(p)))
    imgs={k:sitk.ReadImage(str(paths[k])) for k in ('ct','reference','dart_raw','dart_clean')}
    orient=sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(imgs['ct'].GetDirection())
    oriented={k:sitk.DICOMOrient(v,orient) for k,v in imgs.items()}
    ref=oriented['ct']
    matches={k:same_grid(ref,v) for k,v in oriented.items() if k!='ct'}
    if not all(matches.values()): raise SystemExit(f"Grid mismatch after lossless reorientation {cid}: {matches}")
    viewer_match=False
    if paths['viewer_ct'].is_file(): viewer_match=same_grid(ref,sitk.DICOMOrient(sitk.ReadImage(str(paths['viewer_ct'])),orient))
    if not viewer_match: raise SystemExit(f"Viewer CT physical grid does not match source: {cid}")
    sp=np.asarray(ref.GetSpacing());size=np.asarray(ref.GetSize());arrays={k:sitk.GetArrayFromImage(v)>0 for k,v in oriented.items() if k!='ct'}
    vox_ml=float(np.prod(sp)/1000); record={"priority":priority,"case_id":cid,"organ":organ,"priority_reason":r['priority_reason'],"original_QA_status":r['original_QA_status'],"original_QA_reason":r['original_QA_reason'],"native_geometry_json":json.dumps(native,separators=(',',':')),"canonical_orientation_code":orient,"canonical_size_xyz":json.dumps(ref.GetSize()),"canonical_shape_zyx":json.dumps(arrays['reference'].shape),"canonical_spacing_xyz_mm":json.dumps(sp.tolist()),"canonical_origin_lps_mm":json.dumps(ref.GetOrigin()),"canonical_direction":json.dumps(ref.GetDirection()),"canonical_fov_xyz_mm":json.dumps(((size-1)*sp).tolist()),"canonical_grid_checks":json.dumps(matches),"viewer_ct_geometry_match":viewer_match,"axial_slices":int(size[2]),"axial_step_mm":float(sp[2]),"axial_step_uniform_by_nifti_affine":True,"voxel_volume_ml":vox_ml,"raw_dice_from_manifest":float(r['dice_raw']),"raw_volume_ratio_from_manifest":float(r['volume_ratio_raw']),"priority_row_ct_path":r['ct_path'],"priority_row_reference_path":r['existing_annotation_path'],"priority_row_raw_prediction_path":r['raw_prediction_path'],"priority_row_clean_prediction_path":r['postprocessed_prediction_path']}
    sampled=np.asarray(sitk.GetArrayViewFromImage(ref)[:,::8,::8],dtype=np.float32);delta=np.abs(np.diff(sampled.mean((1,2))))
    record['sampled_slice_mean_abs_jump_max_hu']=float(delta.max()) if delta.size else None;record['sampled_slice_mean_abs_jump_median_hu']=float(np.median(delta)) if delta.size else None
    for k,a in arrays.items():
        d,u=edges(a); n=int(ndi.label(a,structure=np.ones((3,3,3),bool))[1]) if a.any() else 0
        record[k+'_voxels']=int(a.sum());record[k+'_volume_ml']=float(a.sum()*vox_ml);record[k+'_components_26']=n;record[k+'_edge_union_voxels']=u;record[k+'_edge_face_voxels']=json.dumps(d);record[k+'_bounds_json']=json.dumps(bounds(a,ref),separators=(',',':'))
    cp=paths['combined']
    if cp.is_file():
        comb=sitk.DICOMOrient(sitk.ReadImage(str(cp)),orient);record['combined_grid_match']=same_grid(ref,comb)
        if record['combined_grid_match']:
            ca=sitk.GetArrayViewFromImage(comb);target=25 if organ=='stomach' else 6
            record['dart_raw_overlap_non_target_label_voxels']=int(np.count_nonzero(arrays['dart_raw']&(ca!=0)&(ca!=target)))
        else: record['dart_raw_overlap_non_target_label_voxels']=''
    else:record['combined_grid_match']=False;record['dart_raw_overlap_non_target_label_voxels']=''
    record['feature_any_edge_touch']=f.get('any_edge_touch');record['feature_edge_z_min']=f.get('touches_scan_edge_z_min');record['feature_edge_z_max']=f.get('touches_scan_edge_z_max');record['feature_spacing_z_mm']=f.get('spacing_z');record['manifest_lung_overlap_fraction']=r.get('fraction_of_raw_pred_inside_label_lungs')
    results.append(record);chosen.append({k:r[k] for k in ('case_id','organ','priority','priority_reason','original_QA_status','original_QA_reason','dice_raw','volume_ratio_raw','n_components_label','n_components_raw','largest_component_fraction_raw','fraction_of_raw_pred_inside_label_lungs','ct_path','existing_annotation_path','raw_prediction_path','postprocessed_prediction_path')})
for path,rows in ((OUT_CSV,results),(OUT_MANIFEST,chosen)):
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
lines=['# P3/P4 control selection and ten-case scan coverage audit (final)','',
'## P3/P4 selection','',
'Priority definitions were read from the source plan: P4 means no strong/moderate DART disagreement signals; P3 means exactly one or more moderate signal(s) without P1/P2. These are provisional review-priority categories, not truth labels. All four selected references are nonempty and have no boundary-contact flags in `features_all.csv`; source CT, reference and DART files exist. Selection favored fewer components, measured low/no lung-label overlap where available, high raw Dice and ratio near one. Dice here is model agreement with the existing annotation only.','',
'- P4 stomach `PanTS_00002628`: raw Dice 0.9621, volume ratio 1.0322, label/raw components 1/1; no edge flags; raw overlap with label lungs 0.','- P4 colon `PanTS_00004170`: raw Dice 0.8827, ratio 1.2217, label/raw components 4/1; no edge flags; lung-overlap metric is unavailable in source manifest.','- P3 stomach `PanTS_00003360`: one moderate ratio signal (1.2777), raw Dice 0.8417, label/raw components 1/2, largest raw component fraction 0.99995; no edge flags; measured lung overlap 0.','- P3 colon `PanTS_00007350`: one moderate ratio signal (1.2720), raw Dice 0.8295, label/raw components 1/1; no edge flags; measured lung overlap 0.','',
'The original QA status for these P3/P4 examples is still `suspicious`; P4 does not mean the annotations are independently confirmed good. The previous draft selected edge-touching controls and is superseded by this final selection.','',
'## Geometry and coverage','',
'All ten CTs, original separate masks, raw DART predictions and cleaned predictions were readable. Their native affines can differ by array flips/origin representation; after lossless `SimpleITK.DICOMOrient` to each CT direction, every selected mask exactly matched the CT size, spacing, origin and direction within 1e-4. No interpolation or resampling was done. All ten viewer CT copies under `D:\\PanTS_view\\image_only` matched the source CT physical grid. Detailed native geometries for each file, canonical grid checks, physical bounds and six face contacts are in `scan_coverage_audit_final_v2.csv`.','',
'NIfTI affines encode a uniform regular slice grid. The original DICOM per-slice positions are not retained in these NIfTI files, so missing acquisitions or slice discontinuities cannot be conclusively excluded from NIfTI metadata alone. Sampled adjacent-slice mean-HU changes in the CSV are descriptive only. No unseen anatomy was reconstructed. Boundary contact is evidence about the saved mask touching the image array boundary, but alone cannot distinguish acquisition crop from annotation extent.','',
'| Priority | Case | Organ | Native CT xyz size | Native spacing xyz (mm) | FOV xyz (mm) | Axial slices × step | Label edge contacts | Raw DART edge contacts | Label/raw mL | Label/raw components | Sampled maximum adjacent mean-HU change |','|---|---|---|---|---|---|---|---|---|---|---|---|']
for r in results:
 g=json.loads(r['native_geometry_json']); ct=g['ct']; fov=json.loads(r['canonical_fov_xyz_mm']); label_edges=json.loads(r['reference_edge_face_voxels']);raw_edges=json.loads(r['dart_raw_edge_face_voxels']);fmt=lambda d:', '.join(k for k,v in d.items() if v>0) or 'none'
 lines.append(f"| {r['priority']} | {r['case_id']} | {r['organ']} | {ct['size_xyz']} | {ct['spacing_xyz_mm']} | {json.dumps(fov)} | {r['axial_slices']} × {r['axial_step_mm']:.3f} | {fmt(label_edges)} | {fmt(raw_edges)} | {r['reference_volume_ml']:.2f} / {r['dart_raw_volume_ml']:.2f} | {r['reference_components_26']} / {r['dart_raw_components_26']} | {r['sampled_slice_mean_abs_jump_max_hu']:.2f} |")
lines += ['', '## Scan-coverage observations','']
for r in results:
 fov=json.loads(r['canonical_fov_xyz_mm']); ed=json.loads(r['reference_edge_face_voxels']); ax=axface=[k for k in ('axis0_min','axis0_max') if ed[k]>0]; axname=('lowest axial array face '+ax[0] if ax else 'neither axial array face'); lines.append(f"- {r['priority']} {r['case_id']} {r['organ']}: reference touches {', '.join(k for k,v in ed.items() if v>0) or 'no volume faces'}; axial FOV span {fov[2]:.1f} mm ({r['axial_slices']} slices at {r['axial_step_mm']:.3f} mm); {axname}.")
lines += ['', 'P1 coverage measures: 5444 stomach CT axial span 148.0 mm and reference touches axial minimum; 2532 colon span 186.4 mm and reference touches axial maximum; 3091 colon span 159.2 mm and reference touches axial minimum; 0950 stomach span 76.5 mm and reference touches axial maximum. These are flags for visual review, not evidence that an annotation is wrong.','',
'## Synthetic MCP gate and stop','',
'Existing local nnInteractive 2.7.0 service was observed at 127.0.0.1:1527; authenticated health/capability checks returned HTTP 200, including supports_initial_label=true. The isolated extension adds a `new_object_from_mask` MCP tool to the official agent process only. It uses lossless axis reorientation, strict geometry checks, and `AgentWorkspace._send_mask()`/`add_initial_seg_interaction(..., run_prediction=False)`. Official package files were not changed. Three local CPU unit tests passed.','',
'The required end-to-end synthetic MCP test did not execute: Codex CLI returned “MCP tool call requires approval, but approval policy is never.” A proposed `--approve-for-me` attempt was rejected by automatic approval review because it would bypass the MCP approval barrier. No bypass or alternate execution path was used. Thus actual MCP seed injection, prompt-driven prediction changes, views and export remain unverified. No real PanTS CT was sent to the provider, and no real-case visual review or refinement began.','',
'Gate status: BLOCKED before P4/P3 processing. Do not proceed to P2/P1 or BodyMaps integration until a supported MCP approval path is available and the complete synthetic end-to-end test succeeds. Any future masks remain `REVIEW_REQUIRED` until independent review.','',
'## Files','',f'- `{OUT_MANIFEST}`: four selected controls plus the six requested P1/P2 pairs and their source priority evidence.','- `{OUT_CSV}`: native and canonical grid data, physical extents, mask component counts, six-face contacts, viewer-copy geometry checks and measured overlap context.','- This report separates measured NIfTI geometry from visual interpretation; it does not establish anatomical correctness.']
OUT_REPORT.write_text('\n'.join(lines)+'\n',encoding='utf-8')
print('WROTE',OUT_CSV);print('WROTE',OUT_MANIFEST);print('WROTE',OUT_REPORT);print('ROWS',len(results),'all_grid_checks',all(all(json.loads(r['canonical_grid_checks']).values()) and r['viewer_ct_geometry_match'] for r in results));
for r in results:print(r['priority'],r['case_id'],r['organ'],'shape',r['canonical_shape_zyx'],'labelEdges',r['reference_edge_face_voxels'],'rawEdges',r['dart_raw_edge_face_voxels'],'FOVz',round(json.loads(r['canonical_fov_xyz_mm'])[2],1))



