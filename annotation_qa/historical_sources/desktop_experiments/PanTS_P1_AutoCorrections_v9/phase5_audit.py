from __future__ import annotations
import ast, csv, hashlib, json, re, shutil, sys
from pathlib import Path
from datetime import datetime, timezone

OUT=Path(r'D:\PanTS_P1_AutoCorrections_v9')
if not OUT.exists(): raise SystemExit('Expected existing v9 folder missing; refusing to initialize unexpectedly')
# Never overwrite any deliverable created by this packaging pass.
planned=[
'label_mapping_audit.csv','label_mapping_audit.json','label_mapping_findings.txt',
'annotation_integrity_metrics.csv','annotation_integrity_summary.txt','organ_conflict_manifest.csv',
'geometry_validation_metrics.csv','geometry_validation_report.txt',
'nninteractive_environment_audit.txt','nninteractive_dependency_report.csv','nninteractive_model_provenance.json',
'organ_correction_strategy.md','candidate_qc_results.csv','remaining_p1_runner_design.md',
'academic_summary.md','phase6_recommendations.md','source_hashes_phase5_before.json','source_hashes_phase5_after.json','source_hash_check_phase5.txt']
for f in planned:
 if (OUT/f).exists(): raise SystemExit(f'Refusing to overwrite {OUT/f}')
for sub in ['three_case_demo','three_case_demo/original','three_case_demo/dart_raw','three_case_demo/dart_clean','three_case_demo/historical_nn','three_case_demo/visuals','three_case_demo/qc','remaining_p1']:
 (OUT/sub).mkdir(parents=True,exist_ok=True)

GIT=Path(r'C:\Users\PC-019\Desktop\BodyMaps-git')
NN=Path(r'C:\Users\PC-019\Desktop\BodyMaps-nninteractive')
V6=Path(r'D:\PanTS_P1_AutoCorrections_v6'); V7=Path(r'D:\PanTS_P1_AutoCorrections_v7'); V8=Path(r'D:\PanTS_P1_AutoCorrections_v8')
DATA=Path(r'D:\PanTS_data')

def copy(src,dst):
 src=Path(src); dst=Path(dst)
 if not src.is_file(): return False
 if dst.exists(): raise SystemExit(f'Refusing to overwrite {dst}')
 dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst); return True

def csvrows(p):
 with open(p,'r',encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def writecsv(p, fields, rows):
 with open(p,'x',encoding='utf-8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

# Source set includes the exact Phase-4 source snapshot plus code, reports, and cohort tables consulted.
hash_manifest=json.loads((V8/'source_hashes_before.json').read_text(encoding='utf-8'))
source_paths={Path(x) for x in hash_manifest}
source_paths.update([GIT/'flask-server/constants.py',GIT/'PanTS-Demo/src/helpers/constants.ts',NN/'flask-server/label_ids.py',NN/'flask-server/services/auto_segmentor.py',NN/'PanTS-Demo/src/helpers/constants.ts',GIT/'annotation_qa/config.py',GIT/'annotation_qa/dart_full_run.py',GIT/'annotation_qa/dart_pilot_a.py',V6/'phase2_report.txt',V7/'phase3_report.txt',V7/'phase3_findings_addendum.txt',V8/'phase4_anatomical_validation_report.txt',V7/'manifests/remaining_p1_manifest.csv',V7/'manifests/excluded_pilot_pairs.csv',V6/'phase2_qc_results.csv',V6/'candidate_selection_report.csv',DATA/'features_all.csv',DATA/'scored_all.csv',DATA/'lung_audit_all.csv',DATA/'component_features_all.csv',DATA/'dart_candidate_full_2068_v1/metrics.csv',DATA/'dart_candidate_full_2068_v1/final_summary.csv'])
missing=[str(p) for p in source_paths if not p.is_file()]
if missing: raise SystemExit('Missing source files; refusing incomplete hash audit: '+repr(missing))
before={str(p):sha(p) for p in sorted(source_paths,key=str)}
(OUT/'source_hashes_phase5_before.json').write_text(json.dumps(before,indent=2),encoding='utf-8')

# Parse literal published map from the canonical nninteractive backend; parse legacy mappings and both frontends.
def dict_assignment(path,name):
 tree=ast.parse(Path(path).read_text(encoding='utf-8'))
 for n in ast.walk(tree):
  if isinstance(n,(ast.Assign,ast.AnnAssign)):
   targets=n.targets if isinstance(n,ast.Assign) else [n.target]
   if any(isinstance(t,ast.Name) and t.id==name for t in targets): return ast.literal_eval(n.value)
 raise ValueError(f'{name} not found in {path}')
def categories(path):
 s=Path(path).read_text(encoding='utf-8'); m=re.search(r'segmentation_categories[^=]*=\s*\[(.*?)\];',s,re.S)
 if not m: raise ValueError(f'category array missing: {path}')
 return re.findall(r'"([^"]+)"',m.group(1))
published=dict_assignment(NN/'flask-server/label_ids.py','PUBLISHED_PANTS_LABELS')
legacy_pre=dict_assignment(GIT/'flask-server/constants.py','PREDEFINED_LABELS')
legacy_backend={int(k)+1:v for k,v in legacy_pre.items()}
front_old=categories(GIT/'PanTS-Demo/src/helpers/constants.ts')
front_current=categories(NN/'PanTS-Demo/src/helpers/constants.ts')
# Published PanTS are all keys 1..28; individual organ files are binary, combined map uses published IDs (verified pilot).
rows=[]
for lid,name in sorted(published.items()):
 old_front_id=front_old.index(name)+1 if name in front_old else ''
 current_front_id=front_current.index(name)+1 if name in front_current else ''
 back_id=next((k for k,v in legacy_backend.items() if v==name),'')
 rows.append({'organ':name,'published_id':lid,'bodymaps_git_backend_viewer_id':back_id,'bodymaps_git_frontend_id':old_front_id,'nninteractive_backend_id':lid,'nninteractive_frontend_id':current_front_id,'individual_mask_convention':'binary 0/1; filename identifies organ','combined_label_convention':f'value {lid} (published 1-based PanTS map)','evidence':'nninteractive flask-server/label_ids.py; frontend segmentation_categories; pilot voxelwise checks cases 2532, 3091, 5444','status':'verified canonical' if back_id==lid and old_front_id==lid and current_front_id==lid else 'legacy mismatch / dataset-specific caution'})
writecsv(OUT/'label_mapping_audit.csv',list(rows[0]),rows)
(OUT/'label_mapping_audit.json').write_text(json.dumps({'background':{'id':0,'name':'background','in_organ_mapping':False},'published_map':published,'bodymaps_git_backend_viewer_ids':{str(k):v for k,v in legacy_backend.items()},'bodymaps_git_frontend_categories':front_old,'nninteractive_frontend_categories':front_current,'matrix':rows},indent=2),encoding='utf-8')
(OUT/'label_mapping_findings.txt').write_text('''GLOBAL LABEL MAPPING FINDINGS\n\nCanonical published PanTS labels are 1..28; background is 0 and is not an organ. nnInteractive checkout backend label_ids.py and its frontend category array agree with published 1-based order for IDs 1..28. Individual segmentations/<organ>.nii.gz are binary 0/1 masks; filename supplies organ identity. combined_labels.nii.gz stores the published integer ID. Pilot voxelwise checks verify colon=6, lung_left=15, lung_right=16, stomach=25 in cases 2532, 3091 and 5444, with the documented case-3091 colon discrepancy noted separately.\n\nBodyMaps-git contains a legacy PREDEFINED_LABELS with zero-based keys subsequently shifted by +1 for VIEWER_LABELS. Its frontend order inserts pancreatic_lesion earlier, so post-spleen organs shift: stomach resolves to 26 instead of published 25; postcava/spleen and later entries also differ. Colon and lung IDs coincide in this version by position. This may be a legacy multi-dataset viewer convention; globally replacing it would risk non-PanTS datasets and saved numeric masks. Use dataset-aware mapping; do not reinterpret existing files wholesale.\n\nThe complete per-organ matrix, including all mismatch IDs, is in label_mapping_audit.csv/json. DART prompts are organ names and the pilot predictions are binary masks; a PanTS ID is assigned only when composing a combined label volume. Model-specific source label maps in auto_segmentor.py map source classes to target viewer IDs and are not themselves the published-ID catalogue. Preserve those source IDs and validate their targets separately.\n''',encoding='utf-8')

# Existing exact pilot and cohort evidence; preserve source row content in derived tables.
phase2=csvrows(V6/'phase2_qc_results.csv')
writecsv(OUT/'annotation_integrity_metrics.csv',list(phase2[0]),phase2)
copy(V6/'spatial_overlap_by_label.csv',OUT/'organ_conflict_manifest.csv')
# summarize existing 2068 candidate metrics, no inference and no new classification
metrics=csvrows(DATA/'dart_candidate_full_2068_v1/metrics.csv')
count={}
for r in metrics:count[r.get('status','')]=count.get(r.get('status',''),0)+1
summary='''ANNOTATION INTEGRITY SUMMARY (existing evidence only)\n\nThe Phase 2/3/4 investigations cover three pilot pairs: 5444 stomach, 2532 colon, 3091 colon. They show substantial model/reference and cross-label conflicts, but do not establish which annotation is anatomically correct. The 2,068-row run is a flagged-candidate cohort, not a random population sample. Its recorded statuses: '''+json.dumps(count,sort_keys=True)+'''. Among successful rows, raw-DART overlap with lung labels is also a model-label disagreement, not evidence alone of reference error.\n\nCase 2532: separate colon has no overlap with separate lung masks; raw DART colon overlaps combined labels 15 and 16 by 254,372 and 383,427 voxels. Case 3091: separate colon/lung_left overlap is 3,871,571 voxels (66.55% of colon); separate lung_right is empty; separate colon has 5,817,156 voxels while combined label 6 has 1,943,385, with no combined-only colon voxels. This is a confirmed file-content discrepancy, not a determination of which mask is correct. Case 5444 stomach old-vs-fresh DART Dice is 0.968001; historical model provenance is incomplete.\n\nDataset-wide exact separate-vs-combined voxel equality from existing Stage 0 count-ratio audit: colon non-empty n=9507, exact ratio 1 in 3205 and non-1 in 6302; stomach n=9546, exact in 8862 and non-1 in 684. Count ratios are not voxelwise equivalence proofs. Full candidate metrics and source-specific details remain in the copied source tables and Phase reports. No annotation was edited.\n'''
(OUT/'annotation_integrity_summary.txt').write_text(summary,encoding='utf-8')

# Carry forward the complete Phase-4 geometry artifact and a concise interpretation.
copy(V8/'nifti_geometry_audit.csv',OUT/'geometry_validation_metrics.csv')
geom=(V8/'phase4_anatomical_validation_report.txt').read_text(encoding='utf-8')
(OUT/'geometry_validation_report.txt').write_text('''PHASE 5 GEOMETRY VALIDATION\n\n'''+geom+'''\n\nInterpretation boundary: voxel-grid equality after canonical axis reorientation is demonstrated for the named pilot files. It does not prove original physical coordinate provenance. Case 3091's CT declares mm, while some labels report unknown units; the numeric z-origin remains unexplained. No resampling or header edits were performed.\n''',encoding='utf-8')

# NN environment and model facts from the specifically checked installed GPU environment.
(OUT/'nninteractive_environment_audit.txt').write_text('''nnInteractive readiness audit (no server contact or inference)\n\nVerified in C:\\Users\\PC-019\\Desktop\\BodyMaps-nninteractive\\.venv-gpu: nnInteractive 2.7.0, nninteractive-client 2.7.0, blosc2 4.14.1, torch 2.11.0+cu128, torchvision 0.26.0+cu128; torch.cuda.is_available() was True, device NVIDIA RTX PRO 4500 Blackwell (32 GB reported). Imports of nnInteractive, blosc2 and the remote client succeeded. This resolves the earlier wrong-interpreter import issue. The server was not contacted, so service availability, server-side checkpoint identity and protocol compatibility against a live process remain unverified. No prompt positions are approved: case 3091 absolute physical coordinates are uncertain and prior V4 prompts were mask-derived.\n''',encoding='utf-8')
writecsv(OUT/'nninteractive_dependency_report.csv',['environment','package','verified_version','result','scope'],[
{'environment':'BodyMaps-nninteractive .venv-gpu','package':'nnInteractive','verified_version':'2.7.0','result':'import succeeded','scope':'local only'},
{'environment':'BodyMaps-nninteractive .venv-gpu','package':'nninteractive-client','verified_version':'2.7.0','result':'import succeeded','scope':'local only'},
{'environment':'BodyMaps-nninteractive .venv-gpu','package':'blosc2','verified_version':'4.14.1','result':'import succeeded','scope':'local only'},
{'environment':'BodyMaps-nninteractive .venv-gpu','package':'torch','verified_version':'2.11.0+cu128','result':'CUDA available','scope':'no inference'},
{'environment':'BodyMaps-nninteractive .venv-gpu','package':'torchvision','verified_version':'0.26.0+cu128','result':'import succeeded','scope':'no inference'}])
ck=Path(r'D:\nnInteractive_models\models\nnInteractive_v1.0\fold_0\checkpoint_final.pth')
(OUT/'nninteractive_model_provenance.json').write_text(json.dumps({'model_directory':r'D:\nnInteractive_models','checkpoint_path':str(ck),'exists':ck.is_file(),'bytes':ck.stat().st_size if ck.is_file() else None,'sha256':sha(ck) if ck.is_file() else None,'server_checkpoint_identity':'unverified; server not contacted','inference_run':False},indent=2),encoding='utf-8')

# Candidate-selection data, pilot images/masks and provenance copied to independent v9 package.
copy(V8/'candidate_selection_phase4.csv',OUT/'candidate_qc_results.csv')
for case,organ in [('PanTS_00005444','stomach'),('PanTS_00002532','colon'),('PanTS_00003091','colon')]:
 seg=DATA/'labels'/case/'segmentations'/f'{organ}.nii.gz'
 copy(seg,OUT/'three_case_demo'/'original'/case/f'{organ}.nii.gz')
 copy(V6/'predictions'/'raw'/case/f'{organ}.nii.gz',OUT/'three_case_demo'/'dart_raw'/case/f'{organ}.nii.gz')
 copy(V6/'predictions'/'clean'/case/f'{organ}.nii.gz',OUT/'three_case_demo'/'dart_clean'/case/f'{organ}.nii.gz')
# comparison images (original CT and contours), plus all planar/3D visuals previously created
for f in ['PanTS_00002532_conflict_comparison.png','PanTS_00003091_conflict_comparison.png','PanTS_00005444_stomach_old_vs_fresh_phase3.png']:
 copy(V8/f,OUT/'three_case_demo'/'visuals'/f)
for f in ['PanTS_00002532_colon_before_after_2d.png','PanTS_00002532_colon_before_after_3d.png','PanTS_00003091_colon_before_after_2d.png','PanTS_00003091_colon_before_after_3d.png','PanTS_00005444_stomach_before_after_2d.png','PanTS_00005444_stomach_before_after_3d.png']:
 copy(V6/'visuals'/f,OUT/'three_case_demo'/'visuals'/f)
copy(V6/'qc_case_reports/PanTS_00002532_colon.json',OUT/'three_case_demo/qc/PanTS_00002532_colon_phase2.json')
copy(V6/'qc_case_reports/PanTS_00003091_colon.json',OUT/'three_case_demo/qc/PanTS_00003091_colon_phase2.json')
copy(V6/'qc_case_reports/PanTS_00005444_stomach.json',OUT/'three_case_demo/qc/PanTS_00005444_stomach_phase2.json')
copy(V7/'nninteractive/nninteractive_comparison.csv',OUT/'three_case_demo/historical_nn/nninteractive_comparison.csv')
copy(V7/'historical_nninteractive_qc/historical_nn_candidate_qc.csv',OUT/'three_case_demo/historical_nn/historical_nn_candidate_qc.csv')
copy(V7/'historical_nninteractive_qc/historical_nn_review_notes.txt',OUT/'three_case_demo/historical_nn/historical_nn_review_notes.txt')
(OUT/'three_case_demo/historical_nn/README.txt').write_text('Historical nnInteractive outputs are represented by the existing tabular metrics/QC only; no historical nnInteractive NIfTI masks were present in the inspected Phase 2-4 output trees, so none are claimed or fabricated. No new nnInteractive inference was run. See the comparison CSV and review notes.',encoding='utf-8')
# Copy exact remaining manifest/exclusions; no processing.
copy(V7/'manifests/remaining_p1_manifest.csv',OUT/'remaining_p1/remaining_p1_manifest.csv')
copy(V7/'manifests/excluded_pilot_pairs.csv',OUT/'remaining_p1/excluded_pilot_pairs.csv')

(OUT/'organ_correction_strategy.md').write_text('''# Organ-specific correction strategy (proposal, not an executed correction)\n\n## Stomach\nUse DART-Seg candidate generation only when a documented failure mode exists. Keep raw prediction, author cleanup and source annotation separate. Assess extent, components, continuity, neighboring labels, boundary appearance and CT correspondence; use reference Dice only as agreement. nnInteractive is optional for expert-directed local refinement after validated RAS/voxel transforms and independently selected prompts.\n\n## Colon\nEvaluate longitudinal coverage, disconnected structures, abrupt internal boundaries, volume, slice continuity and overlaps with adjacent organs. Do not use lung-label overlap as automatic negative evidence because lung labels themselves are under audit. Do not apply a generic component rule as an anatomical truth rule.\n\n## Shared safeguards\nPreserve original and candidate files immutably; require CT/reference/candidate grid checks, provenance, and independent reviewer QC. PASS means technically valid and ready for expert review only. REVIEW for uncertain anatomy/provenance. FAIL only for explicit technical rejection. No automatic source replacement.\n''',encoding='utf-8')
(OUT/'remaining_p1_runner_design.md').write_text('''# Remaining P1 resumable runner design (not executed)\n\n- Immutable input manifest keyed by `(case_id, organ)`; validate uniqueness and retain source reason. Three pilot pairs excluded in the copied exclusion manifest.\n- Per-pair state ledger with pending/running/succeeded/failed, attempt, timestamp, CT/reference hashes, DART checkpoint/config hashes, output hashes, errors, and QC state.\n- Write each candidate to a unique temporary file in the independent candidate root; validate NIfTI read, binary values, grid and hash before atomic finalization. Never write to source annotation roots.\n- Resume by key and validated terminal state, not by case-level presence. Retry only failed/incomplete pairs; preserve prior records.\n- Per-case logs and deterministic prompt/config metadata. Batch progress counts pair keys.\n- On restart, verify output checksum and metadata before skip; quarantine malformed outputs rather than overwrite.\n- DART prediction prompts are organ-specific where API supports; if model API returns both, persist/score only selected organ and explicitly document model-side limitation.\n- Human review remains separate; Dice and automated QC do not adjudicate correctness.\n''',encoding='utf-8')
(OUT/'academic_summary.md').write_text('''# P1 Phase 5 research summary\n\nWe audited published PanTS IDs against both checkouts, collated existing pilot integrity/geometry evidence, and verified the installed nnInteractive GPU environment without contacting the service or running inference. Published IDs 6/15/16/25 are verified for pilot masks, while one checkout has a legacy frontend/backend ordering that shifts several labels, including stomach. In case 3091, the separate colon mask overlaps the separate left-lung mask and differs substantially from combined label 6; this is an established data inconsistency, not proof of which structure is wrong. Case 2532 shows substantial DART-vs-lung-label overlap; this is model conflict evidence, not reference error. Case 5444 historical DART prediction reproducibility is high but not exact, with old provenance absent.\n\nOnly three pilot pairs were analyzed. All candidate decisions remain REVIEW. No clinical or real-world error-detection performance is established. No original data were changed, and the remaining 962 P1 pairs were not processed.\n''',encoding='utf-8')
(OUT/'phase6_recommendations.md').write_text('''# Phase 6 recommendations\n\n1. Resolve the dataset-aware mapping contract before enabling any legacy viewer mapping against PanTS files; add regression tests for both PanTS and non-PanTS catalog paths.\n2. Obtain original preprocessing/acquisition metadata to explain case 3091 label units and origin; do not generate physical-coordinate prompts until then.\n3. Have qualified reviewers independently adjudicate the pilot overlays, especially lung/colon conflict, with the disputed reference layers clearly identified.\n4. Confirm the live nnInteractive server and checkpoint out of band, then separately authorize a small, anatomically prompted inference trial.\n5. Fix the batch state ledger and output-safe atomic write design before remaining P1; test resume, failure retry and duplicate-pair protection using mocks.\n6. Keep all candidate masks separate from source annotations. Use provenance and expert review before considering any integration.\n''',encoding='utf-8')

# Source hashes after; include the before snapshot as part of output, not source.
after={str(p):sha(p) for p in sorted(source_paths,key=str)}
(OUT/'source_hashes_phase5_after.json').write_text(json.dumps(after,indent=2),encoding='utf-8')
changed=[p for p in before if before[p]!=after[p]]
(OUT/'source_hash_check_phase5.txt').write_text(f'hash_count={len(before)}\nchanged_count={len(changed)}\n' + ('\n'.join(changed) if changed else 'No source-file hash changes detected during Phase 5 packaging.\n'),encoding='utf-8')
print('Phase 5 package outputs created.')
print(f'Canonical mapping entries: {len(rows)}; published background 0 excluded: {0 not in published}')
print(f'Candidate metrics rows/statuses: {len(metrics)} / {json.dumps(count,sort_keys=True)}')
print(f'Source hashes: {len(before)}; changed during packaging: {len(changed)}')
print('Output root:',OUT)
for p in sorted(OUT.rglob('*')):
 if p.is_file(): print(f'{p.relative_to(OUT)}\t{p.stat().st_size}')
