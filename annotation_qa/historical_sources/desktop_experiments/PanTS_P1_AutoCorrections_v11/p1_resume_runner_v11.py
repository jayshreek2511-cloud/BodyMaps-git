"""Resumable, audit-first P1 DART stage wrapper. Defaults to dry-run; never edits source data."""
from __future__ import annotations
import argparse, csv, hashlib, json, subprocess, sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
DEFAULT_MANIFEST=Path(r"D:\PanTS_P1_AutoCorrections_v9\remaining_p1\remaining_p1_manifest.csv")
DEFAULT_LABELS=Path(r"D:\PanTS_data\labels")
DART_RUNNER=Path(r"C:\Users\PC-019\Desktop\BodyMaps-git\annotation_qa\dart_full_run.py")
INVENTORY=Path(r"D:\PanTS_data\full_pantsmini_inventory_verified\dataset_inventory.csv")
MODEL=Path(r"D:\PanTS_data\dart_seg")

class PreflightError(ValueError): pass

def sha256_file(path: Path) -> str:
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def validate_manifest_rows(rows):
    required={'case_id','organ','ct_path','existing_annotation_path','raw_prediction_path','postprocessed_prediction_path'}
    seen=set(); out=[]
    for source in rows:
        missing=required-set(source)
        if missing: raise PreflightError(f'manifest missing columns: {sorted(missing)}')
        row=dict(source); cid=row['case_id'].strip(); organ=row['organ'].strip().lower()
        if not cid.startswith('PanTS_') or not cid[6:].isdigit() or organ not in {'stomach','colon'}:
            raise PreflightError(f'invalid pair: {cid!r}/{organ!r}')
        key=(cid,organ)
        if key in seen: raise PreflightError(f'duplicate pair: {cid}|{organ}')
        seen.add(key); row['case_id']=cid; row['organ']=organ; row['pair_key']=f'{cid}|{organ}'; out.append(row)
    return out

def read_manifest(path: Path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f); return validate_manifest_rows(reader)

def resumable_complete(state_row, output_path: Path):
    """Existing outputs do not count as complete without matching recorded hash."""
    p=Path(output_path)
    if not state_row or state_row.get('status')!='completed' or not p.is_file(): return False
    expected=str(state_row.get('output_sha256','')).strip()
    return bool(expected and sha256_file(p)==expected)

def preflight_row(row, labels_root: Path):
    """Validate inference inputs separately from historical candidate artifacts."""
    import nibabel as nib
    import numpy as np
    from ct_path_resolver import resolve_ct
    from geometry_validator import inspect_nifti, compare_grids
    from pants_label_adapter import organ_id
    cid,organ=row['case_id'],row['organ']; label_id=organ_id(organ,profile='published_pants_v1')
    ct=None; ref=Path(row['existing_annotation_path']); paths={}; reasons=[]; candidate_reasons=[]
    try:
        ct=resolve_ct(cid,manifest={cid:{'ct_path':row['ct_path']}}); paths['ct']=ct
        if not ref.is_file(): raise PreflightError(f'missing reference: {ref}')
        paths['reference']=ref
        ci,ri=inspect_nifti(ct),inspect_nifti(ref)
        grid=compare_grids(ci,ri)
        if not grid['aligned']: raise PreflightError(f'selected CT/reference grid mismatch: {grid}')
        if not grid['units_trustworthy']: reasons.append('CT/reference spatial-unit metadata is unknown; voxel-grid affine values agree')
        arrays={'reference':np.asarray(nib.load(str(ref)).dataobj)}
        if not set(np.unique(arrays['reference']).tolist()).issubset({0,1}): raise PreflightError('reference mask is not binary')
        candidate_status='verified_existing'
        if reasons:
            candidate_status='provenance_unknown'; candidate_reasons.extend(reasons)
        for name,field in [('raw','raw_prediction_path'),('clean','postprocessed_prediction_path')]:
            path=Path(row[field])
            if not path.is_file():
                candidate_status='missing_input'; candidate_reasons.append(f'missing existing {name} prediction: {path}'); continue
            paths[name]=path; info=inspect_nifti(path); cg=compare_grids(ci,info)
            arr=np.asarray(nib.load(str(path)).dataobj)
            if not cg['aligned']:
                candidate_status='review'; candidate_reasons.append(f'existing {name} prediction grid mismatch: {cg}'); continue
            if not set(np.unique(arr).tolist()).issubset({0,1}):
                candidate_status='review'; candidate_reasons.append(f'existing {name} prediction is not binary'); continue
            arrays[name]=arr
        combined=Path(labels_root)/cid/'combined_labels.nii.gz'
        if combined.is_file():
            comp=compare_grids(ci,inspect_nifti(combined))
            if not comp['aligned']:
                candidate_status='review'; candidate_reasons.append('combined labelmap not on CT grid; non-target comparison unavailable')
        else:
            candidate_status='missing_input'; candidate_reasons.append('combined labelmap missing; non-target comparison unavailable')
        if not row.get('checkpoint_sha256'):
            if candidate_status=='verified_existing': candidate_status='provenance_unknown'
            if candidate_status=='provenance_unknown': candidate_reasons.append('historical prediction provenance is not bound to this manifest row')
        detail={'ct_grid':ci,'reference_grid':ri,'ct_reference_grid_check':grid,
                'published_organ_id':label_id,'reference_voxels':int(np.count_nonzero(arrays['reference']))}
        hashes={name:sha256_file(path) for name,path in paths.items()}
        return {'case_id':cid,'organ':organ,'pair_key':row['pair_key'],'status':'ready',
                'reason':'; '.join(reasons),'existing_candidate_status':candidate_status,
                'existing_candidate_reason':'; '.join(candidate_reasons),'ct_path':str(ct),
                'reference_path':str(ref),'raw_path':str(paths.get('raw','')),'clean_path':str(paths.get('clean','')),
                'published_organ_id':label_id,'ct_sha256':hashes.get('ct',''),
                'reference_sha256':hashes.get('reference',''),'raw_sha256':hashes.get('raw',''),
                'clean_sha256':hashes.get('clean',''),'details_json':json.dumps(detail,separators=(',',':'))}
    except Exception as exc:
        return {'case_id':cid,'organ':organ,'pair_key':row['pair_key'],'status':'failed',
                'reason':f'{type(exc).__name__}: {exc}','existing_candidate_status':'unknown',
                'existing_candidate_reason':'preflight failed','ct_path':str(ct or row.get('ct_path','')),
                'reference_path':str(ref),'raw_path':str(row.get('raw_prediction_path','')),
                'clean_path':str(row.get('postprocessed_prediction_path','')),
                'published_organ_id':label_id,'ct_sha256':'','reference_sha256':'','raw_sha256':'','clean_sha256':'','details_json':'{}'}

def write_rows(path: Path, rows):
    if path.exists(): raise FileExistsError(f'refusing to overwrite: {path}')
    path.parent.mkdir(parents=True,exist_ok=True)
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)

def select_pairs_for_attempt(rows, status_by_pair, *, retry_failed=False):
    failed={'error','grid_mismatch','ct_unavailable'}
    if retry_failed:
        return [r for r in rows if status_by_pair.get((r['case_id'],r['organ'])) in failed]
    return [r for r in rows if (r['case_id'],r['organ']) not in status_by_pair]

def read_attempt_status(attempt_dirs):
    status={}
    for attempt in sorted(attempt_dirs):
        metrics=attempt/'dart_stage'/'metrics.csv'
        if not metrics.is_file(): continue
        with metrics.open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f): status[(row.get('case_id',''),row.get('organ',''))]=row.get('status','')
    return status

def sync_state(out: Path, rows, attempt_dirs):
    """Derive state from the latest attempt and validate every successful raw NIfTI."""
    import nibabel as nib
    import numpy as np
    from geometry_validator import inspect_nifti, compare_grids
    latest={}
    for attempt in sorted(attempt_dirs):
        metrics=attempt/'dart_stage'/'metrics.csv'
        if not metrics.is_file(): continue
        with metrics.open(encoding='utf-8-sig',newline='') as f:
            for m in csv.DictReader(f): latest[(m.get('case_id',''),m.get('organ',''))]=(m,attempt/'dart_stage')
    state=[]
    for src in rows:
        key=(src['case_id'],src['organ']); item=latest.get(key)
        status='pending'; msg='no metric row yet'; output=Path(''); digest=''; checkpoint=sha256_file(MODEL/'model.safetensors')
        if item:
            m,stage=item; output=stage/'raw'/key[0]/f'{key[1]}.nii.gz'; msg=m.get('message','')
            if m.get('status')=='ok' and output.is_file():
                try:
                    if not compare_grids(inspect_nifti(Path(src['ct_path'])),inspect_nifti(output))['aligned']:
                        raise ValueError('output grid mismatch')
                    arr=np.asarray(nib.load(str(output)).dataobj)
                    if not set(np.unique(arr).tolist()).issubset({0,1}): raise ValueError('output is not binary')
                    status='completed'; digest=sha256_file(output); msg='reopened, binary, grid-checked and hashed'
                except Exception as exc: status='failed'; msg=f'output validation failed: {type(exc).__name__}: {exc}'
            elif m.get('status') in {'not_assessable','prediction_empty'}:
                status='review'; msg=m.get('status','')+(': '+msg if msg else '')
                if output.is_file(): digest=sha256_file(output)
            elif m.get('status') in {'error','grid_mismatch','ct_unavailable'}:
                status='failed'; msg=m.get('status','')+(': '+msg if msg else '')
        state.append({'case_id':key[0],'organ':key[1],'pair_key':key[0]+'|'+key[1],
                      'status':status,'message':msg,'output_path':str(output) if output.is_file() else '',
                      'output_sha256':digest,'checkpoint_sha256':checkpoint})
    dest=out/'state.csv'; tmp=out/'state.csv.tmp'
    fields=['case_id','organ','pair_key','status','message','output_path','output_sha256','checkpoint_sha256']
    with tmp.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(state); f.flush()
    tmp.replace(dest)
    return len(state)

def main(argv=None):
    ap=argparse.ArgumentParser(description='P1 audit-first resumable DART stage; dry-run is default')
    ap.add_argument('--manifest',type=Path,default=DEFAULT_MANIFEST); ap.add_argument('--labels-root',type=Path,default=DEFAULT_LABELS)
    ap.add_argument('--out',type=Path,required=True); ap.add_argument('--limit',type=int)
    ap.add_argument('--mode',choices=('dry-run','run-dart'),default='dry-run'); ap.add_argument('--resume',action='store_true')
    ap.add_argument('--retry-failed',action='store_true',help='run only failed pairs in a separate new attempt directory; requires --resume')
    ap.add_argument('--confirm-full-p1',action='store_true',help='required before executing over 100 selected pairs')
    a=ap.parse_args(argv)
    if a.limit is not None and a.limit<=0: ap.error('--limit must be positive')
    if a.retry_failed and not a.resume: ap.error('--retry-failed requires --resume')
    rows=read_manifest(a.manifest); rows=rows[:a.limit] if a.limit else rows
    if len(rows)>100 and a.mode=='run-dart' and not a.confirm_full_p1: ap.error('over 100 pairs: pass --confirm-full-p1 explicitly')
    out=Path(a.out)
    if out.exists() and not a.resume: raise FileExistsError(f'output exists; use --resume or new path: {out}')
    if not out.exists(): out.mkdir(parents=True)
    if a.mode=='dry-run':
        pre=[preflight_row(r,a.labels_root) for r in rows]
        pf=out/'preflight.csv'; n=1
        while pf.exists(): n+=1; pf=out/f'preflight_resume_{n}.csv'
        write_rows(pf,pre)
        existing_counts={}
        for x in pre: existing_counts[x.get('existing_candidate_status','unknown')]=existing_counts.get(x.get('existing_candidate_status','unknown'),0)+1
        print(f'P1 pairs selected={len(rows)}; CT/reference ready={sum(x["status"]=="ready" for x in pre)}; '
              f'preflight failures={sum(x["status"]=="failed" for x in pre)}; prior-candidate classes={existing_counts}')
        return 0 if all(x['status']!='failed' for x in pre) else 2
    attempts_root=out/'attempts'; attempts=sorted([p for p in attempts_root.glob('attempt_*') if p.is_dir()]) if attempts_root.exists() else []
    if a.resume and not attempts: raise FileNotFoundError('--resume requested but no attempt directory exists')
    status_by_pair=read_attempt_status(attempts)
    if a.retry_failed:
        selected=select_pairs_for_attempt(rows,status_by_pair,retry_failed=True)
        if not selected:
            print('No failed case-organ pairs are eligible for retry; no inference started.')
            sync_state(out,rows,attempts); return 0
        numbers=[int(x.name.split('_')[1]) for x in attempts if x.name.split('_')[-1].isdigit()]
        next_number=max(numbers,default=0)+1
        attempt=attempts_root/f'attempt_{next_number:03d}'
        while attempt.exists():
            next_number+=1; attempt=attempts_root/f'attempt_{next_number:03d}'
    elif a.resume:
        selected=select_pairs_for_attempt(rows,status_by_pair)
        if not selected:
            print('All selected pairs already have metric rows; no duplicate inference started.')
            sync_state(out,rows,attempts); return 0
        attempt=attempts[-1]
    else:
        selected=rows
        attempts_root.mkdir(parents=True,exist_ok=True)
        attempt=attempts_root/'attempt_001'
        if attempt.exists(): raise FileExistsError(f'attempt already exists: {attempt}')
    pre=[preflight_row(r,a.labels_root) for r in selected]
    print(f'P1 pairs selected for this attempt={len(selected)}; CT/reference ready={sum(x["status"]=="ready" for x in pre)}; failed={sum(x["status"]=="failed" for x in pre)}')
    if any(x['status']!='ready' for x in pre): raise PreflightError('selected CT/reference preflight failed; no DART inference started')
    root_candidates={Path(r['ct_path']).parent.parent.resolve() for r in selected}
    if len(root_candidates)!=1: raise PreflightError('CT paths do not share one supported case-root; no inference started')
    ct_root=next(iter(root_candidates)); attempts_root.mkdir(parents=True,exist_ok=True); attempt.mkdir(parents=True,exist_ok=True)
    # Exclusive input filenames allow resume calls without overwriting prior attempt inputs.
    serial=1
    while (attempt/f'cases_{serial:03d}.csv').exists() or (attempt/f'ct_stream_status_{serial:03d}.csv').exists(): serial+=1
    cases_csv=attempt/f'cases_{serial:03d}.csv'; status_csv=attempt/f'ct_stream_status_{serial:03d}.csv'
    with cases_csv.open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['case_id','organ']); w.writeheader(); w.writerows({'case_id':r['case_id'],'organ':r['organ']} for r in selected)
    from geometry_validator import inspect_nifti, compare_grids
    case_status={}
    for r in selected:
        cid=r['case_id']
        if cid in case_status: continue
        ct_info=inspect_nifti(Path(r['ct_path']))
        for organ in ('stomach','colon'):
            ref_path=Path(a.labels_root)/cid/'segmentations'/f'{organ}.nii.gz'
            if not ref_path.is_file(): raise PreflightError(f'missing {organ} reference needed for case-level CT status: {ref_path}')
            if not compare_grids(ct_info,inspect_nifti(ref_path))['aligned']:
                raise PreflightError(f'CT does not match both organ references for {cid}; no DART call')
        case_status[cid]={'ct_path':r['ct_path'],'geometry_status':'ras_grid_matches_stomach_and_colon'}
    with status_csv.open('x',encoding='utf-8',newline='') as f:
        fields=['case_id','status','ct_path','geometry_status','message']; w=csv.DictWriter(f,fieldnames=fields); w.writeheader()
        for cid,x in sorted(case_status.items()): w.writerow({'case_id':cid,'status':'reused_verified','ct_path':x['ct_path'],'geometry_status':x['geometry_status'],'message':'preflight checked both organ grids'})
    dart_out=attempt/'dart_stage'; cmd=[sys.executable,str(DART_RUNNER),'--cases-file',str(cases_csv),'--ct-stream-status',str(status_csv),'--ct-root',str(ct_root),'--inventory',str(INVENTORY),'--labels-root',str(a.labels_root),'--model-dir',str(MODEL),'--out',str(dart_out)]
    if a.resume and dart_out.exists(): cmd.append('--resume')
    prov={'checkpoint_path':str(MODEL/'model.safetensors'),'checkpoint_sha256':sha256_file(MODEL/'model.safetensors'),'config_sha256':sha256_file(MODEL/'config.json'),'prompt_organs':sorted({r['organ'] for r in selected}),'source_manifest':str(a.manifest),'pairs':len(selected),'attempt':attempt.name}
    prov_path=attempt/'run_provenance.json'
    if prov_path.exists(): raise FileExistsError(f'refusing to overwrite provenance: {prov_path}')
    prov_path.write_text(json.dumps(prov,indent=2),encoding='utf-8')
    result=subprocess.run(cmd,check=False).returncode
    attempt_dirs=sorted([p for p in attempts_root.glob('attempt_*') if p.is_dir()])
    tracked=sync_state(out,rows,attempt_dirs)
    print(f'Pair state refreshed for {tracked} selected manifest pairs in {out / "state.csv"}')
    return result

if __name__=='__main__': raise SystemExit(main())
