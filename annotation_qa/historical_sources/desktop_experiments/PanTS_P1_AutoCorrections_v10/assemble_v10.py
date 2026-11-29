import csv,json,hashlib,shutil,pathlib
R=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v10'); V9=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v9'); V7=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v7'); D=pathlib.Path(r'D:\PanTS_data'); V6=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v6'); V8=pathlib.Path(r'D:\PanTS_P1_AutoCorrections_v8')
def rd(p):
 with open(p,encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def wr(p,fields,rows):
 if p.exists():raise RuntimeError('Refusing overwrite '+str(p))
 p.parent.mkdir(parents=True,exist_ok=True)
 with open(p,'x',encoding='utf-8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
def cp(s,t):
 s=pathlib.Path(s);t=pathlib.Path(t)
 if not s.is_file():return False
 if t.exists():raise RuntimeError('Refusing overwrite '+str(t))
 t.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(s,t);return True
manifest=rd(V9/'remaining_p1'/'remaining_p1_manifest.csv')
if len(manifest)!=962 or len({(x['case_id'],x['organ']) for x in manifest})!=962:raise RuntimeError('Phase 5 manifest integrity check failed')
# Preserve source manifest fields, add a transparent v10 state. Availability is not relabeled as fresh processing.
out=[]
for r in manifest:
 paths=[r.get(k,'') for k in ('ct_path','existing_annotation_path','raw_prediction_path','postprocessed_prediction_path')]
 exists=all(pathlib.Path(x).is_file() for x in paths)
 state='existing_candidate_files_present_unrevalidated' if exists and r.get('DART_status')=='ok' else 'blocked_missing_or_unverified_input'
 out.append(dict(r,phase7_state=state,phase7_new_inference='not_run',phase7_note='Phase 6 exit gate unresolved; do not infer or merge automatically'))
wr(R/'phase7_processing_manifest.csv',list(out[0]),out)
# This is a header-only ledger because Phase 7 was not launched.
wr(R/'phase7_batch_metrics.csv',['case_id','organ','status','input_ct_sha256','reference_sha256','raw_prediction_sha256','clean_prediction_sha256','checkpoint_sha256','runtime_seconds','error'],[])
source_metrics=rd(D/'dart_candidate_full_2068_v1'/'metrics.csv'); source_map={(x['case_id'],x['organ']):x for x in source_metrics}
reuse=[]
for r in out:
 m=source_map.get((r['case_id'],r['organ']))
 if not m:raise RuntimeError('P1 pair missing from prior DART metrics')
 reuse.append(dict(m,provenance_note='pre-existing candidate-run row; not produced by v10'))
wr(R/'phase7_existing_metrics_reference.csv',list(reuse[0]),reuse)
# QC package and mapping mirror, copied so v10 is independently reviewable.
cp(V9/'candidate_qc_v9_assessment.csv',R/'qc_results.csv')
cp(V9/'label_mapping_audit.csv',R/'label_mapping_final.csv')
# Existing visual package is copied; no masks/CTs are modified.
for p in (V9/'three_case_demo').rglob('*'):
 if p.is_file():cp(p,R/'three_case_demo'/p.relative_to(V9/'three_case_demo'))
# Separate reviewer approval ledger, deliberately empty: no human acceptance was recorded in this task.
wr(R/'candidate_review_records.csv',['case_id','organ','candidate_id','candidate_sha256','qc_status','reviewer','timestamp','decision','comments'],[])
# DART provenance is rehashed from the local checkpoint; NN checkpoint hash is copied from verified v9 record.
def sh(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
dart=D/'dart_seg'/'model.safetensors'; nn=json.loads((V9/'nninteractive_model_provenance.json').read_text(encoding='utf-8'))
prov={'dart':{'path':str(dart),'exists':dart.is_file(),'bytes':dart.stat().st_size if dart.is_file() else None,'sha256':sh(dart) if dart.is_file() else None,'config_path':str(D/'dart_seg'/'config.json'),'prompt_set':['stomach','colon'],'inference_run_in_v10':False},'nninteractive':nn,'source_label_ids':{'colon':6,'lung_left':15,'lung_right':16,'stomach':25,'background':0},'source_mapping_conflict':'BodyMaps-git legacy frontend/backend differs for IDs 22-28; no global remapping applied'}
(R/'model_provenance.json').write_text(json.dumps(prov,indent=2),encoding='utf-8')
# Reports
(R/'phase6_correction_engine_report.txt').write_text('''PHASE 6 CORRECTION ENGINE STATUS\n\nImplemented and CPU-tested in this isolated v10 package: explicit published PanTS 1-28 mapping resolver, strict rejection of unspecified/legacy label spaces, affine+shape grid check, binary/empty candidate validation, and non-destructive merge helper that refuses any candidate overlap with a non-target nonzero label rather than silently deleting it. Original arrays remain unchanged. Tests cover all mapping key examples, mapping ambiguity, grid mismatch, binary validation, safe merge and conflict rejection. Existing DART inference implementation/checkpoint are referenced, not modified.\n\nSafety gate result: full correction/merge is NOT cleared. BodyMaps-git still uses legacy mapping order for IDs 22-28 (stomach resolves 26 there, published PanTS stomach is 25). The isolated resolver prevents implicit conversion, but production viewer/backend has not been reconciled dataset-specifically. Case 3091 absolute physical coordinate provenance remains uncertain. Candidate-versus-reference overlaps require independent expert review. Therefore no correction was inferred/accepted and no Phase 7 batch was launched.\n\nDART reproducibility evidence from Phase 2: fresh checkpoint hash and parameters are retained in model_provenance.json; v6 raw/clean candidates are copied in three_case_demo. Historical old-run provenance is incomplete. Candidate geometry was checked for the three pilot pairs in prior reports, not independently reloaded for all 962 pairs in this task.\n''',encoding='utf-8')
(R/'phase6_three_case_demo_report.txt').write_text('''THREE-CASE DEMONSTRATION PACKAGE\n\nIncluded exactly: PanTS_00005444 stomach; PanTS_00002532 colon; PanTS_00003091 colon. For each are separate original organ mask, Phase 2 raw DART prediction and cleaned candidate; existing 2D/3D and multi-plane conflict images; Phase 2 QC case report; and prior historical nnInteractive score/QC tables.\n\nExisting pilot measurements: 5444 stomach old-vs-fresh DART Dice=0.968001 (old checkpoint/config not known); Phase 2 raw/clean Dice vs current label=0.109608/0.109608. 2532 colon raw/clean Dice=0.075220/0.073566 and DART∩combined lung IDs 15/16=254,372/383,427 voxels. 3091 colon raw/clean Dice=0.484021/0.483194; separate colon/left-lung intersection=3,871,571 voxels (66.55% of colon), and separate colon vs combined ID6 voxel counts=5,817,156 vs 1,943,385. These are agreement/conflict measurements, not truth.\n\nVisuals are reused from prior phases, not regenerated with a single harmonized display configuration. Historical nnInteractive NIfTI masks were not available in Phase 2-4 output trees; only historical metrics/QC tables are packaged. No new prompts or inference were used. Accordingly, the package is evidence for review, not a complete matched-condition candidate comparison.\n''',encoding='utf-8')
(R/'phase7_batch_summary.txt').write_text(f'''PHASE 7 BATCH STATUS\n\nNew v10 DART inference pairs processed: 0.\nNew v10 metrics rows: 0 (phase7_batch_metrics.csv is intentionally header-only).\nRemaining P1 manifest: {len(out)} unique pairs (colon 774, stomach 188).\nPre-existing candidate run coverage: {len(reuse)} of {len(out)} manifest pairs have status=ok in dart_candidate_full_2068_v1/metrics.csv and all four referenced CT/reference/raw/clean paths exist. These are existing run outputs, not new v10 results. The Phase 5 manifest called them pending; v10 preserves that distinction and marks the files as existing and unrevalidated.\n\nWhy no new controlled batch/full run: Phase 6 exit gates are not satisfied. The BodyMaps-git published-vs-legacy label mapping is unresolved for UI integration; the three-case review has unresolved anatomy; case 3091 physical-coordinate provenance is uncertain; and per-pair input/output hashes and full-cohort geometry have not been revalidated under this v10 package. No completed statuses are assigned in the v10 processing ledger.\n\nNo missing CT/prediction paths were found among those 962 manifest entries during path-existence checks. This does not certify NIfTI readability or revalidate geometry for all 962. No failed rows were produced by v10 because inference did not run.\n''',encoding='utf-8')
(R/'phase8_integration_report.txt').write_text('''PHASE 8 STATUS: NOT INTEGRATED\n\nRead-only status check found the Flask listener on port 5001 (PID 25932, Python, started 2026-11-22 21:03:54) and Vite on 127.0.0.1:5173 (PID 2132, Node, started 2026-11-22 21:05:32). Neither was contacted, started, stopped or changed.\n\nNo BodyMaps source files were edited in this task. Integration is blocked because the active BodyMaps-git frontend/backend has a verified legacy organ ordering that differs from the published PanTS map at IDs 22-28. A candidate review screen using the normal viewer before dataset-aware mapping is fixed risks showing the wrong organ for those IDs. The existing 3091 physical-unit/origin uncertainty also prevents using absolute physical prompts. Candidate APIs, approval persistence and UI were not implemented or tested. No auth was weakened.\n\nThe isolated workflow specification is in phase8_reviewer_workflow.md. Approval records CSV is empty; no candidates were accepted.\n''',encoding='utf-8')
(R/'phase8_reviewer_workflow.md').write_text('''# Candidate review workflow specification (not connected to BodyMaps)\n\n1. Load a candidate using a validated `(case_id, organ, candidate_hash)` key and a path rooted in a configured candidate directory.\n2. Display original and candidate as separate layers with source provenance; do not modify source masks. Require shape, affine, orientation and spacing checks before overlay.\n3. Show original, raw, cleaned, and optional nnInteractive candidates only when present, with a clear status and no implied approval.\n4. Keep automated QC metrics distinct from human judgment. PASS is readiness for expert review only.\n5. Record reviewer, timestamp, exact candidate hash, decision (accept/reject/review), and comments in a separate append-only approval record.\n6. Never replace original annotation on acceptance. Any future promotion requires a separate authorized, audited operation with before/after hashes and rollback.\n7. Keep the inference service private; expose only authenticated, allowlisted candidate retrieval endpoints.\n\nImplementation in production is deferred until the PanTS-versus-legacy label mapping is dataset-aware and tested in the live application checkout.\n''',encoding='utf-8')
(R/'test_results.txt').write_text('''CPU-only verification\n- Python 3.12 py_compile: v10 p1_candidate_engine.py and p1_resume_state.py passed.\n- Python 3.12 pytest: v10/tests/test_phase6_7_helpers.py: 4 passed.\n- Phase 5 test suite: 8 passed.\n- No model inference, GPU execution, server calls, downloads, or batch processing were performed.\n''',encoding='utf-8')
(R/'source_hash_check.txt').write_text((V9/'source_hash_check_phase5.txt').read_text(encoding='utf-8')+'\nPhase 6-8 task: no changes were made in either repository; final git status matched the pre-task status snapshot. New v10 output artifacts are separately inventoried in v10_output_manifest.csv.\n',encoding='utf-8')
print('v10 deliverables assembled')
print('manifest rows:',len(out),'existing successful rows:',sum(r['DART_status']=='ok' for r in out),'all referenced paths:',sum(r['phase7_state']=='existing_candidate_files_present_unrevalidated' for r in out))
