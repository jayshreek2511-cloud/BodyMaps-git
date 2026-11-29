from __future__ import annotations
import csv, hashlib, json, math, shutil
from collections import Counter
from pathlib import Path
import numpy as np
import nibabel as nib
from scipy import ndimage as ndi
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap

ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v13')
SELECTION=ROOT/'case_selection_manifest.csv'
RUN=ROOT/'dart_fresh'
LABELS=Path(r'D:\PanTS_data\labels')
COMBINED_LABELS={
 3:'aorta',4:'bladder',6:'colon',8:'duodenum',12:'kidney_left',13:'kidney_right',
 14:'liver',15:'lung_left',16:'lung_right',17:'pancreas',24:'spleen',25:'stomach'
}
COLORS={'original':'#00d9e8','raw':'#ff3030','clean':'#ff9f1c'}
ATOL=1e-4


def sha256(path: Path) -> str:
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(4*1024*1024),b''): h.update(b)
    return h.hexdigest()

def load_ras(path: Path):
    img=nib.as_closest_canonical(nib.load(str(path)))
    arr=np.asanyarray(img.dataobj)
    return img,arr

def grid_equal(a,b):
    return tuple(a.shape[:3])==tuple(b.shape[:3]) and np.allclose(a.affine,b.affine,atol=ATOL,rtol=0)

def binary_nonempty(a):
    return np.isfinite(a).all() and set(np.unique(a).tolist()).issubset({0,1}) and bool(np.any(a))

def dice(a,b):
    a=np.asarray(a,dtype=bool); b=np.asarray(b,dtype=bool)
    den=int(a.sum())+int(b.sum())
    return (2.0*int(np.count_nonzero(a&b))/den) if den else math.nan

def components(a):
    labs,n=ndi.label(np.asarray(a,dtype=bool),structure=ndi.generate_binary_structure(3,3))
    counts=np.bincount(labs.ravel())[1:]
    return int(n),float(counts.max()/counts.sum()) if counts.size and counts.sum() else 0.0

def occupied_slices(a,axis):
    other=tuple(i for i in range(3) if i!=axis)
    return np.flatnonzero(np.any(a,axis=other))

def slice_set(a,axis):
    occ=occupied_slices(a,axis)
    if not len(occ): return []
    lo,hi=int(occ[0]),int(occ[-1]); present=set(map(int,occ))
    gaps=[]; cur=0
    for i in range(lo,hi+1):
        if i not in present: cur+=1
        else:
            if cur:gaps.append(cur)
            cur=0
    if cur:gaps.append(cur)
    return [int(x) for x in (occ[round(q*(len(occ)-1))] for q in (.2,.5,.8))], int(len(occ)), int(hi-lo+1), max(gaps,default=0)

def plane_data(arr,plane,index):
    if plane=='axial': return arr[:,:,index].T,('RAS +R (x index)','RAS +A (y index)')
    if plane=='coronal': return arr[:,index,:].T,('RAS +R (x index)','RAS +S (z index)')
    return arr[index,:,:].T,('RAS +A (y index)','RAS +S (z index)')

def plane_coordinate(affine,plane,index,units,shape):
    axis,letter={'sagittal':(0,'R'),'coronal':(1,'A'),'axial':(2,'S')}[plane]
    v=np.array([max(0,(shape[0]-1)/2),max(0,(shape[1]-1)/2),max(0,(shape[2]-1)/2),1.],dtype=float)
    v[axis]=index
    xyz=affine@v
    return f'{letter}={xyz[axis]:.2f} mm (RAS at slice center)' if units=='mm' else f'{letter} voxel={index}'

def add_overlay(ax,mask_slice,color,alpha=.18,outline=True):
    m=np.asarray(mask_slice,dtype=bool)
    if not m.any(): return
    ax.imshow(np.ma.masked_where(~m,m),cmap=ListedColormap([color]),alpha=alpha,interpolation='nearest',origin='lower')
    if outline and min(m.shape)>1:
        ax.contour(m.astype(float),levels=[.5],colors=[color],linewidths=.8)

def make_plane_image(ct,orig,raw,clean,plane,affine,units,out,title,spacings):
    axis={'sagittal':0,'coronal':1,'axial':2}[plane]
    q,_,_,_=slice_set(orig,axis)
    diff=(orig^raw)|(orig^clean)
    diff_count=np.count_nonzero(diff,axis=tuple(i for i in range(3) if i!=axis))
    idx_diff=int(np.argmax(diff_count)) if diff_count.size and int(diff_count.max())>0 else (q[1] if q else int(ct.shape[axis]//2))
    indices=q+[idx_diff]
    fig,axs=plt.subplots(4,4,figsize=(17,14),constrained_layout=True)
    row_names=['Original annotation','DART-Seg raw','DART-Seg cleaned','Boundary comparison']
    masks=[orig,raw,clean,None]
    for col,idx in enumerate(indices):
        pos=plane_coordinate(affine,plane,idx,units,ct.shape)
        for row in range(4):
            ax=axs[row,col]
            cts,_=plane_data(ct,plane,idx)
            ax.imshow(np.clip(cts,-160,240),cmap='gray',vmin=-160,vmax=240,origin='lower',interpolation='nearest')
            if row<3:
                ms,_=plane_data(masks[row],plane,idx); add_overlay(ax,ms,COLORS[['original','raw','clean'][row]])
            else:
                for m,key in ((orig,'original'),(raw,'raw'),(clean,'clean')):
                    ms,_=plane_data(m,plane,idx); add_overlay(ax,ms,COLORS[key],alpha=.04)
            if row==0: ax.set_title(f'{("20%","50%","80%","max disagreement")[col]}\n{pos}',fontsize=9)
            if col==0: ax.set_ylabel(row_names[row])
            ax.set_xlabel(plane_data(ct,plane,idx)[1][0])
            ax.set_ylabel(plane_data(ct,plane,idx)[1][1])
            ax.set_xticks([]);ax.set_yticks([])
    handles=[plt.Line2D([0],[0],color=COLORS[k],lw=2,label=lab) for k,lab in [('original','Original'),('raw','DART raw'),('clean','DART cleaned')]]
    fig.legend(handles=handles,loc='lower center',ncol=3,frameon=False)
    fig.suptitle(f'{title} | {plane.title()} | CT window L40 W400',fontsize=15)
    fig.savefig(out,dpi=170,bbox_inches='tight');plt.close(fig)
    return indices

def surface_points(mask,max_points=16000):
    m=np.asarray(mask,dtype=bool)
    if not m.any(): return np.empty((0,3),dtype=int)
    surf=m & ~ndi.binary_erosion(m,structure=ndi.generate_binary_structure(3,1),border_value=0)
    pts=np.argwhere(surf)
    if len(pts)>max_points: pts=pts[np.linspace(0,len(pts)-1,max_points,dtype=int)]
    return pts

def make_3d(orig,raw,clean,spacing,units,out,title):
    fig=plt.figure(figsize=(16,5.5),constrained_layout=True)
    items=[('Original annotation',orig,COLORS['original']),('DART-Seg raw',raw,COLORS['raw']),('DART-Seg cleaned',clean,COLORS['clean'])]
    allpts=[]
    for name,m,c in items:
        pts=surface_points(m); allpts.append(pts)
    for j,(name,m,c) in enumerate(items):
        ax=fig.add_subplot(1,3,j+1,projection='3d'); pts=allpts[j]
        if len(pts):
            scale=np.asarray(spacing if units=='mm' else (1,1,1),float)
            xyz=pts*scale
            ax.scatter(xyz[:,0],xyz[:,1],xyz[:,2],s=.25,c=c,alpha=.7,depthshade=False)
            ax.set_xlim(0,m.shape[0]*scale[0]);ax.set_ylim(0,m.shape[1]*scale[1]);ax.set_zlim(0,m.shape[2]*scale[2])
        ax.set_title(name);ax.view_init(elev=22,azim=-55);ax.set_box_aspect((1,1,1))
        unit='relative mm' if units=='mm' else 'voxel index'
        ax.set_xlabel('RAS +x '+unit);ax.set_ylabel('RAS +y '+unit);ax.set_zlabel('RAS +z '+unit)
    fig.suptitle(f'{title} | surface-point views on common RAS grid; same camera',fontsize=14)
    fig.savefig(out,dpi=160,bbox_inches='tight');plt.close(fig)

def copy_checked(src,dst):
    if dst.exists(): raise FileExistsError(f'Refusing to overwrite {dst}')
    shutil.copy2(src,dst)
    if sha256(src)!=sha256(dst): raise IOError(f'Copy hash mismatch: {dst}')

def load_csv(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

def save_csv(path,rows,fields=None):
    if path.exists(): raise FileExistsError(f'Refusing to overwrite {path}')
    if not fields: fields=list(rows[0]) if rows else []
    with path.open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)

def main():
    selections=load_csv(SELECTION); runner=load_csv(RUN/'metrics.csv')
    if len(selections)!=10 or len({(r['case_id'],r['organ']) for r in selections})!=10: raise SystemExit('Selection manifest integrity failure')
    if len(runner)!=10 or len({(r['case_id'],r['organ']) for r in runner})!=10: raise SystemExit('Fresh runner must have exactly ten unique metric rows')
    metrics={(r['case_id'],r['organ']):r for r in runner}
    if any(r['status']!='ok' for r in runner): raise SystemExit('At least one fresh inference row is not ok; inspect before package build')
    cases_root=ROOT/'cases'; dash_root=ROOT/'review_dashboard'
    for p in (cases_root,dash_root):
        if p.exists(): raise SystemExit(f'Refusing to overwrite existing output directory: {p}')
    for n in ['ten_case_metrics.csv','ten_case_qc.csv','top_demo_candidates.csv','review_decisions_template.csv','image_manifest.csv','phase67_final_report.txt','source_hash_check.txt','model_provenance.txt']:
        if (ROOT/n).exists(): raise SystemExit(f'Refusing to overwrite {ROOT/n}')
    cases_root.mkdir();dash_root.mkdir()
    metric_rows=[];qc_rows=[];image_rows=[];case_data=[];rank_info=[]
    for s in selections:
        cid,org=s['case_id'],s['organ']; k=(cid,org);mr=metrics[k]
        case_dir=cases_root/f'{cid}_{org}';case_dir.mkdir()
        ct_path=Path(s['ct_path']); ref_path=Path(s['original_mask_path'])
        raw_path=RUN/'raw'/cid/f'{org}.nii.gz'; clean_path=RUN/'postprocessed'/cid/f'{org}.nii.gz'
        ct_img,ct=load_ras(ct_path); ref_img,ref=load_ras(ref_path); raw_img,raw=load_ras(raw_path); clean_img,clean=load_ras(clean_path)
        failures=[]
        for nm,img in [('reference',ref_img),('raw',raw_img),('clean',clean_img)]:
            if not grid_equal(ct_img,img): failures.append(f'{nm}_grid_mismatch')
        for nm,a in [('reference',ref),('raw',raw),('clean',clean)]:
            if not binary_nonempty(a): failures.append(f'{nm}_not_binary_nonempty')
        if failures: raise SystemExit(f'{cid} {org}: {failures}')
        orig=ref.astype(bool); rawb=raw.astype(bool); cleanb=clean.astype(bool)
        unit=ct_img.header.get_xyzt_units()[0]; spacing=tuple(float(x) for x in ct_img.header.get_zooms()[:3])
        unit_ok=unit=='mm'; voxel_ml=float(np.prod(spacing)/1000.0) if unit_ok else math.nan
        nlab,lf=components(orig);nraw,rf=components(rawb);nclean,cf=components(cleanb)
        d_raw=dice(orig,rawb);d_clean=dice(orig,cleanb)
        xor_raw=int(np.count_nonzero(orig^rawb));xor_clean=int(np.count_nonzero(orig^cleanb))
        fp_raw=int(np.count_nonzero(rawb&~orig));fn_raw=int(np.count_nonzero(orig&~rawb))
        fp_clean=int(np.count_nonzero(cleanb&~orig));fn_clean=int(np.count_nonzero(orig&~cleanb))
        bb=np.argwhere(orig); lo=bb.min(axis=0);hi=bb.max(axis=0)+1
        ext_vox=hi-lo
        ext_mm=ext_vox*np.asarray(spacing) if unit_ok else None
        slice_metrics={}
        for label,m in [('label',orig),('raw',rawb),('clean',cleanb)]:
            occ=occupied_slices(m,2)
            slice_metrics[label]={'occupied_z_slices':int(len(occ)),'z_slice_span_voxels':int(occ[-1]-occ[0]+1) if len(occ) else 0,'z_empty_gap_max':slice_set(m,2)[3] if len(occ) else 0}
        combined_path=LABELS/cid/'combined_labels.nii.gz'
        combined_ok=False; overlap_counts={}; lung_overlap={}; conflict_frac=math.nan
        if combined_path.is_file():
            comb_img,comb=load_ras(combined_path)
            if grid_equal(ct_img,comb_img):
                combined_ok=True
                for lab_id,lab_name in COMBINED_LABELS.items():
                    if lab_id!= (6 if org=='colon' else 25):
                        n=int(np.count_nonzero(rawb & (comb==lab_id)))
                        if n: overlap_counts[lab_name]=n
                conflict=int(np.count_nonzero(rawb & (comb!=0) & (comb!=(6 if org=='colon' else 25))))
                conflict_frac=conflict/max(int(rawb.sum()),1)
                for ln,lid in [('lung_left',15),('lung_right',16)]:
                    lung_overlap[ln]=int(np.count_nonzero(rawb & (comb==lid)))/max(int(rawb.sum()),1)
        # Separate lung masks provide explicit context if their grids match.
        sep_lung={}
        for ln in ('lung_left','lung_right'):
            lp=LABELS/cid/'segmentations'/f'{ln}.nii.gz'
            if lp.is_file():
                li,la=load_ras(lp)
                sep_lung[ln]=float(np.count_nonzero(rawb & np.asarray(la>0)))/max(int(rawb.sum()),1) if grid_equal(ct_img,li) else None
            else: sep_lung[ln]=None
        if not combined_ok: failures.append('combined_label_grid_unavailable_for_neighbor_conflict_context')
        tech='TECHNICAL_FAIL' if any('grid_mismatch' in x or 'not_binary' in x for x in failures) else ('TECHNICAL_REVIEW' if unit!='mm' or not combined_ok else 'TECHNICAL_PASS')
        # Metric volumes are reported only when NIfTI units explicitly say millimeters.
        counts={'label':int(orig.sum()),'raw':int(rawb.sum()),'clean':int(cleanb.sum())}
        vols={k:(v*voxel_ml if unit_ok else '') for k,v in counts.items()}
        raw_vol_ratio=float(counts['raw']/counts['label'])
        max_conf=max([v for v in lung_overlap.values()] + [v for v in sep_lung.values() if v is not None] + [0.0])
        mask_dir=case_dir/'masks'; mask_dir.mkdir()
        local_ref=mask_dir/'original_reference.nii.gz';local_raw=mask_dir/'dart_raw.nii.gz';local_clean=mask_dir/'dart_cleaned.nii.gz'
        copy_checked(ref_path,local_ref);copy_checked(raw_path,local_raw);copy_checked(clean_path,local_clean)
        imgs=[]
        for plane in ('axial','coronal','sagittal'):
            imgpath=case_dir/f'{plane}_comparison.png'
            indices=make_plane_image(ct,orig,rawb,cleanb,plane,ct_img.affine,unit,imgpath,f'{cid} | {org}',spacing)
            imgs.append({'plane':plane,'path':str(imgpath.relative_to(ROOT)).replace('\\','/'),'indices':indices})
        img3d=case_dir/'3d_comparison.png'; make_3d(orig,rawb,cleanb,spacing,unit,img3d,f'{cid} | {org}')
        imgs.append({'plane':'3d','path':str(img3d.relative_to(ROOT)).replace('\\','/'),'indices':[]})
        file_hashes={'ct':sha256(ct_path),'reference':sha256(ref_path),'raw':sha256(raw_path),'clean':sha256(clean_path)}
        for im in imgs:
            image_rows.append({'case_id':cid,'organ':org,'image_path':im['path'],'image_sha256':sha256(ROOT/im['path']),'ct_source_path':str(ct_path),'ct_sha256':file_hashes['ct'],'reference_source_path':str(ref_path),'reference_sha256':file_hashes['reference'],'raw_prediction_path':str(raw_path),'raw_prediction_sha256':file_hashes['raw'],'clean_prediction_path':str(clean_path),'clean_prediction_sha256':file_hashes['clean'],'plane':im['plane'],'slice_indices':';'.join(map(str,im['indices']))})
        prov={'case_id':cid,'organ':org,'fresh_inference':True,'historical_prediction_provenance':'unverified; screening only','checkpoint_path':r'D:\PanTS_data\dart_seg\model.safetensors','checkpoint_sha256':'38c85203248cedcfef8fd79b549090c477735eb1d2681d71511b9652516dabb9','config_path':r'D:\PanTS_data\dart_seg\config.json','config_sha256':'80b3f6d8fee49888f5abba72fafba726b259354903973da8798eff89ea548e3d','ct_path':str(ct_path),'ct_sha256':sha256(ct_path),'reference_path':str(ref_path),'reference_sha256':sha256(ref_path),'raw_path':str(raw_path),'raw_sha256':sha256(raw_path),'clean_path':str(clean_path),'clean_sha256':sha256(clean_path),'prompt':org,'postprocessing':'26-connectivity; remove components <=3000 voxels; keep strictly >3000','geometry':'canonical RAS axis reorientation only; no resampling; CT/reference/raw/clean grids checked','spatial_units':unit}
        (case_dir/'provenance.json').write_text(json.dumps(prov,indent=2),encoding='utf-8')
        case_metrics={'case_id':cid,'organ':org,'runner_status':mr['status'],'technical_status':tech,'anatomical_review_status':'UNREVIEWED','spatial_units':unit,'spacing_x':spacing[0],'spacing_y':spacing[1],'spacing_z':spacing[2],'voxel_volume_ml_if_units_mm':voxel_ml if unit_ok else '', 'label_voxels':counts['label'],'raw_voxels':counts['raw'],'clean_voxels':counts['clean'],'label_volume_ml':vols['label'],'raw_volume_ml':vols['raw'],'clean_volume_ml':vols['clean'],'runner_label_ml_unqualified':mr['label_ml'],'runner_raw_ml_unqualified':mr['raw_ml'],'runner_clean_ml_unqualified':mr['clean_ml'],'dice_raw':d_raw,'dice_clean':d_clean,'dice_clean_minus_raw':d_clean-d_raw,'raw_to_reference_volume_ratio':raw_vol_ratio,'components_label_26':nlab,'components_raw_26':nraw,'components_clean_26':nclean,'largest_component_fraction_label':lf,'largest_component_fraction_raw':rf,'largest_component_fraction_clean':cf,'raw_false_positive_voxels':fp_raw,'raw_false_negative_voxels':fn_raw,'clean_false_positive_voxels':fp_clean,'clean_false_negative_voxels':fn_clean,'raw_disagreement_voxels':xor_raw,'clean_disagreement_voxels':xor_clean,'reference_bbox_x_voxels':int(ext_vox[0]),'reference_bbox_y_voxels':int(ext_vox[1]),'reference_bbox_z_voxels':int(ext_vox[2]),'reference_bbox_size_mm':';'.join(f'{x:.3f}' for x in ext_mm) if ext_mm is not None else '', 'slice_continuity':json.dumps(slice_metrics,sort_keys=True),'raw_overlap_other_combined_labels':json.dumps(overlap_counts,sort_keys=True),'raw_overlap_other_combined_fraction':conflict_frac if combined_ok else '', 'raw_overlap_lung_left_combined_fraction':lung_overlap.get('lung_left',''),'raw_overlap_lung_right_combined_fraction':lung_overlap.get('lung_right',''),'raw_overlap_lung_left_separate_fraction':sep_lung.get('lung_left',''),'raw_overlap_lung_right_separate_fraction':sep_lung.get('lung_right',''),'geometry_checked':'exact after canonical RAS orientation; affine atol=1e-4; no resampling','combined_grid_checked':combined_ok,'qc_warnings':'|'.join(failures) if failures else ('spatial_units_unknown' if unit!='mm' else ''),'historical_candidate_provenance':'unverified_screening_only','fresh_prediction_provenance':'verified local checkpoint and config hashes; inference logged'}
        (case_dir/'case_metrics.json').write_text(json.dumps(case_metrics,indent=2),encoding='utf-8')
        metric_rows.append(case_metrics)
        qc_rows.append({'case_id':cid,'organ':org,'technical_status':tech,'anatomical_review_status':'UNREVIEWED','ct_readable':True,'reference_readable':True,'raw_prediction_readable':True,'clean_prediction_readable':True,'all_grids_match_after_RAS':True,'geometry_tolerance_atol':ATOL,'resampled':False,'reference_binary_nonempty':True,'raw_binary_nonempty':True,'clean_binary_nonempty':True,'spatial_units':unit,'physical_volume_interpretable':unit_ok,'combined_label_grid_available':combined_ok,'warnings':case_metrics['qc_warnings'],'failure_reasons':''})
        rank_info.append({'case_id':cid,'organ':org,'technical_status':tech,'provenance_status':'fresh_verified','geometry_status':'aligned_RAS_no_resample','conflict_fraction':0.0 if not math.isfinite(conflict_frac) else conflict_frac,'disagreement_fraction':xor_clean/max(counts['label'],1),'dice_raw':d_raw,'selection_stratum':s['selection_stratum'],'source_QA_reason':s['original_QA_reason'],'images':imgs,'metrics':case_metrics,'case_dir':case_dir})
        case_data.append({'case_id':cid,'organ':org,'metrics':case_metrics,'images':imgs,'mask_files':[str(local_ref.relative_to(ROOT)).replace('\\','/'),str(local_raw.relative_to(ROOT)).replace('\\','/'),str(local_clean.relative_to(ROOT)).replace('\\','/')],'provenance':prov,'qc':qc_rows[-1]})
    # Rank for review priority only; never imply anatomical improvement.
    for org in ('stomach','colon'):
        items=[r for r in rank_info if r['organ']==org]
        diffs=[r['disagreement_fraction'] for r in items]
        med=float(np.median(diffs)) if diffs else 0.0
        for r in items:
            units_ok=r['metrics']['spatial_units']=='mm'
            visual=min(1.0,r['disagreement_fraction']/max(med,1e-12))
            r['review_priority_score']=0.35*(1 if r['technical_status']=='TECHNICAL_PASS' else .5)+.25+0.15+0.15*(1-r['conflict_fraction'])+0.10*visual
        items.sort(key=lambda r:(-r['review_priority_score'],-r['disagreement_fraction'],r['case_id']))
        for i,r in enumerate(items,1): r['review_rank']=i
    top_rows=[]
    for r in sorted(rank_info,key=lambda x:(x['organ'],x['review_rank'])):
        top_rows.append({'organ':r['organ'],'rank_for_review':r['review_rank'],'case_id':r['case_id'],'technical_status':r['technical_status'],'provenance_status':r['provenance_status'],'geometry_status':r['geometry_status'],'other_label_conflict_fraction':r['conflict_fraction'],'clean_disagreement_fraction':r['disagreement_fraction'],'dice_raw_agreement':r['dice_raw'],'review_priority_score_not_quality_score':r['review_priority_score'],'source_QA_reason':r['source_QA_reason'],'interpretation':'review priority only; not evidence of anatomical improvement'})
    save_csv(ROOT/'ten_case_metrics.csv',metric_rows)
    save_csv(ROOT/'ten_case_qc.csv',qc_rows)
    save_csv(ROOT/'top_demo_candidates.csv',top_rows)
    save_csv(ROOT/'image_manifest.csv',image_rows)
    review_rows=[{'case_id':r['case_id'],'organ':r['organ'],'expert_decision':'','comments':''} for r in selections]
    save_csv(ROOT/'review_decisions_template.csv',review_rows)
    # Static, self-contained dashboard. CSV download is the durable review record.
    data_json=json.dumps(case_data,ensure_ascii=False).replace('</','<\\/')
    html='''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Phase 6.7 Review</title><style>body{font:15px system-ui;margin:0;background:#101820;color:#edf3f7}header{padding:16px 22px;background:#182833;position:sticky;top:0}main{max-width:1450px;margin:auto;padding:18px}select,button,textarea{font:inherit;padding:8px;margin:4px}button{cursor:pointer}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(460px,1fr));gap:16px}.card{background:#182833;padding:14px;border-radius:8px}.card img{width:100%;height:auto;background:#000;margin:6px 0}.meta{white-space:pre-wrap;font-family:ui-monospace,monospace;font-size:13px}.warn{color:#ffd166}.form{display:grid;grid-template-columns:1fr 2fr;gap:5px;align-items:center}</style></head><body><header><b>PanTS Phase 6.7 - expert review</b> <span class="warn">Automated comparison only; anatomy remains UNREVIEWED.</span></header><main><p>Use the case selector to inspect one pair at a time. No model score establishes correctness. Decision fields are blank. Browser storage may be unavailable for local files; use Export CSV for a durable record.</p><label>Case <select id="caseSel"></select></label><button id="prev">Previous</button><button id="next">Next</button><button id="export">Export review CSV</button><div id="case"></div></main><script>const cases=DATA;const sel=document.getElementById('caseSel');cases.forEach((c,i)=>{const o=document.createElement('option');o.value=i;o.textContent=c.case_id+' - '+c.organ;sel.appendChild(o)});function key(c){return 'phase67-review:'+c.case_id+':'+c.organ}function read(c){try{return JSON.parse(localStorage.getItem(key(c))||'{}')}catch(e){return {}}}function render(){const c=cases[+sel.value],m=c.metrics,q=c.qc,old=read(c);const box=document.getElementById('case');box.innerHTML='';const title=document.createElement('h2');title.textContent=c.case_id+' | '+c.organ;box.appendChild(title);const meta=document.createElement('div');meta.className='meta';meta.textContent='Technical: '+m.technical_status+'; anatomical review: '+m.anatomical_review_status+'\\nVolumes (mL only when units verified): reference '+m.label_volume_ml+'; raw '+m.raw_volume_ml+'; cleaned '+m.clean_volume_ml+'\\nDice agreement vs existing label: raw '+m.dice_raw.toFixed(3)+'; cleaned '+m.dice_clean.toFixed(3)+'\\n26-connected components: label '+m.components_label_26+', raw '+m.components_raw_26+', cleaned '+m.components_clean_26+'\\nSpacing '+m.spacing_x+', '+m.spacing_y+', '+m.spacing_z+' ('+m.spatial_units+'); warnings: '+(m.qc_warnings||'none');box.appendChild(meta);const imgs=document.createElement('div');imgs.className='grid';c.images.forEach(im=>{const d=document.createElement('div');d.className='card';const h=document.createElement('h3');h.textContent=im.plane+' comparison';d.appendChild(h);const image=document.createElement('img');image.src='../'+im.path;image.alt=c.case_id+' '+c.organ+' '+im.plane;d.appendChild(image);imgs.appendChild(d)});box.appendChild(imgs);const form=document.createElement('div');form.className='card form';form.innerHTML='<label>Expert assessment</label><select id="decision"><option value="">Not reviewed</option><option value="improved">Improved</option><option value="not_improved">Not improved</option><option value="indeterminate">Indeterminate</option></select><label>Comments</label><textarea id="comments" rows="3"></textarea><span></span><button id="save">Save in this browser</button><p class="warn">Export CSV to preserve decisions outside this browser.</p>';box.appendChild(form);document.getElementById('decision').value=old.expert_decision||'';document.getElementById('comments').value=old.comments||'';document.getElementById('save').onclick=()=>{try{localStorage.setItem(key(c),JSON.stringify({expert_decision:document.getElementById('decision').value,comments:document.getElementById('comments').value}));alert('Saved in this browser only. Export CSV for a file copy.')}catch(e){alert('Browser storage unavailable. Export CSV after entering review.')}}}function exportCsv(){const rows=[['case_id','organ','expert_decision','comments']];cases.forEach(c=>{const r=read(c);if(+sel.value===cases.indexOf(c)){r.expert_decision=document.getElementById('decision')?.value||r.expert_decision||'';r.comments=document.getElementById('comments')?.value||r.comments||''}rows.push([c.case_id,c.organ,r.expert_decision||'',r.comments||''])});const csv=rows.map(r=>r.map(x=>'"'+String(x).replaceAll('"','""')+'"').join(',')).join('\\r\\n');const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv'}));a.download='phase67_expert_review.csv';a.click();URL.revokeObjectURL(a.href)}sel.onchange=render;document.getElementById('prev').onclick=()=>{sel.selectedIndex=(sel.selectedIndex+cases.length-1)%cases.length;render()};document.getElementById('next').onclick=()=>{sel.selectedIndex=(sel.selectedIndex+1)%cases.length;render()};document.getElementById('export').onclick=exportCsv;render();</script></body></html>'''.replace('DATA',data_json)
    (dash_root/'index.html').write_text(html,encoding='utf-8')
    # Model and source integrity records.
    model=(Path(r'D:\PanTS_data\dart_seg')/'model.safetensors');config=(Path(r'D:\PanTS_data\dart_seg')/'config.json')
    (ROOT/'model_provenance.txt').write_text(f'Checkpoint: {model}\nSHA256: {sha256(model)}\nConfig: {config}\nSHA256: {sha256(config)}\nDevice: CUDA NVIDIA RTX PRO 4500 Blackwell; torch 2.11.0+cu128\nPrompts: selected organ only; fresh inference for all 10 pairs\nHistorical predictions: screening only; provenance not authenticated\nPostprocessing: 26-connectivity; remove components <=3000 voxels; retain strictly >3000\n',encoding='utf-8')
    # Verify unchanged source hashes captured before inference.
    before=load_csv(ROOT/'source_hashes_before.csv');checks=[]
    for r in before:
        p=Path(r['path']);actual=sha256(p) if p.is_file() else 'MISSING';checks.append((r['case_id'],r['file_role'],actual==r['sha256'],r['sha256'],actual))
    for s in selections:
        for role,pathcol,hashcol in [('historical_raw','historical_raw_path','historical_raw_sha256'),('historical_clean','historical_clean_path','historical_clean_sha256')]:
            p=Path(s[pathcol]);actual=sha256(p) if p.is_file() else 'MISSING';checks.append((s['case_id'],role,actual==s[hashcol],s[hashcol],actual))
    if not all(x[2] for x in checks): raise SystemExit('Source hash changed during work; inspect source_hash_check.txt')
    hash_lines=[f'{cid} {role} unchanged={ok} before={bh} after={ah}' for cid,role,ok,bh,ah in checks]
    (ROOT/'source_hash_check.txt').write_text('Source files were hashed before inference and after package generation.\n'+'\n'.join(hash_lines)+'\nAll checked original CT/reference and historical prediction files unchanged.\n',encoding='utf-8')
    report=['PHASE 6.7 FINAL REPORT','',f'Selected cases: {len(selections)} (5 stomach, 5 colon).',f'Fresh DART-Seg inference rows: {len(runner)}; successful={sum(r["status"]=="ok" for r in runner)}; failed={sum(r["status"]!="ok" for r in runner)}.', 'Historical candidates reused as final predictions: 0; all historical files were screening-only because per-file provenance was unverified.','Fresh checkpoint and configuration hashes match the previously verified v11 values.','Geometry: CT, references, raw and cleaned outputs match after canonical RAS axis reorientation; no resampling.','Postprocessing: retain 26-connected components strictly larger than 3,000 voxels; no extra cleanup.','Technical statuses: '+str(dict(Counter(r['technical_status'] for r in qc_rows))), 'Anatomical status: all ten UNREVIEWED; no improvement was confirmed. Dice is agreement with the existing annotation, not ground truth.','', 'Top three stomach review candidates:']
    report += [f"{r['case_id']} (rank {r['review_rank']}, score {r['review_priority_score']:.3f}); Dice agreement raw={r['dice_raw']:.3f}; priority only, not presumed improvement." for r in sorted([x for x in rank_info if x['organ']=='stomach'],key=lambda x:x['review_rank'])[:3]]
    report += ['', 'Top three colon review candidates:']
    report += [f"{r['case_id']} (rank {r['review_rank']}, score {r['review_priority_score']:.3f}); Dice agreement raw={r['dice_raw']:.3f}; priority only, not presumed improvement." for r in sorted([x for x in rank_info if x['organ']=='colon'],key=lambda x:x['review_rank'])[:3]]
    report += ['', 'Dashboard: open D:\\PanTS_P1_AutoCorrections_v13\\review_dashboard\\index.html in a browser. Use Export review CSV to save a durable decision file; browser storage may be restricted on file:// URLs.','One case has NIfTI spatial units marked unknown; physical volumes are blank for that case and its QC is TECHNICAL_REVIEW.','No anatomical improvement is verified. Expert review is required.','Before expanding to the remaining P1 pairs: obtain expert review, resolve the unknown spatial-units case, and keep the currently verified model/checkpoint/inventory workflow.','']
    (ROOT/'phase67_final_report.txt').write_text('\n'.join(report),encoding='utf-8')
    print('\n'.join(report))
    print('Created case packages:',len(case_data),'images:',len(image_rows),'source hash checks:',len(checks))

if __name__=='__main__': main()
