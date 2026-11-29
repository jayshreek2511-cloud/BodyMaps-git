from pathlib import Path
import csv, json, hashlib
import numpy as np
import nibabel as nib
from scipy import ndimage

ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v17_CodexAgent\six_case_run_20261124_01')
CTROOT=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\ct')
LABROOT=Path(r'D:\PanTS_data\labels')
DARTROOT=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\raw')
PREVROOT=Path(r'D:\PanTS_P1_AutoCorrections_v16_nninteractive\complete_run\cases')
CASES=[('PanTS_00005444','stomach','P1','The agent could not confidently trace stomach across views; stopped at 0 prompts.'),('PanTS_00002532','colon','P1','The agent could not confidently trace the colon course through central bowel loops; stopped at 0 prompts.'),('PanTS_00003091','colon','P1','The agent could not confidently trace central connections between plausible flank segments; stopped at 0 prompts.'),('PanTS_00000950','stomach','P1','Candidate contours approached the inferior scan edge; the agent could not confidently identify stomach wall/lumen; stopped at 0 prompts.'),('PanTS_00001826','stomach','P2','Multiple gas-containing structures prevented confident independent tracing of stomach; stopped at 0 prompts.'),('PanTS_00008534','colon','P2','The agent could not confidently distinguish colon from adjacent small bowel near inferior scan edge; stopped at 0 prompts.')]
NAMES={0:'background',1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'postcava',23:'prostate',24:'spleen',25:'stomach',26:'superior_mesenteric_artery',27:'veins',28:'pancreatic_lesion'}

def load(path):
    im=nib.as_closest_canonical(nib.load(str(path)))
    a=np.asanyarray(im.dataobj)
    return im,a

def cc(a):
    lab,n=ndimage.label(a.astype(bool),structure=np.ones((3,3,3),dtype=np.uint8))
    if n==0:return 0,0.0
    cnt=np.bincount(lab.ravel())[1:]
    return int(n),float(cnt.max()/cnt.sum())

def dice(a,b):
    na=int(a.sum());nb=int(b.sum())
    return '' if na+nb==0 else float(2*np.count_nonzero(a&b)/(na+nb))

def overlaps(mask,combined,target_id):
    vals,cnts=np.unique(combined[mask],return_counts=True)
    pairs=[]
    for v,n in zip(vals,cnts):
        if int(v)!=int(target_id): pairs.append((int(v),int(n)))
    pairs.sort(key=lambda z:(-z[1],z[0]))
    return ';'.join(f'{v}:{NAMES.get(v,"unknown") }={n}' for v,n in pairs),sum(n for v,n in pairs)

def edge(a):
    return bool(a[0].any() or a[-1].any() or a[:,0].any() or a[:,-1].any() or a[:,:,0].any() or a[:,:,-1].any())

def bbox(a,aff):
    pts=np.argwhere(a)
    if not len(pts):return ('','')
    lo=pts.min(0);hi=pts.max(0)
    corners=np.array([[x,y,z,1] for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])],float)
    world=(aff@corners.T).T[:,:3]
    return (';'.join(map(str,lo.tolist()))+' .. '+';'.join(map(str,(hi+1).tolist())), ';'.join(f'{x:.3f}' for x in world.min(0))+' .. '+';'.join(f'{x:.3f}' for x in world.max(0)))

rows=[]; geom=[]; summary=[]
for case,organ,priority,decision in CASES:
    cpath=CTROOT/case/'ct.nii.gz'; labpath=LABROOT/case/'segmentations'/f'{organ}.nii.gz'; combpath=LABROOT/case/'combined_labels.nii.gz'; dartpath=DARTROOT/case/f'{organ}.nii.gz'
    prevpath=PREVROOT/f'{case}_{organ}'/'masks'/'nninteractive_refined.nii.gz'
    ci,ct=load(cpath); li,ref=load(labpath); bi,combined=load(combpath); di,dart=load(dartpath)
    vx=float(np.prod(ci.header.get_zooms()[:3]))/1000
    for name,im in [('original',li),('combined',bi),('DartSeg',di)]:
        same=im.shape==ci.shape and np.allclose(im.affine,ci.affine,atol=1e-4,rtol=0)
        geom.append({'case_id':case,'organ':organ,'source':name,'canonical_shape_xyz':list(im.shape),'ct_shape_xyz':list(ci.shape),'same_grid_after_lossless_RAS':bool(same),'max_affine_abs_diff_mm':float(np.max(np.abs(im.affine-ci.affine))) if im.shape==ci.shape else None,'spacing_xyz_mm':list(map(float,im.header.get_zooms()[:3])),'origin_xyz_mm':list(map(float,im.affine[:3,3])),'affine':im.affine.tolist()})
        if not same: raise RuntimeError(f'grid mismatch after RAS canonicalization: {case} {name}')
    masks={'original_panTS':ref>0,'DartSeg_raw':dart>0}
    if prevpath.exists():
        pi,pa=load(prevpath); same=pi.shape==ci.shape and np.allclose(pi.affine,ci.affine,atol=1e-4,rtol=0)
        geom.append({'case_id':case,'organ':organ,'source':'previous_nnInteractive','canonical_shape_xyz':list(pi.shape),'ct_shape_xyz':list(ci.shape),'same_grid_after_lossless_RAS':bool(same),'max_affine_abs_diff_mm':float(np.max(np.abs(pi.affine-ci.affine))) if pi.shape==ci.shape else None,'spacing_xyz_mm':list(map(float,pi.header.get_zooms()[:3])),'origin_xyz_mm':list(map(float,pi.affine[:3,3])),'affine':pi.affine.tolist()})
        if not same: raise RuntimeError(f'grid mismatch after RAS canonicalization: {case} prior NN')
        masks['previous_nnInteractive_v16']=pa>0
    else: pa=None
    tid=25 if organ=='stomach' else 6
    for source,m in masks.items():
        ncomp,largest=cc(m); ov,ovn=overlaps(m,combined,tid); bvox,bmm=bbox(m,ci.affine)
        flags=[]
        if m.sum()==0: flags.append('empty_mask')
        if ncomp>1: flags.append('multiple_26_connected_components')
        if ovn: flags.append('overlap_with_non_target_combined_labels')
        if edge(m): flags.append('touches_CT_volume_edge')
        rows.append({'case_id':case,'organ':organ,'priority':priority,'source':source,'voxels':int(m.sum()),'volume_ml':float(m.sum()*vx),'components_26':ncomp,'largest_component_fraction':largest,'dice_vs_original_label_agreement_only':dice(m,ref>0) if source!='original_panTS' else 1.0,'dice_vs_DartSeg_agreement_only':dice(m,dart>0) if source!='DartSeg_raw' else 1.0,'dice_vs_previous_NN_agreement_only':(dice(m,pa>0) if pa is not None and source!='previous_nnInteractive_v16' else (1.0 if source=='previous_nnInteractive_v16' else '')),'non_target_overlap_voxels_in_combined':ovn,'non_target_label_counts':ov,'touches_CT_edge':edge(m),'voxel_bbox_xyz_exclusive':bvox,'world_bbox_xyz_mm_voxel_centres':bmm,'qc_flags_informational':'|'.join(flags)})
    summary.append({'case_id':case,'organ':organ,'priority':priority,'agent_status':'REVIEW_REQUIRED; no candidate generated','prompt_iterations':0,'decision':decision,'initial_mask_injection_available_in_official_new_object':False,'source_comparison_png':str(ROOT/'inputs'/case/'source_comparison.png'),'candidate_path':'','candidate_grid_validation':'not_applicable_no_output'})

fieldnames=list(rows[0].keys())
with (ROOT/'qc'/'source_mask_metrics.csv').open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=fieldnames);w.writeheader();w.writerows(rows)
with (ROOT/'qc'/'geometry_validation.json').open('w',encoding='utf-8') as f:json.dump(geom,f,indent=2)
with (ROOT/'qc'/'agent_review_status.csv').open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=list(summary[0].keys()));w.writeheader();w.writerows(summary)

report=['# Six-case Codex–nnInteractive pilot','', '## Execution outcome','', 'All six configured cases were opened in the official nnInteractive Agent MCP and inspected visually. The agent stopped before object creation and used 0 prompts for each case because it could not confidently trace the target structure through adjacent CT slices. **No nnInteractive inference, intermediate mask, or final candidate was produced.** Therefore no Codex Agent masks were integrated into BodyMaps. All cases remain REVIEW_REQUIRED.', '', 'The authenticated local nnInteractive server and client were compatible in the prior synthetic-only test. In these real-case sessions, the agent loaded the CT and returned multiplanar views, but the Codex local file-system runtime failed to start. The MCP new_object schema has no initial-mask input; candidates would have been independently prompted, using DART/original overlays as visual context, rather than seeded from the DART mask. The agent did not consider independent prompts sufficiently supported for these cases.', '', '## Geometry','', f'CT, original separate mask, combined labelmap and DART raw candidate were reopened and compared after lossless RAS canonicalization. All {len(geom)} checked grids matched their case CT within affine tolerance 1e-4. Four prior v16 nnInteractive masks also matched their case CT after lossless RAS canonicalization. No resampling was performed. Geometry details are in `qc/geometry_validation.json`.', '', '## Agent review outcomes','']
for s in summary: report.append(f"- **{s['case_id']} / {s['organ']} ({s['priority']}):** {s['decision']} No prompts; no candidate.")
report += ['', '## Existing mask QC comparison','', 'See `qc/source_mask_metrics.csv` for voxel counts, volumes, connected components (26-connectivity), largest-component fraction, pairwise Dice agreement, overlap with non-target labels in the combined map, CT-edge contact and bounding boxes. Dice values measure agreement with the existing original mask only; they do not establish anatomical correctness.', '', '## Visual evidence','', 'Pre-prompt source comparison panels (CT + original cyan + DartSeg orange + prior v16 nnInteractive green where available) are in `inputs/<case_id>/source_comparison.png`. Each MCP session transcript is in `cases/<case_id>_<organ>/agent_session.log`. The agent notes could not be separately saved from within its Codex runtime; the inspected views/actions and stop reasons are preserved in those transcripts and summarized in `qc/agent_review_status.csv`.', '', '## Runtime and GPU','', 'No segmentation inference ran, so model inference runtime and GPU peak memory were not measured. Wall time was spent on geometry review and MCP visualization only.', '', '## Viewer integration','', 'Not implemented. There are no technically valid new candidates to expose, and the source repositories already contain unrelated uncommitted changes. Existing comparison behavior was left untouched. No claim is made that a Codex Agent display mode exists.', '', '## Recommendation','', 'Do not proceed to viewer integration or wider batch processing from this run. The current UI tool API does not accept an initial label, and the visual prompts were not sufficiently supported. A safer next step is a human-selected set of anatomically verified seed points / ROI for each case and a tool/API that explicitly supports a validated initial segmentation, followed by independent expert review. No candidates from this run should be described as corrections.']
(ROOT/'six_case_report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
print('REPORT',ROOT/'six_case_report.md')
print('METRICS_ROWS',len(rows),'GEOMETRY_ROWS',len(geom),'AGENT_CASES',len(summary))
for r in rows: print(r['case_id'],r['organ'],r['source'],r['voxels'],f"{r['volume_ml']:.3f}",r['components_26'],r['non_target_overlap_voxels_in_combined'],r['qc_flags_informational'])
