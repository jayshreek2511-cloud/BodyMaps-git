import json
from pathlib import Path
import nibabel as nib
import numpy as np
from v19_audit import canon,mask,describe,dice,bbox,draw_2d,draw_3d

work=Path('.v18-synthetic-mcp-run/followup_01826')
out=Path('D:/PanTS_P1_AutoCorrections_PanTS_00001826_StomachFollowup')
ct_path='D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00001826/ct.nii.gz'
prior=Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation/P2_REVIEW_REQUIRED/PanTS_00001826_stomach_REVIEW_REQUIRED')
ann=Path('D:/PanTS_data/labels/PanTS_00001826/segmentations/stomach.nii.gz')
paths={'original':ann,'raw_dartseg':prior/'initial_dartseg.nii.gz','current_v18':prior/'final_REVIEW_REQUIRED.nii.gz','unrestricted':work/'unrestricted/ct_instances.nii.gz','roi':work/'roi.nii.gz'}
ct=canon(ct_path); native=nib.load(ct_path)
m={k:mask(path,ct)[0] for k,path in paths.items()}
base,trial,roi=m['current_v18'],m['unrestricted'],m.pop('roi')
m['constrained']=np.where(roi,trial,base)
assert np.array_equal(m['constrained'][~roi],base[~roi])
assert np.array_equal(m['constrained'][roi],trial[roi])
b=bbox(roi)
padded=tuple(slice(max(0,t.start-1),min(n,t.stop+1)) for t,n in zip(b,roi.shape))
q,e,f=roi[padded],base[padded],m['constrained'][padded]
seams=[]
for axis in range(3):
    l=[slice(None)]*3;r=l.copy();l[axis]=slice(None,-1);r[axis]=slice(1,None)
    l,r=tuple(l),tuple(r)
    face=q[l]^q[r];pre=e[l]^e[r];after=f[l]^f[r]
    seams.append(dict(ras_axis=axis,new_transition_edges=int((face&after&~pre).sum()),removed_transition_edges=int((face&pre&~after).sum())))
voxel_ml=abs(np.linalg.det(ct.affine[:3,:3]))/1000
def signs(x,area):
    return dict(added=int((x&~base&area).sum()),removed=int((base&~x&area).sum()))
qc={}
for k,x in m.items():
    d=describe(x,voxel_ml)
    d.update(dice_vs_original=dice(int((x&m['original']).sum()),d['voxels'],int(m['original'].sum())),
        inside_roi=signs(x,roi),outside_roi=signs(x,~roi),non_target={},dice_vs_v18=dice(int((x&base).sum()),d['voxels'],int(base.sum())))
    qc[k]=d
excluded={}
boxes={k:bbox(x) for k,x in m.items()}
for file in sorted(ann.parent.glob('*.nii.gz')):
    if file==ann:continue
    try: label,_=mask(file,ct)
    except (ValueError,OSError) as exc:excluded[file.name]=str(exc);continue
    for k,x in m.items():
        b2=boxes[k];qc[k]['non_target'][file.name.removesuffix('.nii.gz')]=int((x[b2]&label[b2]).sum())
out.mkdir(exist_ok=False)
import shutil
for key,path in paths.items():shutil.copy2(path,out/f'{key}_REVIEW_REQUIRED.nii.gz')
nib.save(nib.Nifti1Image(m['constrained'].astype(np.uint8),ct.affine),str(out/'constrained_REVIEW_REQUIRED.nii.gz'))
plan=json.loads((work/'plan.json').read_text())
plan['prompt_client_wall_seconds']=1.268
(out/'prompt_history.json').write_text(json.dumps(plan,indent=2),encoding='utf-8')
(out/'qc_metrics.json').write_text(json.dumps(dict(status='REVIEW_REQUIRED',stages=qc,seam=seams,constrained_outside_equal=True,excluded_labels=excluded),indent=2),encoding='utf-8')
selected=[('Original PanTS',m['original'],'#eac655'),('Current v18',base,'#eac655'),('Unrestricted trial',trial,'#eac655'),('ROI-clipped trial',m['constrained'],'#eac655')]
spacing=tuple(nib.affines.voxel_sizes(ct.affine))
ct_data=np.asanyarray(ct.dataobj)
limits=tuple(slice(max(0,s.start-40),min(n,s.stop+40)) for s,n in zip(b,ct.shape))
overall=tuple(slice(max(0,min(bbox(x)[i].start for _,x,_ in selected)-12),min(ct.shape[i],max(bbox(x)[i].stop for _,x,_ in selected)+12)) for i in range(3))
def point(zyx):return np.rint(nib.affines.apply_affine(np.linalg.inv(ct.affine),nib.affines.apply_affine(native.affine,zyx[::-1]))).astype(int)
draw_2d(out/'focused_2d.png',selected+[('Editable ROI',roi,'#45c9fa')],point([62,215,315]),limits,ct_data,spacing,'01826 tip comparison | REVIEW_REQUIRED')
draw_2d(out/'roi_lower_face_2d.png',selected+[('Editable ROI',roi,'#45c9fa')],point([55,215,315]),limits,ct_data,spacing,'01826 ROI seam comparison | REVIEW_REQUIRED')
draw_2d(out/'junction_2d.png',selected,point([48,218,326]),overall,ct_data,spacing,'01826 distal continuity | REVIEW_REQUIRED')
draw_3d(out/'comparison_3d.png',selected,overall,spacing,'01826 stomach | REVIEW_REQUIRED')
print(json.dumps({k:{n:v for n,v in d.items() if n not in ('non_target',)} for k,d in qc.items()}),flush=True)
print('seam',seams,flush=True)
