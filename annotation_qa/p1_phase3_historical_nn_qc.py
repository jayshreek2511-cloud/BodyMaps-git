"""Evaluate already-saved v4 nnInteractive masks without running inference."""
from __future__ import annotations
import csv,json
from pathlib import Path
import nibabel as nib
import numpy as np
from scipy import ndimage
from p1_phase3_analysis import V4,V6,DEFAULT_OUT,PILOT,load_ras,grids_match,physical_points,sha256
from p1_qc_common import overlap_by_label
from p1_stomach_qc import evaluate_stomach
from p1_colon_qc import evaluate_colon
from p1_phase2_qc import _stage0_check


def _write_new(path,rows,fields):
    with Path(path).open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows)


def summarize(mask,affine,spacing,combined,organ):
    mask=np.asarray(mask,bool); n=int(mask.sum())
    if n==0:
        lo=hi=center=[]; bbox=[]; centroid=[]; ncomp=0; sizes=[]; occupied=[]; surface=0.0
    else:
        coords=np.argwhere(mask); lo=coords.min(0); hi=coords.max(0); center=coords.mean(0)
        corners=np.array([[x,y,z] for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])])
        mm=physical_points(affine,corners)
        bbox=(mm.max(0)-mm.min(0)).tolist(); centroid=physical_points(affine,center.reshape(1,3))[0].tolist()
        labels,ncomp=ndimage.label(mask,structure=ndimage.generate_binary_structure(3,3))
        sizes=sorted(map(int,np.bincount(labels.ravel())[1:]),reverse=True)
        occupied=np.flatnonzero(mask.sum(axis=(0,1)))
        boundary=mask & ~ndimage.binary_erosion(mask,structure=ndimage.generate_binary_structure(3,1),border_value=0)
        surface=float(boundary.sum()/n)
    projection=mask.sum(axis=(0,1)); occupied_count=int(np.count_nonzero(projection))
    occ=np.flatnonzero(projection); gaps=np.diff(occ)-1
    return {'voxels':n,'volume_ml':n*float(np.prod(spacing))/1000,'bbox_size_mm':bbox,'centroid_ras_mm':centroid,
      'n_components_26':int(ncomp),'component_sizes_vox':sizes,'occupied_z_slices':occupied_count,
      'z_extent_fraction':occupied_count/mask.shape[2] if mask.shape[2] else 0,
      'longest_empty_z_run':int(gaps.max()) if len(gaps) else 0,'surface_voxel_fraction':surface,
      'neighbor_overlap_by_label':overlap_by_label(mask,combined,6 if organ=='colon' else 25)}


def run(out=DEFAULT_OUT):
    out=Path(out); target=out/'historical_nninteractive_qc'; visuals=out/'visuals'
    if not out.is_dir() or not visuals.is_dir(): raise FileNotFoundError(f'Expected completed Phase 3 output root: {out}')
    if target.exists():
        if any(target.iterdir()): raise FileExistsError(f'Refusing to overwrite: {target}')
        target.rmdir()
    target.mkdir()
    rows=[]; geometry=[]; report=['Historical nnInteractive mask QC (no inference run)','These are v4 masks; this report is not a fresh anatomically prompted refinement.',
      'Prior prompt rule: positive at the DART-clean-mask distance-transform maximum; negative at the nearest exterior 5-10 mm shell, with >2 mm face margin.',
      'Baseline ON injected the DART-clean mask; OFF used an empty initial buffer. Prompt coordinates were algorithmically mask-derived and not independently anatomically validated.',
      'No human or clinical ground truth was used; Dice is agreement with the original annotation.']
    for case_id,organ in PILOT:
        m=next(r for r in csv.DictReader((V6/'pilot_metrics.csv').open(encoding='utf-8-sig',newline='')) if r['case_id']==case_id and r['organ']==organ)
        paths={'ct':Path(m['ct_path']),'reference':Path(m['reference_mask_path']),'combined':Path(m['combined_labels_path']),
          'dart_raw':V6/'predictions'/'raw'/case_id/f'{organ}.nii.gz','dart_clean':V6/'predictions'/'clean'/case_id/f'{organ}.nii.gz',
          'nn_baseline_on':V4/'nninteractive'/case_id/organ/'baseline_on.nii.gz','nn_baseline_off':V4/'nninteractive'/case_id/organ/'baseline_off.nii.gz'}
        imgs={}; arrays={}
        for key,path in paths.items(): imgs[key],arrays[key]=load_ras(path)
        ctimg=imgs['ct']; aff=np.asarray(ctimg.affine); spacing=tuple(float(x) for x in ctimg.header.get_zooms()[:3]); ct=arrays['ct']; ref=arrays['reference']>0; combined=arrays['combined']
        mismatches=[k for k,img in imgs.items() if not grids_match(ctimg,img)]
        for key,img in imgs.items():
            geometry.append({'case_id':case_id,'organ':organ,'file_role':key,'path':str(paths[key]),
              'shape':json.dumps(list(img.shape[:3])),'affine':json.dumps(np.asarray(img.affine).tolist()),
              'axcodes':json.dumps(nib.aff2axcodes(img.affine)),'spacing_mm':json.dumps([float(v) for v in img.header.get_zooms()[:3]]),
              'origin_ras_numeric':json.dumps(img.affine[:3,3].tolist()),'spatial_unit':img.header.get_xyzt_units()[0],
              'grid_matches_ct':grids_match(ctimg,img)})
        if mismatches: raise ValueError(f'Grid mismatch for {case_id}/{organ}: {mismatches}')
        variants=[('original',ref),('dart_raw',arrays['dart_raw']>0),('dart_clean',arrays['dart_clean']>0),
                  ('nn_baseline_on',arrays['nn_baseline_on']>0),('nn_baseline_off',arrays['nn_baseline_off']>0)]
        eval_fn=evaluate_colon if organ=='colon' else evaluate_stomach
        for name,mask in variants:
            img=imgs['reference'] if name=='original' else imgs[name]; source=np.asanyarray(img.dataobj)
            binary=mask
            stats=summarize(binary,aff,spacing,combined,organ)
            qc=eval_fn(binary,spacing,aff,combined)
            _,tech=_stage0_check(binary,organ,combined,spacing)
            dice='' if name=='original' else (2*np.count_nonzero(binary&ref)/(binary.sum()+ref.sum()) if binary.any() and ref.any() else '')
            rows.append({'case_id':case_id,'organ':organ,'candidate_id':name,'grid_valid':True,
              'binary_uint8':bool(source.dtype==np.uint8 and np.isin(source,(0,1)).all()),
              'voxels':stats['voxels'],'volume_ml':stats['volume_ml'],'bbox_size_mm':json.dumps(stats['bbox_size_mm']),
              'centroid_ras_mm':json.dumps(stats['centroid_ras_mm']),'n_components_26':stats['n_components_26'],
              'component_sizes_vox':json.dumps(stats['component_sizes_vox']),'occupied_z_slices':stats['occupied_z_slices'],
              'z_extent_fraction':stats['z_extent_fraction'],'longest_empty_z_run':stats['longest_empty_z_run'],
              'surface_voxel_fraction':stats['surface_voxel_fraction'],'neighbor_overlap_by_label':json.dumps(stats['neighbor_overlap_by_label'],sort_keys=True),
              'stage0_technical_error':tech,'dice_vs_original':dice,
              'candidate_status':'REVIEW','status_reason':'Historical candidate; no anatomy-validated prompt or ground-truth review; expert comparison required.'})
        # Same three CT slices across every candidate; choose each slice from their union extent.
        masks=[m for _,m in variants]; union=np.logical_or.reduce(masks)
        axes=[('axial',2),('coronal',1),('sagittal',0)]
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig,axs=plt.subplots(3,5,figsize=(22,13))
        colors={'original':'#ff9f1c','dart_raw':'#20d07a','dart_clean':'#19a7ce','nn_baseline_on':'#bb74ff','nn_baseline_off':'#ff4b69'}
        for ri,(plane,axis) in enumerate(axes):
            counts=union.sum(axis=tuple(i for i in range(3) if i!=axis)); idx=int(np.argmax(counts)) if counts.max() else 0
            coord=[ct.shape[0]//2,ct.shape[1]//2,ct.shape[2]//2]; coord[axis]=idx
            pos=(aff@np.array([*coord,1.0]))[:3][axis]
            for ci,(name,mask) in enumerate(variants):
                if axis==2: c=np.rot90(ct[:,:,idx]); s=np.rot90(mask[:,:,idx])
                elif axis==1: c=np.rot90(ct[:,idx,:]); s=np.rot90(mask[:,idx,:])
                else: c=np.rot90(ct[idx,:,:]); s=np.rot90(mask[idx,:,:])
                ax=axs[ri,ci]; ax.imshow(c,cmap='gray',vmin=-160,vmax=240)
                if s.any(): ax.contour(s.astype(float),levels=[.5],colors=[colors[name]],linewidths=.8)
                if ri==0: ax.set_title(name.replace('_',' '))
                if ci==0: ax.set_ylabel(f'{plane.title()}\nindex {idx}\n{pos:.1f} mm')
                ax.axis('off')
        fig.suptitle(f'{case_id} {organ} | identical CT slices and RAS orientation | historical candidates')
        fig.tight_layout(); image_path=visuals/f'{case_id}_{organ}_five_candidate_comparison.png'
        if image_path.exists(): raise FileExistsError(image_path)
        fig.savefig(image_path,dpi=160); plt.close(fig)
        report.append(f'{case_id} {organ}: all 5 variants and CT matched after RAS canonicalization. Historical NN ON/OFF masks are QC-measured but not newly inferred.')
    _write_new(target/'historical_nn_candidate_qc.csv',rows,list(rows[0].keys()))
    _write_new(target/'candidate_geometry.csv',geometry,list(geometry[0].keys()))
    (target/'historical_nn_review_notes.txt').write_text('\n'.join(report)+'\n',encoding='utf-8')
    print(f'Wrote historical NN QC for {len(PILOT)} pairs; {len(rows)} candidates; no inference performed.')

if __name__=='__main__': run()
