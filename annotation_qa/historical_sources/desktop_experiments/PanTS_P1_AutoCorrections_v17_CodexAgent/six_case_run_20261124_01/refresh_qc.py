from pathlib import Path
import csv,json
import numpy as np, nibabel as nib
from scipy import ndimage
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v17_CodexAgent\six_case_run_20261124_01')
CTROOT=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\ct'); LABROOT=Path(r'D:\PanTS_data\labels'); CURRENT=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\raw'); PREV=Path(r'D:\PanTS_P1_AutoCorrections_v16_nninteractive\complete_run\cases')
CASES=[('PanTS_00005444','stomach','P1','Agent could not confidently trace stomach across CT views; 0 prompts.'),('PanTS_00002532','colon','P1','Agent could not confidently trace colon continuity through central bowel loops; 0 prompts.'),('PanTS_00003091','colon','P1','Agent could not confidently trace central connections between plausible flank segments; 0 prompts.'),('PanTS_00000950','stomach','P1','Agent could not confidently identify stomach; contours reached the inferior scan edge; 0 prompts.'),('PanTS_00001826','stomach','P2','Adjacent gas-containing structures prevented confident stomach tracing; 0 prompts.'),('PanTS_00008534','colon','P2','Agent could not confidently distinguish colon from adjacent small bowel near scan edge; 0 prompts.')]
NAMES={0:'background',1:'adrenal_gland_left',2:'adrenal_gland_right',3:'aorta',4:'bladder',5:'celiac_artery',6:'colon',7:'common_bile_duct',8:'duodenum',9:'femur_left',10:'femur_right',11:'gall_bladder',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',18:'pancreas_body',19:'pancreas_head',20:'pancreas_tail',21:'pancreatic_duct',22:'postcava',23:'prostate',24:'spleen',25:'stomach',26:'superior_mesenteric_artery',27:'veins',28:'pancreatic_lesion'}
def load(p):
 im=nib.as_closest_canonical(nib.load(str(p))); return im,np.asanyarray(im.dataobj)
def comps(m):
 l,n=ndimage.label(m.astype(bool),structure=np.ones((3,3,3),np.uint8)); c=np.bincount(l.ravel())[1:] if n else np.array([]); return int(n),float(c.max()/c.sum()) if c.size else 0.0
def dsc(a,b):
 na=int(a.sum());nb=int(b.sum());return '' if na+nb==0 else float(2*np.count_nonzero(a&b)/(na+nb))
def overlap(m,co,tid):
 v,c=np.unique(co[m],return_counts=True); pp=[(int(x),int(y)) for x,y in zip(v,c) if int(x) not in (0,tid)]; pp.sort(key=lambda z:(-z[1],z[0])); return ';'.join(f'{x}:{NAMES.get(x,"unknown")}={y}' for x,y in pp),sum(y for x,y in pp)
def edge(m):return bool(m[0].any() or m[-1].any() or m[:,0].any() or m[:,-1].any() or m[:,:,0].any() or m[:,:,-1].any())
def slicem(a,p,i):
 if p=='axial': return a[:,:,i].T
 if p=='coronal': return a[:,i,:].T
 if p=='sagittal': return a[i,:,:].T
 raise ValueError(p)
def mid(m,axis):
 q=np.flatnonzero(np.any(m,axis=tuple(i for i in range(3) if i!=axis)));return int(q[len(q)//2]) if q.size else m.shape[axis]//2
rows=[];geo=[];review=[]
for case,organ,priority,reason in CASES:
 ctpath=CTROOT/case/'ct.nii.gz'; origpath=LABROOT/case/'segmentations'/f'{organ}.nii.gz'; combpath=LABROOT/case/'combined_labels.nii.gz'; curpath=CURRENT/case/f'{organ}.nii.gz'; pdir=PREV/f'{case}_{organ}'; priorpath=pdir/'masks'/'nninteractive_refined.nii.gz'; seedpath=pdir/'masks'/'dartseg_candidate.nii.gz'
 ci,ct=load(ctpath); oi,origarr=load(origpath); coI,co=load(combpath); cuI,cu=load(curpath); spacing=ci.header.get_zooms()[:3]; vml=float(np.prod(spacing))/1000
 for label,im in [('original',oi),('combined',coI),('current_DART',cuI)]:
  ok=im.shape==ci.shape and np.allclose(im.affine,ci.affine,atol=1e-4,rtol=0); geo.append({'case_id':case,'organ':organ,'source':label,'shape_ras_xyz':list(im.shape),'ct_shape_ras_xyz':list(ci.shape),'same_grid_after_RAS':bool(ok),'affine_max_abs_diff_mm':float(np.max(np.abs(im.affine-ci.affine))) if im.shape==ci.shape else None,'spacing_xyz_mm':list(map(float,im.header.get_zooms()[:3])),'affine_ras':im.affine.tolist()});
  if not ok:raise RuntimeError(f'{case} {label} grid mismatch')
 m_orig=origarr>0; m_cur=cu>0; masks={'original_panTS':m_orig,'DartSeg_current_full_2068':m_cur}
 seed=None; prior=None
 if seedpath.exists():
  si,sa=load(seedpath);same=si.shape==ci.shape and np.allclose(si.affine,ci.affine,atol=1e-4,rtol=0);geo.append({'case_id':case,'organ':organ,'source':'DartSeg_v16_refinement_seed','shape_ras_xyz':list(si.shape),'ct_shape_ras_xyz':list(ci.shape),'same_grid_after_RAS':bool(same),'affine_max_abs_diff_mm':float(np.max(np.abs(si.affine-ci.affine))) if si.shape==ci.shape else None,'spacing_xyz_mm':list(map(float,si.header.get_zooms()[:3])),'affine_ras':si.affine.tolist()});
  if not same:raise RuntimeError(f'{case} v16 seed grid mismatch')
  seed=sa>0;masks['DartSeg_v16_seed']=seed
 if priorpath.exists():
  pi,pa=load(priorpath);same=pi.shape==ci.shape and np.allclose(pi.affine,ci.affine,atol=1e-4,rtol=0);geo.append({'case_id':case,'organ':organ,'source':'previous_nnInteractive_v16','shape_ras_xyz':list(pi.shape),'ct_shape_ras_xyz':list(ci.shape),'same_grid_after_RAS':bool(same),'affine_max_abs_diff_mm':float(np.max(np.abs(pi.affine-ci.affine))) if pi.shape==ci.shape else None,'spacing_xyz_mm':list(map(float,pi.header.get_zooms()[:3])),'affine_ras':pi.affine.tolist()});
  if not same:raise RuntimeError(f'{case} previous NN grid mismatch')
  prior=pa>0;masks['previous_nnInteractive_v16']=prior
 tid=25 if organ=='stomach' else 6
 for name,m in masks.items():
  n,largest=comps(m); ov,ovn=overlap(m,co,tid); flags=[]
  if not m.any():flags.append('empty')
  if n>1:flags.append('multiple_26_components')
  if ovn:flags.append('overlap_with_non_target_combined_labels')
  if edge(m):flags.append('touches_CT_edge')
  row={'case_id':case,'organ':organ,'priority':priority,'source':name,'voxels':int(m.sum()),'volume_ml':float(m.sum()*vml),'components_26':n,'largest_component_fraction':largest,'dice_vs_original_agreement_only':dsc(m,m_orig),'dice_vs_current_DART_agreement_only':dsc(m,m_cur),'dice_vs_v16_seed_agreement_only':dsc(m,seed) if seed is not None else '','dice_vs_previous_nn_v16_agreement_only':dsc(m,prior) if prior is not None else '','overlap_non_target_combined_voxels':ovn,'overlap_non_target_label_counts':ov,'touches_CT_edge':edge(m),'qc_flags_informational':'|'.join(flags)}; rows.append(row)
 # Correct lineage comparison panel: CT, original, historical exact seed when available, current full-run DART, previous NN.
 panel_masks={'original_panTS':m_orig,'DartSeg_v16_seed':seed,'DartSeg_full_2068':m_cur,'previous_nnInteractive_v16':prior}
 axes={'axial':2,'coronal':1,'sagittal':0}; union=np.zeros_like(m_orig)
 for mm in panel_masks.values():
  if mm is not None:union|=mm
 indices={p:mid(union,a) for p,a in axes.items()}
 fig,axs=plt.subplots(3,5,figsize=(22,13),constrained_layout=True); titles=['CT','Original PanTS','DartSeg v16 seed','DartSeg full 2068','Previous nnInteractive v16']
 for j,t in enumerate(titles):axs[0,j].set_title(t,fontsize=11)
 cols={'original_panTS':'cyan','DartSeg_v16_seed':'gold','DartSeg_full_2068':'orange','previous_nnInteractive_v16':'lime'}
 for r,(plane,axis) in enumerate(axes.items()):
  idx=indices[plane]; back=slicem(ct,plane,idx)
  for j,name in enumerate(['CT']+list(panel_masks)):
   ax=axs[r,j];ax.imshow(back,cmap='gray',vmin=-160,vmax=240,origin='lower')
   mm=panel_masks.get(name) if name!='CT' else None
   if mm is not None:
    sl=slicem(mm,plane,idx)
    if sl.any():ax.contour(sl,levels=[.5],colors=[cols[name]],linewidths=.7)
   ax.set_axis_off()
   if j==0:ax.set_ylabel(f'{plane}\nRAS index {idx}',fontsize=10)
 fig.suptitle(f'{case} | {organ} | {priority} | WL40/WW400 | contours are comparisons, not truth',fontsize=14)
 fig.savefig(ROOT/'inputs'/case/'lineage_comparison.png',dpi=150);plt.close(fig)
 review.append({'case_id':case,'organ':organ,'priority':priority,'status':'REVIEW_REQUIRED; no new candidate','prompt_iterations':0,'agent_stop_reason':reason,'new_object_initial_mask_parameter':False,'candidate_nifti':'','comparison_image':str(ROOT/'inputs'/case/'lineage_comparison.png')})
with (ROOT/'qc'/'source_mask_metrics.csv').open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
(ROOT/'qc'/'geometry_validation.json').write_text(json.dumps(geo,indent=2),encoding='utf-8')
with (ROOT/'qc'/'agent_review_status.csv').open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=list(review[0]));w.writeheader();w.writerows(review)
report=['# Six-case Codex–nnInteractive pilot: final report','', '## Outcome','', 'All six configured cases were opened in the official nnInteractive Agent MCP and reviewed with orthogonal CT views. The agent stopped before creating an object and applied **zero prompts in every case** because it could not confidently trace the target anatomy across adjacent slices. **No nnInteractive inference, intermediate mask, or final candidate was produced.** All cases remain REVIEW_REQUIRED. BodyMaps was not changed because there were no new candidates to integrate.', '', '## Agent tool and seed support','', 'The local service/model and agent client had passed the earlier synthetic-only integration test. The official MCP `new_object` schema accepts a name and optional extent but no initial-mask argument; thus it cannot inject the existing DART mask through that tool. Server capability metadata previously reported initial-label support at the lower-level API, but it is not exposed by the official MCP operation used here. This integration cannot be described as DART-seeded refinement. The MCP did load the real CTs and render views. The local Codex filesystem runtime failed to start during the sessions, preventing the Agent from saving notes/action-history files; the full session transcripts are preserved in each case folder.', '', '## P1/P2 review decisions','']
for r in review:report.append(f"- **{r['case_id']} / {r['organ']} ({r['priority']}):** {r['agent_stop_reason']}")
report += ['', '## Geometry verification','', f'All {len(geo)} checked source grids (original separate masks, combined labels, both DART sources where present, and prior nnInteractive masks) matched the corresponding CT after lossless RAS canonicalization within affine tolerance 1e-4. Reorientation used axis reindexing only; no interpolation/resampling occurred. See `qc/geometry_validation.json`.', '', '## Existing mask QC','', 'See `qc/source_mask_metrics.csv` for volume, 26-connected components, largest-component fraction, pairwise Dice agreement, combined-label overlap, and CT-edge contact. These are technical descriptors. Dice is agreement with an annotation, not a correctness score. Overlap and edge-touch flags are not themselves proof of a segmentation error.', '', '### DART source lineage','', 'For the four P1 cases, previous v16 run provenance contains the exact DartSeg seed copies. The current full-cohort DART files are not identical to the v16 seed in the first three cases (different binary arrays after RAS canonicalization), while case 950 arrays are identical. The corrected `lineage_comparison.png` panels show both sources separately. Prior v16 nnInteractive outputs were generated from the v16 seed copies, not necessarily the newer full-cohort masks.', '', '## Images and logs','', 'Each case has `inputs/<case_id>/source_comparison.png` (the panel attached to its Agent session) and `inputs/<case_id>/lineage_comparison.png` (corrected side-by-side lineage panel). The agent session logs and tool call transcripts are under `cases/<case_id>_<organ>/agent_session.log`.', '', '## Runtime / GPU','', 'No segmentation inference ran. Model inference runtime and peak GPU memory are therefore not applicable / not measured. MCP visual inspection sessions did not create masks.', '', '## Viewer integration','', 'Not performed: there are no Codex Agent candidates to display. Both BodyMaps checkouts had pre-existing uncommitted changes in the relevant viewer/backend areas; those changes were preserved and no code was edited. Existing Original/DartSeg/nnInteractive URLs can still be opened locally, but a Codex Agent mode and its functionality are not available or browser-verified.', '', '## Limitation and next step','', 'The current official MCP interface cannot accept a full initial mask, and the model did not find adequate independent visual prompt locations in these six scans. Do not continue with automatic prompts or claim a refined result from this run. A human reviewer should define anatomically verified ROIs/seed locations or the integration must expose a validated initial-label channel; then a separate supervised pilot can be reconsidered.']
(ROOT/'six_case_report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
print('REPORT',ROOT/'six_case_report.md');print('METRIC_ROWS',len(rows),'GRID_RECORDS',len(geo),'CASES',len(review));
for r in rows:print(r['case_id'],r['organ'],r['source'],r['voxels'],round(r['volume_ml'],3),r['components_26'],r['overlap_non_target_combined_voxels'],r['qc_flags_informational'])



