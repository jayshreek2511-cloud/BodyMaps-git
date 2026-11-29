import csv, hashlib, json, re, shutil
from pathlib import Path
import numpy as np
import nibabel as nib
from scipy import ndimage as ndi
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from skimage.measure import marching_cubes

old=Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation')
dest=Path('D:/PanTS_P1_AutoCorrections_v19_AnatomicalIdentityAudit')
historical=Path('D:/PanTS_P1_AutoCorrections_v16_nninteractive/complete_run/cases')
model=Path('D:/PanTS_data/dart_seg')
manifest=old/'selected_case_manifest_final_v2.csv'
cases=list(csv.DictReader(manifest.open(encoding='utf-8-sig', newline='')))
focus={'05444':[(35,291,354),(110,294,248)],'02532':[(95,177,325),(72,186,353)],
'03091':[(70,119,333),(0,119,333)],'00950':[(45,101,150),(51,101,150)],
'01826':[(100,180,340),(0,221,302)],'08534':[(35,136,164),(75,145,420)],
'03360':[(112,168,280),(109,204,232)],'07350':[(129,103,157),(171,65,112)],
'02628':[(63,170,150)],'04170':[(54,214,241),(31,152,237)]}
def sha(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def js(path, obj):
    path.write_text(json.dumps(obj,indent=2),encoding='utf-8')
def dice(n,a,b): return 2*n/(a+b) if a+b else None
def bbox(m):
    return tuple(slice(int(i[0]),int(i[-1])+1) for a in range(3)
                 if len(i:=np.flatnonzero(m.any(axis=tuple(j for j in range(3) if j!=a)))))
def canon(path): return nib.as_closest_canonical(nib.load(str(path)))
def mask(path, anchor):
    img=canon(path)
    if img.shape != anchor.shape or not np.allclose(img.affine,anchor.affine,atol=1e-4,rtol=0):
        raise ValueError(f'Geometry mismatch {path}')
    a=np.asarray(img.dataobj)
    if not np.isfinite(a).all(): raise ValueError(f'Nonfinite label {path}')
    values=np.unique(a)
    return a>0, values.tolist()
def cc(m,rank):
    if not m.any(): return 0
    return ndi.label(m[bbox(m)],structure=ndi.generate_binary_structure(3,rank))[1]
def describe(m,voxel_ml):
    n=int(m.sum())
    edges={f'{axis}_{side}':int(np.take(m,index,axis=i).sum())
           for i,axis in enumerate('xyz') for side,index in [('low',0),('high',-1)]}
    return dict(voxels=n,volume_ml=n*voxel_ml,components_6=cc(m,1),components_26=cc(m,3),
                **{f'edge_{k}':v for k,v in edges.items()})
def plane(a, axis, xyz, limits):
    idx=list(limits);idx[axis]=int(xyz[axis])
    return a[tuple(idx)].T
def draw_2d(path, images, xyz, limits, ct, spacing, title):
    fig,axes=plt.subplots(len(images),3,figsize=(12,2.6*len(images)),layout='constrained',squeeze=False)
    for row,(name,m,color) in enumerate(images):
        for axis,ax in zip((2,1,0),axes[row]):
            x,y=[i for i in range(3) if i!=axis]
            ax.imshow(plane(ct,axis,xyz,limits),cmap='gray',vmin=-200,vmax=240,origin='lower',
                      aspect=spacing[y]/spacing[x],interpolation='nearest')
            p=plane(m,axis,xyz,limits)
            if p.any():
                ax.contour(np.pad(p,1),levels=[.5],colors=[color],linewidths=.9,
                           extent=(-1,p.shape[1],-1,p.shape[0]))
            ax.set_title(f'{name} | {("sagittal","coronal","axial")[axis]} {xyz[axis]}',fontsize=9)
            ax.set_axis_off()
    fig.suptitle(title)
    fig.savefig(path,dpi=115);plt.close(fig)
def draw_3d(path, images, limits, spacing, title):
    fig=plt.figure(figsize=(10,2.7*len(images)),layout='constrained')
    for row,(name,m,color) in enumerate(images):
        patch=m[limits]
        bounds=bbox(patch)
        vertices=faces=None
        if bounds:
            padded=np.pad(patch[bounds],1)
            step=2 if int(patch.sum())>8000 else 1
            vertices,faces,*_=marching_cubes(padded,.5,spacing=spacing,step_size=step)
            vertices += np.array([a.start+b.start-1 for a,b in zip(bounds,limits)])*spacing
        for col,(elev,azim) in enumerate(((12,-90),(62,36))):
            ax=fig.add_subplot(len(images),2,row*2+col+1,projection='3d')
            if vertices is not None:
                ax.plot_trisurf(*vertices.T,triangles=faces,color=color,linewidth=0,antialiased=False)
            for i,setter in enumerate((ax.set_xlim,ax.set_ylim,ax.set_zlim)):
                setter(limits[i].start*spacing[i],limits[i].stop*spacing[i])
            ax.set_box_aspect([(b.stop-b.start)*sp for b,sp in zip(limits,spacing)])
            ax.view_init(elev=elev,azim=azim);ax.set_axis_off()
            ax.set_title(name if bounds else name+' (empty)',fontsize=9)
    fig.suptitle(title+' | RAS, shared physical scale')
    fig.savefig(path,dpi=110);plt.close(fig)

def case_run(row):
    cid,organ,phase=(row[k] for k in ('case_id','organ','priority'))
    folder=old/f'{phase}_REVIEW_REQUIRED'/f'{cid}_{organ}_REVIEW_REQUIRED'
    hf=historical/f'{cid}_{organ}'
    out=dest/'panels'/f'{cid}_{organ}';out.mkdir(parents=True)
    inp={k:Path(row[v]) for k,v in dict(ct='ct_path',original='existing_annotation_path',manifest_raw='raw_prediction_path',manifest_clean='postprocessed_prediction_path').items()}
    inp['raw']=folder/'initial_dartseg.nii.gz'
    inp['v18']=folder/('final_v18_REVIEW_REQUIRED.nii.gz' if phase=='P1' else 'final_REVIEW_REQUIRED.nii.gz')
    if (hf/'masks'/'nninteractive_refined.nii.gz').is_file():
        inp.update(v16=hf/'masks'/'nninteractive_refined.nii.gz',v16_seed=hf/'masks'/'dartseg_candidate.nii.gz')
    for p in sorted(folder.glob('*.nii.gz')):
        if 'rejected' in p.name or ('retained' in p.name and p.name.startswith('trial')):
            inp[p.name.split('.')[0]]=p
    ct_native=nib.load(str(inp['ct']));ct=canon(inp['ct']);spacing=tuple(nib.affines.voxel_sizes(ct.affine))
    voxel_ml=abs(np.linalg.det(ct.affine[:3,:3]))/1000
    provenance={'phase':phase,'case_id':cid,'organ':organ,'status':'REVIEW_REQUIRED','shape_ras':ct.shape,
                'spacing_xyz_mm':spacing,'affine_ras':ct.affine.tolist(),'sources':{},'annotation_geometry':{}}
    masks={}
    for name,path in inp.items():
        entry={'path':str(path),'sha256':sha(path)}
        if name!='ct':
            m,values=mask(path,ct)
            entry['voxel_values']=values
            entry['geometry']='lossless canonical match'
            masks[name]=m
        provenance['sources'][name]=entry
    provenance['raw_seed_exact_match']=bool(np.array_equal(masks.pop('manifest_raw'),masks['raw']))
    if not provenance['raw_seed_exact_match']: raise ValueError(f'Raw provenance differs {cid}')
    provenance['stored_original_annotation'] = str(inp['original'])
    if 'v16' in masks:
        v16seed=masks['v16_seed']
        provenance['v16_seed_vs_v18_raw']={ 'exact':bool(np.array_equal(v16seed,masks['raw'])),
            'added_vs_raw':int((v16seed&~masks['raw']).sum()),'removed_vs_raw':int((masks['raw']&~v16seed).sum()),
            'exact_match_to_v18_manifest_postprocessed':bool(np.array_equal(v16seed,masks['manifest_clean']))}
        prov=hf/'provenance_and_prompts.json'
        provenance['historical_v16_record']={'path':str(prov),'sha256':sha(prov),'recorded_sources':json.loads(prov.read_text(encoding='utf-8')).get('sources')}
    masks.pop('manifest_clean')
    study={}; deltas18={}; all_rows=[]
    for name,m in masks.items():
        baseline=masks['v16_seed'] if name=='v16' else masks['raw']
        study[name]=dict(**describe(m,voxel_ml),delta_baseline='historical_v16_seed' if name=='v16' else 'raw_DartSeg',
                         added_vs_baseline=int((m&~baseline).sum()),removed_vs_baseline=int((baseline&~m).sum()),
                         added_vs_raw=int((m&~masks['raw']).sum()),removed_vs_raw=int((masks['raw']&~m).sum()),
                         overlap={})
    boxes={k:bbox(m) for k,m in masks.items()}
    for annotation in sorted(inp['original'].parent.glob('*.nii.gz')):
        label=annotation.name.removesuffix('.nii.gz')
        try: a,values=mask(annotation,ct)
        except (ValueError,OSError,nib.filebasedimages.ImageFileError) as exc:
            provenance['annotation_geometry'][label]={'status':'excluded','reason':str(exc)}
            continue
        provenance['annotation_geometry'][label]={'status':'lossless canonical match','voxel_values':values,'path':str(annotation)}
        n=int(a.sum())
        for method,m in masks.items():
            b=boxes[method]; hit=int((m[b]&a[b]).sum()) if b else 0
            geom=study[method]; size=geom['voxels']
            geom['overlap'][label]=dict(intersection_voxels=hit,annotation_voxels=n,
                percent_candidate_overlap=100*hit/size if size else None,dice_with_annotation=dice(hit,size,n))
    for method,meta in study.items():
        overlap=meta['overlap']
        top=sorted((k for k in overlap if k!=organ),key=lambda k:(-overlap[k]['intersection_voxels'],k))[:5]
        order={k:i+1 for i,k in enumerate(top)}
        for label,entry in overlap.items():
            all_rows.append(dict(case_id=cid,phase=phase,target=organ,method=method,compared_annotation=label,
                role='target' if label==organ else 'non_target',top_non_target_rank=order.get(label,''),
                **{k:v for k,v in meta.items() if k!='overlap'},**entry))
    selected=[(name,masks[key],color) for name,key,color in [('PanTS original','original','#eac655'),
        ('Raw DartSeg','raw','#eac655'),('Historical v16','v16','#eac655'),('Final v18','v18','#eac655')] if key in masks]
    delta=[]
    for method in ('v16','v18'):
        if method not in masks: continue
        seed=masks['v16_seed'] if method=='v16' else masks['raw'];pred=masks[method]
        delta += [(f'{method} added',pred&~seed,'#33e878'),(f'{method} removed',seed&~pred,'#ff7373')]
    all_boxes=[bbox(m) for _,m,_ in selected+delta if m.any()]
    limits=tuple(slice(max(0,min(b[i].start for b in all_boxes)-12),min(ct.shape[i],max(b[i].stop for b in all_boxes)+12)) for i in range(3))
    volume=np.asarray(ct.dataobj)
    title=f'{cid} {organ} | REVIEW_REQUIRED'
    points=[]
    for number,zyx in enumerate(focus[cid[-5:]],1):
        world=nib.affines.apply_affine(ct_native.affine,zyx[::-1])
        xyz=np.rint(nib.affines.apply_affine(np.linalg.inv(ct.affine),world)).astype(int).clip(0,np.array(ct.shape)-1)
        points.append(xyz.tolist())
        draw_2d(out/f'target_only_2d_{number}.png',selected,xyz,limits,volume,spacing,title)
        draw_2d(out/f'added_removed_2d_{number}.png',delta,xyz,limits,volume,spacing,title+' | each version vs its own seed')
    draw_3d(out/'target_only_3d.png',selected,limits,spacing,title)
    draw_3d(out/'added_removed_3d.png',delta,limits,spacing,title+' | each version vs its own seed')
    provenance['panel_ras_indices_xyz']=points
    print(cid,[(k,v['voxels'],v['components_6'],v['components_26'],round(v['overlap'][organ]['dice_with_annotation'] or 0,4)) for k,v in study.items()],flush=True)
    return provenance,study,all_rows

def main():
    dest.mkdir(exist_ok=False)
    prov=[]; analyses={}; rows=[]
    for case in cases:
        p,s,r=case_run(case)
        prov.append(p);analyses[p['case_id']]=s;rows.extend(r)
        js(dest/'segmentation_provenance.json',prov)
        js(dest/'case_metrics.json',analyses)
        with (dest/'anatomical_overlap_metrics.csv').open('w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader();writer.writerows(rows)
    bank=np.load(model/'text_bank.npz',allow_pickle=False)
    prompts=[str(k) for k in bank['prompts']]
    side=Path('D:/PanTS_data/dart_inspect')
    doc=dict(pants={'published_source':'https://github.com/MrGiovanni/PanTS/blob/main/data/README.md','stomach':25,'colon':6},
        dartseg={'model_distribution':'https://huggingface.co/Koushik45048545309/DART-Seg',
                  'config':json.loads((model/'config.json').read_text()),
                  'prompt_bank_zero_based_index':{k:prompts.index(k) for k in ('stomach','colon')},
                  'native_output':'Independent boolean arrays keyed by text prompt. No integer anatomical label is extracted.',
                  'source_files':{str(p):sha(p) for p in [model/'config.json',model/'dart_seg.py',model/'text_bank.npz',side/'label_map.json',side/'extract_organs.py',Path('annotation_qa/dart_full_run.py'),Path('annotation_qa/p1_nninteractive_refinement.py'),old/'initial_mask_mcp_extension.py',manifest]}},
        other_multiclass_map={'file':str(side/'label_map.json'),'stomach':18,'colon':6,'used_by_audited_named_prompt_path':False},
        traced_path=['DartSeg.predict selects prompt embedding; logit threshold >0 produces an independent bool mask.',
                     'dart_full_run.py extracts masks[organ], binarizes >0, reorients to RAS and checks CT/annotation geometry.',
                     'v18 takes the manifest raw per-organ file; extension losslessly aligns it and sets foreground from >0.',
                     'The positive-value conversion would merge classes if given a multiclass file, but each audited seed is 0/1 and matches its manifest raw source. A semantically incorrect binary prediction is still possible.'],
        result='No numeric mapping or multiclass extraction error demonstrated in the audited path.')
    js(dest/'organ_label_mapping_audit.json',doc)
    print('Audit metrics and panels complete',len(rows),flush=True)
if __name__=='__main__': main()
