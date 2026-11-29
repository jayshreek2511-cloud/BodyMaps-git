from pathlib import Path
import json,hashlib,csv,datetime
root=Path(r'D:\PanTS_P1_AutoCorrections_v17_CodexAgent\six_case_run_20261124_01')
config=Path(r'D:\PanTS_P1_AutoCorrections_v17_CodexAgent\experiment_config.json')
sha=hashlib.sha256(config.read_bytes()).hexdigest()
cases=[('PanTS_00005444','stomach','P1'),('PanTS_00002532','colon','P1'),('PanTS_00003091','colon','P1'),('PanTS_00000950','stomach','P1'),('PanTS_00001826','stomach','P2'),('PanTS_00008534','colon','P2')]
manifest={'prepared_config_path':str(config),'prepared_config_sha256':sha,'prepared_config_modified':False,'run_output_root':str(root),'data_use_permission_confirmed':True,'official_agent_mcp_used':True,'nninteractive_server_version':'2.7.0','agent_client_version':'2.7.1','official_new_object_accepts_initial_mask':False,'server_lower_level_initial_label_capability_reported':True,'cases':[{'case_id':c,'organ':o,'priority':p,'ct_loaded_and_visualized':True,'prompt_iterations':0,'mask_generated':False,'status':'REVIEW_REQUIRED'} for c,o,p in cases],'inference_runs':0,'candidate_masks_generated':0,'intermediate_masks_generated':0,'gpu_peak_memory_mb':None,'reason_no_inference':'The Codex Agent could not confidently trace target anatomy from the CT views and stopped before prompt/object creation.','filesystem_runtime_note':'Codex subprocess could not start its local filesystem helper; session transcripts remain in case output folders.','viewer_code_changed':False,'viewer_urls_checked':'HTTP status 200 for all six SPA case routes; this does not verify loaded case data, comparison controls, or visual mask switching.'}
(root/'run_manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
urls=[]
for c,o,p in cases: urls.append({'case_id':c,'organ':o,'priority':p,'url':f'http://127.0.0.1:5173/case/{int(c[-5:])}','http_status':200,'verified_scope':'SPA route response only; viewer rendering and Codex mode not verified'})
with (root/'qc'/'viewer_routes.csv').open('w',newline='',encoding='utf-8') as f:
 w=csv.DictWriter(f,fieldnames=urls[0].keys());w.writeheader();w.writerows(urls)
report=(root/'six_case_report.md').read_text(encoding='utf-8')
report=report.replace('The corrected `lineage_comparison.png` panels show both sources separately. Prior v16 nnInteractive outputs were generated from the v16 seed copies, not necessarily the newer full-cohort masks.','The corrected `lineage_comparison.png` panels show both sources separately. Their binary arrays differ after RAS canonicalization for cases 5444 (17,550 XOR voxels), 2532 (2,502), and 3091 (5,241); case 950 is voxel-identical. Prior v16 nnInteractive outputs were generated from the v16 seed copies, not necessarily the newer full-cohort masks. The Agent sessions ran before this lineage discrepancy was detected and their input panel showed the newer full-cohort candidate; because no prompts or masks were produced, no output was created from that mismatch. The v16 seed and full-cohort candidate metrics are both included separately in the QC CSV.')
report=report.replace('The agent session logs and tool call transcripts are under `cases/<case_id>_<organ>/agent_session.log`.','The agent session logs and tool call transcripts are under `cases/<case_id>_<organ>/agent_session.log`. Prepared config SHA-256 and run status are recorded in `run_manifest.json`; the config itself was not changed. Viewer URLs and the limited HTTP check are in `qc/viewer_routes.csv`.')
report += '\n\n## Viewer URLs and verification limit\n\nThe six existing frontend routes returned HTTP 200: `http://127.0.0.1:5173/case/5444`, `/case/2532`, `/case/3091`, `/case/950`, `/case/1826`, and `/case/8534`. This confirms only that the Vite single-page app served each route. No Codex Agent mode was integrated, and no visual browser test of those pages or comparison buttons was performed.\n'
(root/'six_case_report.md').write_text(report,encoding='utf-8')
print('manifest',root/'run_manifest.json')
print('routes',root/'qc'/'viewer_routes.csv')
print('report',root/'six_case_report.md')
print('logs',len(list((root/'cases').glob('*/agent_session.log'))))
print('new_candidate_niftis',len(list((root/'cases').rglob('codex_agent_candidate.nii.gz'))))
