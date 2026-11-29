from pathlib import Path
import json, csv, math
import numpy as np
import nibabel as nib
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v17_CodexAgent\six_case_run_20261124_01')
CTROOT=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\ct')
LABROOT=Path(r'D:\PanTS_data\labels')
DARTROOT=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\raw')
PREVROOT=Path(r'D:\PanTS_P1_AutoCorrections_v16_nninteractive\complete_run\cases')
TARGETS=[('PanTS_00005444','stomach','P1'),('PanTS_00002532','colon','P1'),('PanTS_00003091','colon','P1'),('PanTS_00000950','stomach','P1'),('PanTS_00001826','stomach','P2'),('PanTS_00008534','colon','P2')]

def can(path):
    img=nib.load(str(path)); img=nib.as_closest_canonical(img)
    arr=np.asanyarray(img.dataobj)
    return img,arr

def view_slice(a,plane,idx):
    if plane=='axial': return a[:,:,idx].T
    if plane=='coronal': return a[:,idx,:].T
    return a[idx,:,:].T

def mid_slice(mask,axis):
    inds=np.flatnonzero(np.any(mask,axis=tuple(i for i in range(3) if i!=axis)))
    return int(inds[len(inds)//2]) if len(inds) else mask.shape[axis]//2

rows=[]; geom=[]
for case,organ,priority in TARGETS:
    cpath=CTROOT/case/'ct.nii.gz'
    lpath=LABROOT/case/'segmentations'/f'{organ}.nii.gz'
    dpath=DARTROOT/case/f'{organ}.nii.gz'
    prevdir=PREVROOT/f'{case}_{organ}'
    prevpath=prevdir/'masks'/'nninteractive_refined.nii.gz'
    paths={'ct':cpath,'original':lpath,'dartseg':dpath}
    if prevpath.exists(): paths['previous_nninteractive']=prevpath
    if not all(p.exists() for p in paths.values()):
        raise FileNotFoundError(f'{case} missing required source: '+repr({k:str(v) for k,v in paths.items() if not v.exists()}))
    ci,ca=can(cpath); vx=float(np.prod(ci.header.get_zooms()[:3]))/1000.0
    arrays={'ct':ca.astype(np.float32)}; imgs={'ct':ci}
    for name,path in paths.items():
        if name=='ct': continue
        im,arr=can(path); imgs[name]=im; arrays[name]=(arr>0).astype(np.uint8)
        shape_ok=im.shape==ci.shape
        affine_delta=float(np.max(np.abs(im.affine-ci.affine))) if im.shape==ci.shape else None
        aligned=bool(shape_ok and np.allclose(im.affine,ci.affine,atol=1e-4,rtol=0))
        # Canonical orientation is lossless axis reindexing only; no interpolation.
        geom.append({'case_id':case,'organ':organ,'source':name,'native_shape':list(nib.load(str(path)).shape),'canonical_shape':list(im.shape),'ct_canonical_shape':list(ci.shape),'affine_max_abs_delta_mm':affine_delta,'aligned_after_RAS_reindex':aligned,'voxel_spacing_mm':list(map(float,ci.header.get_zooms()[:3])),'voxel_volume_ml':vx,'native_affine':nib.load(str(path)).affine.tolist(),'canonical_affine':im.affine.tolist(),'ct_canonical_affine':ci.affine.tolist()})
        if not aligned: raise ValueError(f'{case} {name} does not share the CT physical grid after lossless RAS reorientation; stopping.')
    ct=arrays['ct']; mask=arrays['original']; dart=arrays['dartseg']; prior=arrays.get('previous_nninteractive')
    # display window L40/W400; choose slices through target+candidate occupancy in each plane.
    union=(mask>0)|(dart>0)
    axes={'axial':2,'coronal':1,'sagittal':0}
    slices={p:mid_slice(union,ax) for p,ax in axes.items()}
    case_dir=ROOT/'inputs'/case; case_dir.mkdir(parents=True,exist_ok=True)
    fig,axs=plt.subplots(3,4,figsize=(18,13),constrained_layout=True)
    titles=['CT','Original PanTS','DartSeg raw candidate','Previous nnInteractive']
    for j,t in enumerate(titles): axs[0,j].set_title(t,fontsize=12)
    for r,(plane,axis) in enumerate(axes.items()):
        idx=slices[plane]
        ct2=view_slice(ct,plane,idx)
        lo,hi=-160,240
        for col,name in enumerate(['ct','original','dartseg','previous_nninteractive']):
            ax=axs[r,col]
            im=view_slice(arrays.get(name,np.zeros_like(mask)),plane,idx) if name!='ct' else ct2
            ax.imshow(ct2,cmap='gray',vmin=lo,vmax=hi,origin='lower')
            if name!='ct':
                colors={'original':'cyan','dartseg':'orange','previous_nninteractive':'lime'}
                ax.contour(im>0,levels=[0.5],colors=[colors[name]],linewidths=0.65)
            ax.set_axis_off()
            if col==0: ax.set_ylabel(f'{plane}\nindex {idx}',fontsize=11)
    fig.suptitle(f'{case} | {organ} | {priority} | comparison for visual prompting (RAS canonical; L40/W400)',fontsize=15)
    fig.savefig(case_dir/'source_comparison.png',dpi=150); plt.close(fig)
    counts={k:int(v.sum()) for k,v in arrays.items() if k!='ct'}
    rows.append({'case_id':case,'organ':organ,'priority':priority,'ct_path':str(cpath),'reference_path':str(lpath),'dartseg_path':str(dpath),'previous_nninteractive_path':str(prevpath) if prior is not None else '', 'shape_ras_xyz':'x'.join(map(str,ci.shape)),'spacing_mm_xyz':','.join(f'{v:.6g}' for v in ci.header.get_zooms()[:3]),'voxel_volume_ml':vx,'ras_affine_max_abs_delta':max([g['affine_max_abs_delta_mm'] or 0 for g in geom if g['case_id']==case]),'original_voxels':counts['original'],'dartseg_voxels':counts['dartseg'],'previous_nn_voxels':counts.get('previous_nninteractive',''),'comparison_png':str(case_dir/'source_comparison.png'),'slice_indices_xyz':json.dumps(slices)})
with (ROOT/'inputs'/'geometry_audit.json').open('w',encoding='utf-8') as f: json.dump(geom,f,indent=2)
with (ROOT/'inputs'/'case_inputs.csv').open('w',newline='',encoding='utf-8') as f:
    w=csv.DictWriter(f,fieldnames=rows[0].keys()); w.writeheader();w.writerows(rows)
print('GEOMETRY_ROWS',len(geom),'CASE_ROWS',len(rows))
print('ALL_CANONICAL_CT_MASK_GRIDS_MATCH',all(x['aligned_after_RAS_reindex'] for x in geom))
for r in rows: print(r['case_id'],r['organ'],r['shape_ras_xyz'],r['spacing_mm_xyz'],r['original_voxels'],r['dartseg_voxels'],r['previous_nn_voxels'],r['comparison_png'])
