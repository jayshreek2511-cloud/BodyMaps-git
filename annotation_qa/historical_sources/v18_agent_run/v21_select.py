import csv
from pathlib import Path
import nibabel as nib
import numpy as np

base=Path('D:/PanTS_data/dart_candidate_full_2068_v1/analysis/consolidated_1942')
out=Path('D:/PanTS_P1_AutoCorrections_v21_ExpandedFiveCasePilot')
exclude={f'PanTS_{i:08d}' for i in (5444,2532,3091,950,1826,8534,3360,7350,2628,4170)}
slots=[
 ('P1','stomach','undercoverage',.60),('P1','colon','excess foreground',1.65),
 ('P2','stomach','excess foreground',1.30),('P2','colon','undercoverage',.76),
 ('P3','colon','fragmentation',None)]
rows=list(csv.DictReader((base/'correction_priority_all_1942.csv').open(encoding='utf-8-sig')))
def f(r,k,default=0):
    return float(r[k]) if r.get(k) else default
def rank(r,mode,t):
    ratio=f(r,'volume_ratio_raw')
    if mode=='fragmentation':
        return (-max(0,f(r,'n_components_raw')-f(r,'n_components_label')),abs(1-ratio),r['case_id'])
    return (abs(ratio-t),-f(r,'dice_raw'),r['case_id'])
def eligible(r,mode,t):
    ratio=f(r,'volume_ratio_raw')
    if mode=='fragmentation':
        return f(r,'n_components_raw')>f(r,'n_components_label') and f(r,'n_components_raw')>=2
    return (.25<=ratio<1 if mode=='undercoverage' else 1<ratio<=3)
def inspect(r):
    paths={k:Path(r[k]) for k in ('ct_path','raw_prediction_path','existing_annotation_path')}
    if not all(p.is_file() for p in paths.values()): return None
    a,b,c=[nib.as_closest_canonical(nib.load(str(p))) for p in paths.values()]
    if len(a.shape)!=3 or any(x.shape!=a.shape or not np.allclose(x.affine,a.affine,atol=1e-4,rtol=0) for x in (b,c)):
        return None
    spacing=nib.affines.voxel_sizes(a.affine)
    edges=[]
    for im in (b,c):
        mask=np.asarray(im.dataobj)
        if not np.all((mask==0)|(mask==1)) or not np.any(mask):return None
        counts=[int(np.count_nonzero(np.take(mask,i,axis=axis))) for axis in range(3) for i in (0,-1)]
        edges.append((sum(counts),sum(counts)/int(np.count_nonzero(mask))))
    axial=(a.shape[2]-1)*spacing[2]
    tier=0 if axial>=180 and not any(c for c,_ in edges) else 1 if axial>=140 and max(frac for _,frac in edges)<=.02 else 2
    return dict(ras_shape_xyz=' '.join(map(str,a.shape)),ras_spacing_mm=' '.join(f'{q:.6g}' for q in spacing),
                axial_extent_mm=round(axial,2),raw_edge_voxels=edges[0][0],annotation_edge_voxels=edges[1][0],coverage_tier=tier,
                geometry='lossless RAS orientation; shape and affine match within 1e-4')
selected=[]
for priority,organ,mode,t in slots:
    pool=[r for r in rows if r['priority']==priority and r['organ']==organ and r['case_id'] not in exclude and
          r['DART_status']=='ok' and f(r,'label_ml')>=(20 if organ=='stomach' else 80) and
          f(r,'raw_ml')>=(15 if organ=='stomach' else 45) and
          bool(r['fraction_of_raw_pred_inside_label_lungs']) and f(r,'fraction_of_raw_pred_inside_label_lungs')<=.005 and eligible(r,mode,t)]
    fallback=None
    for i,r in enumerate(sorted(pool,key=lambda r:rank(r,mode,t))[:12],1):
        checks=inspect(r)
        if checks:
            candidate=dict(selection_signal=mode,rank_examined=i,pool_size=len(pool),**r,**checks)
            if fallback is None or checks['coverage_tier']<fallback['coverage_tier']:
                fallback=candidate
            if checks['coverage_tier']==0: break
    if fallback is None:
        raise RuntimeError(f'No eligible case for {priority} {organ} ({mode}), checked {len(pool)}')
    selected.append(fallback)
    exclude.add(fallback['case_id'])
out.mkdir(exist_ok=False)
with (out/'selected_case_manifest.csv').open('x',encoding='utf-8',newline='') as stream:
    writer=csv.DictWriter(stream,fieldnames=list(selected[0]));writer.writeheader();writer.writerows(selected)
report=['# v21 prospective case selection','','Selection used the existing priority table and local file and geometry checks. CT voxel intensities and rendered images were not examined. No refinement outcomes informed selection.','','- Excluded the ten prior cases and prevented repeated IDs across slots. Required successful source prediction, all three source files, finite binary nonempty target masks, and lossless RAS grid agreement.','- Required at least 180 mm of axial coverage and no target mask contact with any acquisition face for either seed or original annotation. This screens edge-dominated candidates but does not establish complete anatomical coverage.','- Required original volumes of at least 20 mL for stomach or 80 mL for colon and raw volumes of at least 15 or 45 mL, respectively. Required the source lung-intersection fraction to be available and at most 0.5%. These are triage gates for this pilot.','- Targeted volume ratios of 0.60, 1.65, 1.30, and 0.76 for the first four slots, ranked by distance to the slot target, then higher source Dice and case ID. The P3 colon slot prioritized excess raw components, then volume ratio nearest one and case ID. These signals suggest possible defects for CT review.','', '| Case | Priority | Organ | Selection signal | Raw-to-annotation volume ratio | Raw vs. annotation components | Axial extent (mm) |', '|---|---|---|---|---:|---:|---:|']
report[6]='- Checked at most 12 ranked records per slot. Preferred at least 180 mm axial coverage and no face contact for either target mask (tier 0). If the shortlist had no such case, preferred at least 140 mm and summed face contact at most 2% for both masks (tier 1), then considered other verified grids (tier 2). Coverage and mask-edge measurements are recorded in the manifest.'
for r in selected:
    report.append(f"| {r['case_id']} | {r['priority']} | {r['organ']} | {r['selection_signal']} | {f(r,'volume_ratio_raw'):.3f} | {r['n_components_raw']} vs. {r['n_components_label']} | {r['axial_extent_mm']} |")
    print(r['case_id'],r['priority'],r['organ'],r['selection_signal'],r['rank_examined'],flush=True)
report+=['','Status at selection: real CT review and refinement pending confirmation of case-specific dataset and supervisor authorization.']
(out/'selection_reasoning.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
