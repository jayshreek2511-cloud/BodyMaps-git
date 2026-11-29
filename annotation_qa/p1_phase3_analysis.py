"""Read-only-data Phase 3 analysis for the fixed P1 pilot; outputs are isolated under v7."""
from __future__ import annotations
import argparse, csv, hashlib, json, sys
from pathlib import Path
import nibabel as nib
import numpy as np
from scipy import ndimage

QA_DIR=Path(__file__).resolve().parent
if str(QA_DIR) not in sys.path: sys.path.insert(0,str(QA_DIR))
import p1_auto_correction as p1

V6=Path(r"D:\PanTS_P1_AutoCorrections_v6")
V4=Path(r"D:\PanTS_P1_AutoCorrections_v4")
OLD2K=Path(r"D:\PanTS_data\dart_candidate_full_2068_v1")
DEFAULT_OUT=Path(r"D:\PanTS_P1_AutoCorrections_v7")
PILOT=(('PanTS_00005444','stomach'),('PanTS_00002532','colon'),('PanTS_00003091','colon'))
NAMES={4:'bladder',6:'colon',8:'duodenum',12:'kidney_left',13:'kidney_right',14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',24:'spleen',25:'stomach'}
COLORS={8:'#ffd43b',15:'#00e5ff',16:'#ff3df2',25:'#b388ff'}


def sha256(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(4*1024*1024),b''): h.update(block)
    return h.hexdigest()


def load_ras(path):
    img=nib.as_closest_canonical(nib.load(str(path)))
    arr=np.asanyarray(img.dataobj)
    if arr.ndim!=3: raise ValueError(f'Expected 3D NIfTI: {path}; shape={arr.shape}')
    return img,arr


def grids_match(a,b,tol=1e-4):
    return tuple(a.shape[:3])==tuple(b.shape[:3]) and np.allclose(a.affine,b.affine,atol=tol,rtol=0)


def physical_points(affine,ijk):
    return (np.c_[np.asarray(ijk,float),np.ones(len(ijk))]@np.asarray(affine).T)[:,:3]


def overlap_records(case_id,organ,raw,combined,affine,voxel_ml):
    own=p1.PUBLISHED_IDS[organ]
    conflict=raw & (combined!=0) & (combined!=own)
    labelmap=np.where(conflict,combined,0).astype(np.uint8)
    records=[]
    for label_id in np.unique(labelmap):
        if not label_id: continue
        region=labelmap==label_id
        coords=np.argwhere(region)
        lo=coords.min(0); hi=coords.max(0); centroid=coords.mean(0)
        mm=physical_points(affine,np.array([[x,y,z] for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])]))
        comp,n=ndimage.label(region,structure=ndimage.generate_binary_structure(3,3))
        sizes=np.bincount(comp.ravel())[1:]
        records.append({
            'case_id':case_id,'organ':organ,'label_id':int(label_id),'label_name':NAMES.get(int(label_id),'other'),
            'overlap_voxels':int(region.sum()),'overlap_ml':float(region.sum()*voxel_ml),
            'fraction_of_raw_prediction':float(region.sum()/raw.sum()) if raw.any() else 0.0,
            'component_count_26':int(n),'component_sizes_vox':json.dumps(sorted(map(int,sizes),reverse=True)),
            'bbox_min_ijk':json.dumps(lo.tolist()),'bbox_max_ijk':json.dumps(hi.tolist()),
            'bbox_min_ras_mm':json.dumps(mm.min(0).tolist()),'bbox_max_ras_mm':json.dumps(mm.max(0).tolist()),
            'centroid_ras_mm':json.dumps(physical_points(affine,centroid.reshape(1,3))[0].tolist())})
    return labelmap,records


def _plane_arrays(ct,raw,ref,conf,plane,index):
    if plane=='axial': slices=(ct[:,:,index],raw[:,:,index],ref[:,:,index],conf[:,:,index])
    elif plane=='coronal': slices=(ct[:,index,:],raw[:,index,:],ref[:,index,:],conf[:,index,:])
    else: slices=(ct[index,:,:],raw[index,:,:],ref[index,:,:],conf[index,:,:])
    return tuple(np.rot90(x) for x in slices)


def render_conflict_png(path,ct,raw,ref,conf,affine,spacing,case_id):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    planes=(('axial',2),('coronal',1),('sagittal',0))
    fig,axes=plt.subplots(1,3,figsize=(18,7))
    id_colors={i:c for i,c in COLORS.items() if np.any(conf==i)}
    for ax,(plane,axis) in zip(axes,planes):
        projection=np.sum(conf!=0,axis=tuple(i for i in range(3) if i!=axis))
        idx=int(np.argmax(projection)) if projection.size else 0
        c,r,original,labels=_plane_arrays(ct,raw,ref,conf,plane,idx)
        ax.imshow(c,cmap='gray',vmin=-160,vmax=240,origin='upper')
        if r.any(): ax.contourf(r.astype(float),levels=[.5,1.5],colors=['#21d07a'],alpha=.20)
        if original.any(): ax.contour(original.astype(float),levels=[.5],colors=['#ff9f1c'],linewidths=.9)
        present=sorted(int(x) for x in np.unique(labels) if x)
        for label_id in present:
            ax.contour((labels==label_id).astype(float),levels=[.5],colors=[COLORS.get(label_id,'#ffffff')],linewidths=1.1)
        ijk=[ct.shape[0]//2,ct.shape[1]//2,ct.shape[2]//2]; ijk[axis]=idx
        ras=(np.asarray(affine)@np.array([*ijk,1.0]))[:3]
        ax.set_title(f'{plane.title()} | RAS voxel {idx} | pos {ras[axis]:.1f} mm')
        ax.set_axis_off()
    from matplotlib.lines import Line2D
    handles=[Line2D([0],[0],color='#21d07a',lw=6,label='DART raw colon'),Line2D([0],[0],color='#ff9f1c',lw=2,label='Original colon boundary')]
    handles += [Line2D([0],[0],color=COLORS.get(i,'#fff'),lw=2,label=f'{NAMES.get(i,i)} label conflict') for i in sorted(id_colors)]
    fig.suptitle(f'{case_id} | CT RAS | conflict map on DART-colon voxels')
    fig.legend(handles=handles,loc='lower center',ncol=min(5,len(handles)))
    fig.tight_layout(rect=(0,.08,1,.94)); fig.savefig(path,dpi=180); plt.close(fig)


def _comparison_image(path,ct,old,new,affine,case_id):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    diff=old^new; fig,axes=plt.subplots(1,3,figsize=(18,7))
    for ax,(plane,axis) in zip(axes,(('axial',2),('coronal',1),('sagittal',0))):
        projection=diff.sum(axis=tuple(i for i in range(3) if i!=axis)); idx=int(np.argmax(projection)) if projection.max() else 0
        if axis==2: c,o,n,d=(np.rot90(x[:,:,idx]) for x in (ct,old,new,diff))
        elif axis==1: c,o,n,d=(np.rot90(x[:,idx,:]) for x in (ct,old,new,diff))
        else: c,o,n,d=(np.rot90(x[idx,:,:]) for x in (ct,old,new,diff))
        ax.imshow(c,cmap='gray',vmin=-160,vmax=240)
        if o.any(): ax.contour(o.astype(float),levels=[.5],colors=['#a855f7'],linewidths=1)
        if n.any(): ax.contour(n.astype(float),levels=[.5],colors=['#21d07a'],linewidths=1)
        if d.any(): ax.contourf(d.astype(float),levels=[.5,1.5],colors=['#ff9f1c'],alpha=.45)
        ijk=[ct.shape[0]//2,ct.shape[1]//2,ct.shape[2]//2]; ijk[axis]=idx
        ras=(np.asarray(affine)@np.array([*ijk,1.0]))[:3]
        ax.set_title(f'{plane.title()} | RAS voxel {idx} | {ras[axis]:.1f} mm'); ax.axis('off')
    fig.suptitle(f'{case_id} stomach | old 2K vs fresh DART | RAS grid')
    fig.legend(handles=[plt.Line2D([0],[0],color='#a855f7',label='Old'),plt.Line2D([0],[0],color='#21d07a',label='Fresh'),plt.Line2D([0],[0],color='#ff9f1c',label='Changed voxels')],loc='lower center',ncol=3)
    fig.tight_layout(rect=(0,.08,1,.94)); fig.savefig(path,dpi=180); plt.close(fig)


def _read_csv(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def _write_csv(path,rows,fields):
    with Path(path).open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows)


def remaining_manifest_rows(source_rows,pilot=PILOT,completed=()):
    """Filter exact pilot pairs, preserve P1 reasons, and return deterministic resume-ready rows."""
    pilot_set=set(pilot); done=set(completed); seen=set(); out=[]
    for index,row in enumerate(source_rows):
        if str(row.get('priority','')).strip().upper()!='P1': continue
        pair=(str(row.get('case_id','')).strip(),str(row.get('organ','')).strip())
        if not pair[0] or pair[1] not in {'stomach','colon'}: raise ValueError(f'Invalid P1 pair: {pair}')
        if pair in seen: raise ValueError(f'Duplicate P1 pair: {pair}')
        seen.add(pair)
        if pair in pilot_set: continue
        if pair in done: continue
        item=dict(row); item['pair_key']=f'{pair[0]}|{pair[1]}'; item['processing_status']='pending'; item['source_order']=index
        out.append(item)
    return out


def run(output=DEFAULT_OUT):
    output=Path(output)
    if output.exists(): raise FileExistsError(f'Refusing to overwrite existing Phase 3 output: {output}')
    expected=set(PILOT)
    metrics={ (r['case_id'],r['organ']):r for r in _read_csv(V6/'pilot_metrics.csv') }
    qc={(r['case_id'],r['organ'],r['candidate_id']):r for r in _read_csv(V6/'phase2_qc_results.csv')}
    if not expected.issubset(metrics): raise ValueError('Phase 2 metrics do not cover all fixed pilot pairs')
    output.mkdir(parents=True,exist_ok=False)
    for folder in ('colon_overlap','stomach_reproducibility','nninteractive','visuals','manifests'):
        (output/folder).mkdir()
    overlap_rows=[]; geom_rows=[]; repro_rows=[]; selection=[]; nn_rows=[]
    report=['P1 Phase 3 pilot analysis','Scope: exactly the three Phase 2 case-organ pairs; no full P1 run.',
        'No original CT, annotation, combined labelmap, Phase 2 output, or prior pilot was modified.',
        'Spatial overlap is measured against combined labels; it cannot by itself identify which label is wrong.',
        'All masks were converted to closest canonical RAS by lossless axis permutation/flip only; no resampling was used.',
        '']
    checkpoint=Path(r'D:\PanTS_data\dart_seg\model.safetensors')
    provenance={'v6_checkpoint_sha256':sha256(checkpoint) if checkpoint.is_file() else 'missing',
        'v6_checkpoint_bytes':checkpoint.stat().st_size if checkpoint.is_file() else None,
        'v6_run_metadata':str(V6/'run_metadata.json'),'historical_old2k_checkpoint':'not recorded in old output',
        'prior_v4_nninteractive_metrics':str(V4/'nninteractive_metrics_supplement.csv'),
        'nninteractive_version':'2.7.0 installed in BodyMaps-nninteractive .venv-gpu',
        'nninteractive_new_run':'not run: no anatomically adjudicated prompt coordinates are present; the old automatic prompts are mask-derived, not independent anatomical evidence.'}
    for case_id,organ in PILOT:
        row=metrics[(case_id,organ)]; own=p1.PUBLISHED_IDS[organ]
        paths={'ct':Path(row['ct_path']),'reference':Path(row['reference_mask_path']),
            'combined':Path(row['combined_labels_path']),'raw':V6/'predictions'/'raw'/case_id/f'{organ}.nii.gz',
            'clean':V6/'predictions'/'clean'/case_id/f'{organ}.nii.gz'}
        imgs={}; arrays={}
        for key,path in paths.items(): imgs[key],arrays[key]=load_ras(path)
        ct_img=imgs['ct']; bad=[k for k in ('reference','combined','raw','clean') if not grids_match(ct_img,imgs[k])]
        if bad: raise ValueError(f'Grid mismatch for {case_id}/{organ}: {bad}')
        ct=arrays['ct']; ref=arrays['reference']>0; raw=arrays['raw']>0; clean=arrays['clean']>0; combined=arrays['combined']
        affine=np.asarray(ct_img.affine); spacing=tuple(float(v) for v in ct_img.header.get_zooms()[:3]); voxel_ml=float(np.prod(spacing)/1000)
        if organ=='colon':
            conflict,records=overlap_records(case_id,organ,raw,combined,affine,voxel_ml); overlap_rows.extend(records)
            map_img=nib.Nifti1Image(conflict,affine,header=ct_img.header.copy()); map_img.set_data_dtype(np.uint8)
            nib.save(map_img,str(output/'colon_overlap'/f'{case_id}_raw_conflict_labels.nii.gz'))
            render_conflict_png(output/'visuals'/f'{case_id}_colon_conflicts_3planes.png',ct,raw,ref,conflict,affine,spacing,case_id)
            geom_rows.append({'case_id':case_id,'organ':organ,'shape':json.dumps(list(ct_img.shape[:3])),
                'affine':json.dumps(affine.tolist()),'axcodes':json.dumps(nib.aff2axcodes(affine)),
                'spacing_mm':json.dumps(spacing),'origin_ras_mm':json.dumps(affine[:3,3].tolist()),
                'ct_mask_raw_clean_grid':'match_after_RAS_canonicalization','resampling':'none'})
            report.append(f'{case_id} colon: RAS shape={ct_img.shape[:3]}, spacing_mm={spacing}, voxel volume={voxel_ml:.9f} mL; CT/reference/raw/clean grids match.')
            for rec in records:
                report.append(f"  raw colon ∩ label {rec['label_id']} ({rec['label_name']}): {rec['overlap_voxels']} voxels, {rec['overlap_ml']:.3f} mL, {100*rec['fraction_of_raw_prediction']:.2f}% of raw prediction; {rec['component_count_26']} 26-connected overlap regions; RAS bbox {rec['bbox_min_ras_mm']} to {rec['bbox_max_ras_mm']} mm.")
        if case_id=='PanTS_00005444':
            old=OLD2K/'raw'/case_id/'stomach.nii.gz'
            if old.is_file():
                old_img,old_a=load_ras(old); oldmask=old_a>0; newmask=raw
                match=grids_match(ct_img,old_img)
                inter=int(np.count_nonzero(oldmask&newmask)); union=int(np.count_nonzero(oldmask|newmask)); dice=2*inter/(oldmask.sum()+newmask.sum()) if oldmask.any() and newmask.any() else None
                repro_rows.append({'case_id':case_id,'organ':'stomach','old_path':str(old),'old_sha256':sha256(old),
                    'fresh_path':str(paths['raw']),'fresh_sha256':sha256(paths['raw']),'old_shape':json.dumps(list(old_img.shape[:3])),
                    'fresh_shape':json.dumps(list(ct_img.shape[:3])),'same_ras_grid':match,'old_voxels':int(oldmask.sum()),
                    'fresh_voxels':int(newmask.sum()),'intersection_voxels':inter,'old_only_voxels':int(np.count_nonzero(oldmask&~newmask)),
                    'fresh_only_voxels':int(np.count_nonzero(newmask&~oldmask)),'prediction_dice':dice,
                    'source_ct_sha256':sha256(paths['ct']),'reference_mask_sha256':sha256(paths['reference']),
                    'fresh_checkpoint_sha256':provenance['v6_checkpoint_sha256'],'historical_checkpoint':'unavailable in old run metadata'})
                if not match: raise ValueError('Old and fresh stomach prediction grids differ; comparison image not generated')
                _comparison_image(output/'visuals'/'PanTS_00005444_stomach_old_vs_fresh.png',ct,oldmask,newmask,affine,case_id)
                report.append(f'Stomach reproducibility: old={int(oldmask.sum())} voxels, fresh={int(newmask.sum())}; intersection={inter}; old-only={int(np.count_nonzero(oldmask&~newmask))}; fresh-only={int(np.count_nonzero(newmask&~oldmask))}; prediction Dice={dice:.6f}; grid match={match}. Current source CT/reference hashes are recorded; historical checkpoint/configuration are unavailable, so cause attribution is not possible.')
            else:
                repro_rows.append({'case_id':case_id,'organ':'stomach','old_path':str(old),'status':'historical prediction missing'})
                report.append(f'Stomach reproducibility: historical 2K prediction is not currently available at {old}; comparison could not be independently recomputed.')
        # Candidate status is conservative: technical validity still requires human review.
        for candidate in ('original','dart_raw','dart_clean'):
            q=qc[(case_id,organ,candidate)]
            technical=q.get('technical_error','')
            selection.append({'case_id':case_id,'organ':organ,'candidate_id':candidate,
                'volume_ml':q.get('volume_ml',''),'physical_extent_mm':q.get('bbox_size_mm',''),'centroid_ras_mm':q.get('centroid_ras_mm',''),
                'components_26':q.get('components_26',''),'component_sizes_vox':q.get('component_sizes_vox',''),
                'occupied_axial_slices':q.get('occupied_axial_slices',''),'axial_occupancy_fraction':q.get('axial_occupancy_fraction',''),
                'surface_voxel_fraction':q.get('surface_voxel_fraction',''),'other_label_overlap':q.get('neighbor_overlap_by_label',''),
                'dice_vs_original':q.get('dice_vs_existing_annotation',''),'stage0_technical_error':technical,
                'geometry_valid':q.get('geometry_valid',''),'binary_uint8':q.get('binary_uint8',''),
                'status':'REVIEW','reason':'Technical QC is descriptive; disagreement and overlap do not prove anatomical error or improvement; expert assessment required.'})
        # Existing v4 NN result retained as historical context only; no new prompts are fabricated.
        nn_rows.append({'case_id':case_id,'organ':organ,'new_nninteractive_status':'not_run_prompt_review_required',
            'new_baseline_on_dice':'','new_baseline_off_dice':'','new_prompt_coordinates':'',
            'prior_v4_status':'available_in_prior_metrics','note':'Prior v4 automatic mask-derived prompts are not treated as anatomically justified or as a fresh controlled refinement.'})
    # Historical v4 values copied only for the three exact pilot pairs.
    old_nn=_read_csv(V4/'nninteractive_metrics_supplement.csv')
    by={(r['case_id'],r['organ']):r for r in old_nn}
    for r in nn_rows:
        prior=by.get((r['case_id'],r['organ']),{})
        r.update(prior_v4_status=prior.get('status','missing'),prior_v4_positive_ijk=prior.get('positive_prompt_ras_ijk',''),
            prior_v4_negative_ijk=prior.get('negative_prompt_ras_ijk',''),prior_v4_on_dice=prior.get('nn_baseline_on_dice_vs_existing',''),
            prior_v4_off_dice=prior.get('nn_baseline_off_dice_vs_existing',''),prior_v4_on_volume_ml=prior.get('nn_baseline_on_volume_ml',''),
            prior_v4_off_volume_ml=prior.get('nn_baseline_off_volume_ml',''))
    source_rows=_read_csv(p1.P1_MANIFEST)
    remaining=remaining_manifest_rows(source_rows)
    excluded=[{'case_id':c,'organ':o,'pair_key':f'{c}|{o}','exclusion_reason':'already processed as Phase 2 pilot'} for c,o in PILOT]
    for r in remaining: r['resume_key']=r['pair_key']; r['processing_status']='pending'
    _write_csv(output/'colon_overlap'/'overlap_by_label_and_region.csv',overlap_rows,
        ['case_id','organ','label_id','label_name','overlap_voxels','overlap_ml','fraction_of_raw_prediction','component_count_26','component_sizes_vox','bbox_min_ijk','bbox_max_ijk','bbox_min_ras_mm','bbox_max_ras_mm','centroid_ras_mm'])
    _write_csv(output/'colon_overlap'/'grid_validation.csv',geom_rows,['case_id','organ','shape','affine','axcodes','spacing_mm','origin_ras_mm','ct_mask_raw_clean_grid','resampling'])
    _write_csv(output/'stomach_reproducibility'/'old_vs_fresh.csv',repro_rows,list(repro_rows[0].keys()) if repro_rows else ['case_id','organ'])
    _write_csv(output/'nninteractive'/'nninteractive_comparison.csv',nn_rows,list(nn_rows[0].keys()))
    _write_csv(output/'candidate_selection_report.csv',selection,list(selection[0].keys()))
    _write_csv(output/'manifests'/'remaining_p1_manifest.csv',remaining,list(remaining[0].keys()) if remaining else ['case_id','organ','pair_key','processing_status'])
    _write_csv(output/'manifests'/'excluded_pilot_pairs.csv',excluded,['case_id','organ','pair_key','exclusion_reason'])
    provenance['remaining_p1_pairs']=len(remaining); provenance['excluded_pilot_pairs']=[list(x) for x in PILOT]
    provenance['resume_protocol']='Use unique (case_id, organ) pair_key; after interruption, exclude pairs with successful metrics and regenerate/select only pending rows. No batch was run.'
    with (output/'phase3_provenance.json').open('x',encoding='utf-8') as f: json.dump(provenance,f,indent=2)
    report += ['',f'Remaining manifest rows: {len(remaining)} P1 case-organ pairs after excluding the exact three pilots; unique pair keys={len({x["pair_key"] for x in remaining})}.',
        'Manifest rows are pending and preserve source P1 reasons. Resume identity is case_id + organ; completed pairs can be excluded by pair_key. The existing P1 runner itself is not resume-aware.',
        'nnInteractive 2.7.0 is installed and an existing local service is available, but no new inference was run: no CT-reviewed, anatomically adjudicated prompt coordinates are recorded. Prior v4 prompt coordinates are included as historical only and are not assumed valid.',
        'No PASS was assigned. Every candidate remains REVIEW until independent expert review; no candidate is automatically selected as a correction.',
        'No label-overlap voxels were removed. The overlap maps are descriptive only.',
        'No full P1 batch was launched.']
    (output/'phase3_report.txt').write_text('\n'.join(report)+'\n',encoding='utf-8')
    return {'pilot_pairs':len(PILOT),'overlap_rows':len(overlap_rows),'remaining_pairs':len(remaining),'output':str(output)}


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('--out',type=Path,default=DEFAULT_OUT); args=ap.parse_args(argv)
    result=run(args.out); print(json.dumps(result,indent=2)); return 0

if __name__=='__main__': raise SystemExit(main())
