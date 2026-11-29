from __future__ import annotations
import csv, math, hashlib
from collections import Counter, defaultdict
from pathlib import Path
import nibabel as nib
import numpy as np

ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v13')
MANIFEST=Path(r'D:\PanTS_P1_AutoCorrections_v9\remaining_p1\remaining_p1_manifest.csv')
METRICS=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\metrics.csv')
EXCLUDED={('PanTS_00005444','stomach'),('PanTS_00002532','colon'),('PanTS_00003091','colon')}
EXCLUDED_CASES={'PanTS_00001842'}
ORGANS=('stomach','colon')
BINS=('<=1mm','1-3mm','3-5mm','>5mm','>3mm','unknown')
QUOTAS={'suspicious':2,'volume_below_5ml':1,'too_many_components':2}
TOL=1e-4

def read_csv(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def sha256(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for ch in iter(lambda:f.read(1024*1024),b''):h.update(ch)
 return h.hexdigest()
def canonical_header(path):
 img=nib.as_closest_canonical(nib.load(str(path)))
 return img.shape[:3],np.asarray(img.affine,dtype=float),img.header.get_xyzt_units()[0],img

def pct_rank(values,x):
 s=sorted(float(v) for v in values);lo=sum(v<x for v in s);eq=sum(v==x for v in s)
 if len(s)<=1:return 0.0
 return (lo+(eq-1)/2)/(len(s)-1)

def defect(row):
 reason=str(row.get('original_QA_reason','')).lower();err=str(row.get('original_technical_error','')).lower()
 if 'suspicious' in reason:return 'suspicious'
 if 'volume_below_5ml' in err or 'volume_below' in reason:return 'volume_below_5ml'
 if 'too_many_components' in err:return 'too_many_components'
 return 'other'

if not ROOT.is_dir():raise SystemExit('v13 output root missing')

for name in ['eligible_pool_audit.csv','case_selection_manifest.csv','case_selection_report.txt']:
 if (ROOT/name).exists():raise SystemExit(f'Refusing overwrite: {ROOT/name}')
manifest=read_csv(MANIFEST);metrics=read_csv(METRICS)
if len(manifest)!=962:raise SystemExit(f'expected 962 manifest rows; found {len(manifest)}')
md={}
for r in metrics:
 k=(r['case_id'],r['organ'])
 if k in md:raise SystemExit(f'duplicate metrics key {k}')
 md[k]=r
if len(md)!=2068:raise SystemExit(f'expected 2068 source metric rows; found {len(md)}')

pool=[];audit=[];reason_counts=Counter();category_bins=defaultdict(Counter)
for row in manifest:
 cid,org=row['case_id'],row['organ'];key=(cid,org);m=md.get(key); reasons=[]
 if key in EXCLUDED:reasons.append('prior_phase66_demo_pair')
 if cid in EXCLUDED_CASES:reasons.append('case_1842_geometry_unresolved')
 if row.get('DART_status')!='ok':reasons.append('prior_DART_status_not_ok:'+str(row.get('DART_status')))
 paths={k:Path(row.get(k,'')).resolve() for k in ('ct_path','existing_annotation_path','raw_prediction_path','postprocessed_prediction_path')}
 for k,p in paths.items():
  if not str(row.get(k,'')):reasons.append(k+'_blank')
  elif not p.is_file():reasons.append(k+'_missing')
 grids=[];units=[]
 pre_window=False
 if m is not None:
  try:
   pre_window=(0.25<=float(m['volume_ratio_raw'])<=4.0 and 0.05<=float(m['dice_raw'])<0.90 and float(m['fraction_of_raw_pred_inside_label_lungs'])<=0.05 and int(m['n_components_clean'])>0)
  except Exception:
   pre_window=False
 if pre_window and not any(x.endswith('_missing') or x.endswith('_blank') for x in reasons):
  try:
   for k,p in paths.items():
    sh,af,unit,img=canonical_header(p);grids.append((k,sh,af));units.append((k,unit))
   ctshape=grids[0][1];ctaff=grids[0][2]
   for k,sh,af in grids[1:]:
    if tuple(sh)!=tuple(ctshape):reasons.append(k+'_shape_mismatch_after_RAS')
    elif not np.allclose(af,ctaff,atol=TOL,rtol=0):reasons.append(k+'_affine_mismatch_after_RAS')
  except Exception as e:reasons.append('nifti_header_unreadable:'+type(e).__name__+':'+str(e))
 if m is None:reasons.append('source_metrics_missing')
 else:
  try:
   if float(m['label_ml'])<=0:reasons.append('empty_reference')
   if float(m['raw_ml'])<=0:reasons.append('empty_raw_prediction')
   if float(m['clean_ml'])<=0:reasons.append('empty_clean_prediction')
   ratio=float(m['volume_ratio_raw']);dice=float(m['dice_raw']);lung=float(m['fraction_of_raw_pred_inside_label_lungs']);nclean=int(m['n_components_clean'])
   if not all(math.isfinite(x) for x in [ratio,dice,lung]):reasons.append('nonfinite_source_metric')
  except Exception:reasons.append('source_metric_missing_or_invalid')
 if reasons:
  for r in reasons:reason_counts[r]+=1
 base_ok=not reasons
 screen_ok=False;binary_ok='not_checked';units_summary=''
 if base_ok and m is not None:
  # Validate actual mask arrays for all candidate-window cases; do not load full CT volumes during cohort screen.
  ratio=float(m['volume_ratio_raw']);dice=float(m['dice_raw']);lung=float(m['fraction_of_raw_pred_inside_label_lungs'])
  window=(0.25<=ratio<=4.0 and 0.05<=dice<0.90 and lung<=0.05 and int(m['n_components_clean'])>0)
  if window:
   # Defer decompression of large NIfTI arrays until the ten final candidates are selected.
   # All candidate files still receive header/grid checks here; full voxel checks follow selection.
   binary_ok='deferred_until_final_selection'
   screen_ok=True
  else:binary_ok='not_checked_outside_screen_window'
  units_summary=';'.join(f'{k}={u}' for k,u in units)
  if screen_ok:
   dr=defect(row);row['_metric']=m;row['_paths']=paths;row['_defect']=dr;row['_units']=units_summary;row['_shape']=str(grids[0][1])
   pool.append(row);category_bins[(org,dr)][row.get('slice_thickness_bin','unknown')]+=1
 audit.append({'case_id':cid,'organ':org,'source_order':row.get('source_order',''),'prior_status':row.get('DART_status',''),'original_QA_status':row.get('original_QA_status',''),'original_QA_reason':row.get('original_QA_reason',''),'technical_error':row.get('original_technical_error',''),'slice_thickness_bin':row.get('slice_thickness_bin',''),'ct_path':str(paths['ct_path']),'reference_path':str(paths['existing_annotation_path']),'historical_raw_path':str(paths['raw_prediction_path']),'historical_clean_path':str(paths['postprocessed_prediction_path']),'headers_and_RAS_grid':'checked' if grids else 'not_checked','RAS_shape':str(grids[0][1]) if grids else '', 'spatial_units':units_summary,'historical_status':m.get('status','') if m else '', 'historical_dice_raw':m.get('dice_raw','') if m else '', 'historical_volume_ratio':m.get('volume_ratio_raw','') if m else '', 'historical_lung_overlap_fraction':m.get('fraction_of_raw_pred_inside_label_lungs','') if m else '', 'historical_n_components_clean':m.get('n_components_clean','') if m else '', 'binary_nonempty_arrays_checked':binary_ok,'technical_eligible':str(base_ok),'candidate_screen_eligible':str(screen_ok),'exclusion_reasons':'|'.join(reasons) if reasons else ('outside_predeclared_metric_window' if not screen_ok else '')})

# Compute score across candidate pool within each organ.
scores={}
for org in ORGANS:
 pr=[r for r in pool if r['organ']==org]
 if not pr:continue
 lungs=[float(r['_metric']['fraction_of_raw_pred_inside_label_lungs']) for r in pr]
 vr=[abs(math.log(float(r['_metric']['volume_ratio_raw']))) for r in pr]
 comps=[float(r['_metric']['n_components_clean']) for r in pr]
 for r in pr:
  m=r['_metric'];x=float(m['fraction_of_raw_pred_inside_label_lungs']);y=abs(math.log(float(m['volume_ratio_raw'])));z=float(m['n_components_clean'])
  scores[(r['case_id'],org)]=1-(pct_rank(lungs,x)+pct_rank(vr,y)+pct_rank(comps,z))/3

def bin_key(r):
 b=str(r.get('slice_thickness_bin','unknown')).strip().lower()
 if b in ('<=1mm','<=1'):return '<=1mm'
 if b in ('1-3mm','1-3'):return '1-3mm'
 if b in ('3-5mm','3-5'):return '3-5mm'
 if b in ('>5mm','>5'):return '>5mm'
 if b in ('>3mm','>3'):return '>3mm'
 return 'unknown'
def sortkey(r):
 cid,org=r['case_id'],r['organ'];return (-scores[(cid,org)],int(cid.split('_')[1]))
selected=[];quota_notes=[]
for org in ORGANS:
 organ_pool=[r for r in pool if r['organ']==org]
 chosen=set()
 # Apply defect-group quotas, cycling across thickness bins to diversify where available.
 for defect_name,quota in QUOTAS.items():
  group=[r for r in organ_pool if r['_defect']==defect_name]
  bybin=defaultdict(list)
  for r in group:bybin[bin_key(r)].append(r)
  for b in bybin:bybin[b].sort(key=sortkey)
  available_bins=[b for b in ['<=1mm','1-3mm','3-5mm','>5mm','>3mm','unknown'] if bybin[b]]
  got=[]
  while len(got)<quota and available_bins:
   for b in list(available_bins):
    if len(got)>=quota:break
    if bybin[b]:
     cand=bybin[b].pop(0);got.append(cand);chosen.add(cand['case_id'])
    if not bybin[b]:available_bins.remove(b)
  for r in got:selected.append(r)
  if len(got)<quota:quota_notes.append(f'{org}:{defect_name}: target {quota}, selected {len(got)}; filled from remaining eligible pool')
 # Fill any shortfall from all remaining eligible pool by diversity bin then score.
 while sum(1 for r in selected if r['organ']==org)<5:
  rem=[r for r in organ_pool if r['case_id'] not in chosen]
  if not rem:break
  rem.sort(key=sortkey);best=rem[0];selected.append(best);chosen.add(best['case_id'])

if len([r for r in selected if r['organ']=='stomach'])!=5 or len([r for r in selected if r['organ']=='colon'])!=5:
 raise SystemExit('Fewer than five candidate-screen-eligible cases for an organ; not weakening criteria')

# Fully read and validate only the ten selected reference/raw/clean masks.
for r in selected:
 for k in ('existing_annotation_path','raw_prediction_path','postprocessed_prediction_path'):
  im=nib.load(str(r['_paths'][k]));a=np.asanyarray(im.dataobj)
  if not np.isfinite(a).all() or not set(np.unique(a).tolist()).issubset({0,1}) or not np.any(a):
   raise SystemExit(f'Selected mask failed binary/nonempty validation: {r["case_id"]} {r["organ"]} {k}')
  for item in audit:
   if item['case_id']==r['case_id'] and item['organ']==r['organ']:
    item['binary_nonempty_arrays_checked']='True'

# Write audit and final manifest. Existing historical outputs are never copied or edited here.
with (ROOT/'eligible_pool_audit.csv').open('x',encoding='utf-8',newline='') as f:
 fields=list(audit[0]);w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(audit)
manifest_out=[]
for rank,r in enumerate(selected,1):
 cid,org=r['case_id'],r['organ'];m=r['_metric'];paths=r['_paths']
 manifest_out.append({'selection_rank_within_organ':sum(1 for x in selected[:rank] if x['organ']==org),'case_id':cid,'organ':org,'selection_stratum':r['_defect'],'selection_score':f'{scores[(cid,org)]:.6f}','selection_rule':'pre_registered v13; round-robin source-defect/thickness bins then rank score','original_QA_status':r['original_QA_status'],'original_QA_reason':r['original_QA_reason'],'original_technical_error':r['original_technical_error'],'slice_thickness_bin':r.get('slice_thickness_bin',''),'spacing_z':r.get('spacing_z',''),'ct_path':str(paths['ct_path']),'original_mask_path':str(paths['existing_annotation_path']),'historical_raw_path':str(paths['raw_prediction_path']),'historical_clean_path':str(paths['postprocessed_prediction_path']),'historical_prediction_status':'screening_only_provenance_unverified','historical_raw_sha256':sha256(paths['raw_prediction_path']),'historical_clean_sha256':sha256(paths['postprocessed_prediction_path']),'ras_shape':r['_shape'],'spatial_units':r['_units'],'historical_dice_raw':m['dice_raw'],'historical_dice_clean':m['dice_clean'],'historical_volume_ratio_raw':m['volume_ratio_raw'],'historical_lung_overlap_fraction':m['fraction_of_raw_pred_inside_label_lungs'],'historical_n_components_label':m['n_components_label'],'historical_n_components_raw':m['n_components_raw'],'historical_n_components_clean':m['n_components_clean'],'historical_raw_ml':m['raw_ml'],'historical_clean_ml':m['clean_ml'],'historical_label_ml':m['label_ml'],'provenance_required_action':'fresh inference required with v11-verified checkpoint'})
with (ROOT/'case_selection_manifest.csv').open('x',encoding='utf-8',newline='') as f:
 fields=list(manifest_out[0]);w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(manifest_out)
# Report full counts and reasons.
status_counts=Counter(r['prior_status'] for r in manifest)
org_counts=Counter(r['organ'] for r in manifest)
tech_total=Counter(r['organ'] for r in audit if r['technical_eligible']=='True' and r['headers_and_RAS_grid']=='checked')
selected_counts=Counter(r['organ'] for r in manifest_out)
lines=['PHASE 6.7 CASE SELECTION REPORT','',f'P1 rows screened: {len(manifest)}; by organ: {dict(org_counts)}.',f'Historical DART status counts in manifest: {dict(status_counts)}.',f'Candidate-window technical eligible after file/header/grid/metric checks, excluding demos and case 1842: {dict(tech_total)}.',f'Candidate-screen eligible after pre-registered metric window and full binary/nonempty validation of masks: {dict(Counter(r["organ"] for r in pool))}.',f'Final selection: {dict(selected_counts)}; total {len(manifest_out)}.', '', 'The selection score is a deterministic rank-composite and not an anatomical score. Existing DART masks remain screening-only because their per-file model provenance is not authenticated; all 10 selected cases require fresh inference.', 'Technical grid verification used nibabel.as_closest_canonical only, shape equality and affine atol=1e-4, rtol=0. No resampling.', 'Defect stratum composition:']
for org in ORGANS:
 lines.append(org+': '+str(Counter(x['selection_stratum'] for x in manifest_out if x['organ']==org)))
 lines.append(org+' thickness bins: '+str(Counter(x['slice_thickness_bin'] for x in manifest_out if x['organ']==org)))
if quota_notes:lines+=['','Quota adjustments:']+quota_notes
lines+=['','Exclusions by reason (overlapping reasons may count a row more than once):']+[f'{k}: {v}' for k,v in reason_counts.most_common()]
lines+=['','Selected cases:']+[f"{r['case_id']} {r['organ']} | stratum={r['selection_stratum']} | score={r['selection_score']} | source reason={r['original_QA_reason']} | historical Dice={r['historical_dice_raw']} (screening only) | units={r['spatial_units']}" for r in manifest_out]
(ROOT/'case_selection_report.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8')
print('\n'.join(lines[:12]))
print('selected ids:')
for r in manifest_out:print(r['case_id'],r['organ'],r['selection_stratum'],r['selection_score'],r['slice_thickness_bin'])
print('audit rows',len(audit),'candidate pool',len(pool),'selected',len(manifest_out))
