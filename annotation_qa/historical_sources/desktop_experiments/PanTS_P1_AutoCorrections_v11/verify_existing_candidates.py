from __future__ import annotations
import argparse,csv,gc,hashlib,json,sys
from collections import Counter
from pathlib import Path
import numpy as np
import nibabel as nib
from scipy import ndimage
from ct_path_resolver import read_manifest,resolve_ct
from geometry_validator import inspect_nifti,compare_grids,compare_qs
from pants_label_adapter import organ_id

ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v11')
DEFAULT_MANIFEST=Path(r'D:\PanTS_P1_AutoCorrections_v9\remaining_p1\remaining_p1_manifest.csv')
LABELS=Path(r'D:\PanTS_data\labels')
PRIOR_METRICS=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\metrics.csv')
STRUCT=np.ones((3,3,3),dtype=np.uint8)

class ValidationError(Exception):pass

def readcsv(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def sha(path,cache):
    p=Path(path).resolve()
    if p in cache:return cache[p]
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    cache[p]=h.hexdigest();return cache[p]
def load_ras(path):
    img=nib.load(str(path))
    arr=np.asanyarray(img.dataobj)
    if arr.ndim!=3:raise ValidationError(f'expected 3D array, got {arr.shape}')
    orig=nib.orientations.io_orientation(img.affine); ras=nib.orientations.axcodes2ornt(('R','A','S'))
    tr=nib.orientations.ornt_transform(orig,ras)
    arr=nib.orientations.apply_orientation(arr,tr)
    return img,arr

def components(mask):
    _,n=ndimage.label(mask,structure=STRUCT)
    return int(n)
def volume_ml(vox,geom):
    if not geom['unit_scale_to_mm']:return ''
    sp=np.linalg.norm(np.asarray(geom['canonical_affine'])[:3,:3],axis=0)*geom['unit_scale_to_mm']
    return float(vox*np.prod(sp)/1000.0)

def pick_sample(rows,n_each=5):
    picked=[]
    for organ in ('colon','stomach'):
        pool=[r for r in rows if r.get('organ')==organ]
        def sortkey(r):return int(r['case_id'].split('_')[1])
        selected=[]
        for status,want in [('technical_error',3),('suspicious',2)]:
            candidates=sorted((r for r in pool if r.get('original_QA_status')==status),key=sortkey)
            selected.extend(candidates[:want])
        if len(selected)<n_each:
            have={(r['case_id'],r['organ']) for r in selected}
            more=sorted((r for r in pool if (r['case_id'],r['organ']) not in have),key=sortkey)
            selected.extend(more[:n_each-len(selected)])
        picked.extend(selected[:n_each])
    return picked

def validate_pair(row,manifest_map,hash_cache):
    cid,organ=row['case_id'],row['organ']; result={'case_id':cid,'organ':organ,'original_QA_status':row.get('original_QA_status',''),'original_QA_reason':row.get('original_QA_reason',''),'prior_DART_status':row.get('DART_status',''),'prior_DART_message':row.get('DART_message',''),'classification':'','qc_status':'REVIEW','error':'','overlap_other_labels_raw':'{}','overlap_other_labels_clean':'{}'}
    try:
        if organ not in ('colon','stomach'):raise ValidationError(f'unsupported organ {organ}')
        target_id=organ_id(organ,profile='published_pants_v1');result['published_organ_id']=target_id
        ct=resolve_ct(cid,manifest=manifest_map)
        ref=Path(row['existing_annotation_path']);raw=Path(row['raw_prediction_path']);clean=Path(row['postprocessed_prediction_path']);combined=LABELS/cid/'combined_labels.nii.gz'
        for label,p in [('reference',ref),('raw_prediction',raw),('clean_prediction',clean),('combined_labels',combined)]:
            if not p.is_file():
                result['classification']='REQUIRES_REINFERENCE' if label in ('raw_prediction','clean_prediction') else 'MISSING_INPUT'
                raise FileNotFoundError(f'missing {label}: {p}')
        expected_ref=LABELS/cid/'segmentations'/f'{organ}.nii.gz'
        if ref.resolve()!=expected_ref.resolve():raise ValidationError(f'reference path does not match case/organ convention: {ref}')
        geoms={name:inspect_nifti(p) for name,p in [('ct',ct),('reference',ref),('raw',raw),('clean',clean),('combined',combined)]}
        result['ct_path']=str(ct);result['reference_path']=str(ref);result['raw_path']=str(raw);result['clean_path']=str(clean);result['combined_path']=str(combined)
        result['ct_sha256']=sha(ct,hash_cache);result['reference_sha256']=sha(ref,hash_cache);result['combined_sha256']=sha(combined,hash_cache);result['raw_sha256']=sha(raw,hash_cache);result['clean_sha256']=sha(clean,hash_cache)
        result['ct_shape']=json.dumps(geoms['ct']['shape']);result['ct_spacing_native']=json.dumps(geoms['ct']['voxel_spacing_native']);result['ct_unit']=geoms['ct']['spatial_unit'];result['ct_axcodes']=''.join(geoms['ct']['axcodes']);result['qform_sform_diff_max']=max((x['qform_sform_max_abs_diff'] or 0) for x in geoms.values())
        grid_checks={name:compare_grids(geoms['ct'],geoms[name]) for name in ('reference','raw','clean','combined')}
        result['grid_checks']=json.dumps(grid_checks,sort_keys=True)
        qchecks={name:compare_qs(g) for name,g in geoms.items()}
        result['qform_sform_checks']=json.dumps(qchecks,sort_keys=True)
        if any(not x['aligned'] for x in grid_checks.values()):
            result['classification']='GEOMETRY_FAILURE';result['error']='one or more CT-to-mask grids differ';result['qc_status']='FAIL';return result
        if any(v['consistent'] is False for v in qchecks.values()):
            result['classification']='GEOMETRY_FAILURE';result['error']='qform/sform disagree beyond tolerance';result['qc_status']='FAIL';return result
        # Load only after geometry is checked. All arrays are RAS reindexed, never resampled.
        imgs={};arrays={}
        for name,p in [('ct',ct),('reference',ref),('raw',raw),('clean',clean),('combined',combined)]:imgs[name],arrays[name]=load_ras(p)
        masks={name:(np.asarray(arrays[name])>0) for name in ('reference','raw','clean')}
        unique={name:np.unique(arrays[name]) for name in ('reference','raw','clean')}
        result['reference_values']=json.dumps(unique['reference'].tolist());result['raw_values']=json.dumps(unique['raw'].tolist());result['clean_values']=json.dumps(unique['clean'].tolist())
        if any(not set(u.tolist()).issubset({0,1}) for u in unique.values()):
            result['classification']='REVIEW';result['error']='one or more organ masks are not binary 0/1';result['qc_status']='REVIEW'
        # Compute geometry-specific voxel volume only when units are known.
        for name,mask in masks.items():
            n=int(mask.sum());result[f'{name}_voxels']=n;result[f'{name}_volume_ml']=volume_ml(n,geoms['ct']);result[f'{name}_components_26']=components(mask) if n else 0
        combined_arr=np.asarray(arrays['combined']);target=combined_arr==target_id
        result['combined_target_voxels']=int(target.sum());result['reference_combined_intersection_voxels']=int(np.count_nonzero(masks['reference']&target))
        result['reference_equals_combined_target']=bool(np.array_equal(masks['reference'],target))
        result['separate_combined_dice']=float(2*np.count_nonzero(masks['reference']&target)/(masks['reference'].sum()+target.sum())) if masks['reference'].any() or target.any() else ''
        for name in ('raw','clean'):
            counts=Counter(int(v) for v in combined_arr[masks[name]] if int(v) not in (0,target_id))
            top=dict(counts.most_common(12));result[f'overlap_other_labels_{name}']=json.dumps(top,sort_keys=True)
            result[f'overlap_other_labels_{name}_voxels']=sum(top.values()) if len(counts)<=12 else sum(counts.values())
        # Hash remains available for confirmation that originals were never written.
        result['non_target_preservation']='source combined labelmap unchanged; candidate stored separately; overlap reported, no merge applied'
        if result.get('classification')!='REVIEW':
            result['classification']='PROVENANCE_UNKNOWN' # prior run has no per-run checkpoint/input-hash association
            result['error']='prior metrics and outputs exist, but the prior run checkpoint/provenance is not bound to this pair'
            result['qc_status']='REVIEW'
        result['local_current_checkpoint_sha256']='38c85203248cedcfef8fd79b549090c477735eb1d2681d71511b9652516dabb9'
        return result
    except FileNotFoundError as e:
        result['error']=str(e)
        if not result['classification']:result['classification']='MISSING_INPUT'
        result['qc_status']='FAIL';return result
    except Exception as e:
        result['error']=f'{type(e).__name__}: {e}'
        if not result['classification']:result['classification']='REVIEW'
        result['qc_status']='FAIL' if result['classification']=='GEOMETRY_FAILURE' else 'REVIEW';return result
    finally:
        for k in ('arrays','imgs'):
            if k in locals():del locals()[k]
        gc.collect()

def write_rows(path,rows):
    if path.exists():raise FileExistsError(f'refusing overwrite: {path}')
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)

def run(manifest_path,limit=None,all_rows=False):
    manifest_rows=readcsv(manifest_path);mmap=read_manifest(manifest_path)
    selected=manifest_rows if all_rows else pick_sample(manifest_rows,5)
    if limit is not None:selected=selected[:limit]
    if not all_rows and len(selected)!=10:raise RuntimeError(f'expected 10 sample pairs, selected {len(selected)}')
    cache={};out=[]
    for i,row in enumerate(selected,1):
        out.append(validate_pair(row,mmap,cache))
        if i%1==0:print(f'validated {i}/{len(selected)} {row["organ"]}')
    name='existing_candidate_verification.csv' if all_rows else 'existing_candidate_sample10.csv'
    path=ROOT/name;write_rows(path,out)
    counts=Counter(r['classification'] for r in out);qcs=Counter(r['qc_status'] for r in out)
    report=ROOT/('existing_candidate_verification_summary.txt' if all_rows else 'existing_candidate_sample10_summary.txt')
    if report.exists():raise FileExistsError(f'refusing overwrite: {report}')
    report.write_text(f'Rows checked: {len(out)}\nUnique pairs: {len({(r["case_id"],r["organ"]) for r in out})}\nClassification counts: {dict(counts)}\nQC counts: {dict(qcs)}\nAll outputs are existing artifacts; no DART inference was run. Model checkpoint identity for the prior full candidate run is unknown.\n',encoding='utf-8')
    print('classification',dict(counts),'qc',dict(qcs),'csv',path)
    return counts

def main():
    ap=argparse.ArgumentParser(description='Read-only validation of existing P1 DART candidates')
    ap.add_argument('--manifest',type=Path,default=DEFAULT_MANIFEST);ap.add_argument('--limit',type=int);ap.add_argument('--all',action='store_true')
    a=ap.parse_args()
    if a.limit is not None and a.limit<=0:ap.error('--limit must be positive')
    run(a.manifest,a.limit,a.all)
if __name__=='__main__':main()
