import csv,hashlib,json
from pathlib import Path

out=Path('D:/PanTS_P1_AutoCorrections_v19_AnatomicalIdentityAudit')
metrics=json.loads((out/'case_metrics.json').read_text(encoding='utf-8'))
prov=json.loads((out/'segmentation_provenance.json').read_text(encoding='utf-8'))
mapping=json.loads((out/'organ_label_mapping_audit.json').read_text(encoding='utf-8'))
hist=Path('D:/PanTS_P1_AutoCorrections_v16_nninteractive/complete_run/cases')
findings=json.loads(r'''{"05444":["Localized detached foreground and superior acquisition contact; negative trial was retained and reduced 4 to 1 components in both connectivities.","PanTS likely under-labels a portion of visible gastric anatomy. The much larger raw mask broadly follows a gastric shape, with possible distal leakage.","Exact stomach–duodenum boundary and fraction of the raw excess that is anatomically correct. The scan cutoff does not by itself explain an in-field discrepancy."],"02532":["Raw overvolume and major non-target label overlap precede prompting. Inferior boundary contact. Negative trial cleared its targeted pocket but also changed distant foreground and lost inferior boundary contact; rejected.","Some raw posterior gas is likely misassigned, supported by a visible intervening tissue plane and lung-label overlap. PanTS colon is also fragmented and may under-represent in-field bowel.","Whether all major gas pockets belong to bowel or adjacent thoracic anatomy and which raw components should be retained. Neither low attenuation nor lung-label overlap alone resolves identity."],"03091":["Inferior acquisition cutoff, sparse/fragmented raw coverage across visible gas-filled regions, and large raw overlap with lung labels. Both v18 positive trials made broad additions, removed substantial pre-existing foreground, and increased fragmentation; both rejected.","In-field colonic under-segmentation is plausible where tagged contents and the wall course support colon. Some raw and added gas foreground is likely off-target. PanTS target and lung annotations conflict substantially.","Continuity and identity of the large gas spaces. Full bowel course below acquisition is unavailable; independent in-field tracing is required before replacement."],"00950":["52 acquired axial slices at 1.5 mm; stomach contour in the raw mask continues through the inferior boundary. Raw and final are identical.","Coverage and noisy limited views contribute to target/reference discordance. The visible contiguous raw contour may be plausible.","Distal anatomy beyond scan and whether the larger in-field raw contour includes neighboring structures. No reliable focal correction identified."],"01826":["Raw stomach includes detached extra-body foreground and reaches the inferior boundary. Negative trials partially reduced the remote artifact. Conventional largest-component cleanup retained the dominant elongated mask and removed 7,248 voxels.","The dominant elongated region may include distal leakage or label disagreement, supported by its course and substantial duodenum/pancreas label overlap.","Which parts of the elongated in-field structure are stomach, duodenum or adjacent tissue, and how much target is omitted by scan coverage. Cleanup does not establish identity."],"08534":["Raw colon is fragmented and meets the inferior boundary. A positive trial filled a visible left-sided luminal gap and was retained. A negative trial expanded foreground into adjacent gas and was rejected.","Right-sided gas may include off-target foreground, but labels and CT at the interface are ambiguous. The positive trial improved local continuity while substantial right-lung overlap remained.","Right basal gas-space identity, residual components, and missed bowel beyond the inferior edge. The left-sided correction is partial."],"03360":["Raw contour largely follows visible stomach, with a disconnected three-voxel speck; conventional cleanup removed only that speck. Rejected negative trial changed 5,513 voxels.","Some junction or neighboring-label overlap may reflect boundary disagreement.","Distal and gastroesophageal limits require independent review if used beyond a preservation control."],"07350":["Raw and final identical. Three-plane and 3D review showed a plausible large-bowel course. Two components at 6-connectivity, one at 26-connectivity.","Volume disagreement may reflect boundaries or endpoint definition.","Rectal endpoint convention and flexure limits. No focal correction established."],"02628":["Raw and final identical. Overlay broadly follows the visible stomach and the dominant shape is coherent.","Small contour differences may cluster near organ junctions.","Gastroesophageal and pyloric boundary limits. No focal correction established."],"04170":["Raw and final identical. Three-plane and 3D course plausible. Raw is connected while the annotation is fragmented.","Some apparent disagreement may reflect annotation gaps or endpoint definition rather than excessive raw foreground.","Rectal endpoint and flexures. Lack of a focal correction does not establish complete anatomy."]}''')
p1=[p for p in prov if p['phase']=='P1']
pilot=list(csv.DictReader(Path('D:/PanTS_P1_RuntimeBenchmark_20261123/pilot_metrics.csv').open(encoding='utf-8-sig')))
legacy=list(csv.DictReader(Path('D:/PanTS_P1_AutoCorrections_v14/validation/provenance_manifest.csv').open(encoding='utf-8-sig')))
for p in p1:
    old=hist/f"{p['case_id']}_{p['organ']}"/'provenance_and_prompts.json'
    record=json.loads(old.read_text(encoding='utf-8'))
    p['historical_v16_record'].pop('recorded_sources',None)
    p['historical_v16_record']['recorded_input_sha256']=record.get('input_sha256')
    p['historical_v16_record']['checkpoint_identity']=record.get('checkpoint_identity')
    if p['case_id'].endswith('00950'):
        source=next(Path(r['path']) for r in legacy if r['case_id']==p['case_id'] and r['organ']==p['organ'] and r['role']=='clean')
    else:
        source=next(Path(r['dart_clean_prediction_path']) for r in pilot if r['case_id']==p['case_id'] and r['organ']==p['organ'])
    p['historical_v16_record']['resolved_candidate_source']=str(source)
    if source.is_file():
        with source.open('rb') as f:
            p['historical_v16_record']['candidate_source_sha256_matches_record']=hashlib.file_digest(f,'sha256').hexdigest()==record['input_sha256']['candidate']
(out/'segmentation_provenance.json').write_text(json.dumps(prov,indent=2),encoding='utf-8')
cache=Path('D:/PanTS_data/dart_seg/.cache/huggingface/download/dart_seg.py.metadata')
mapping['dartseg']['local_download_revision']=cache.read_text().splitlines()[0]
mapping['dartseg']['verification_scope']='Author-distributed local source, config and prompt bank. The public model file endpoint was unavailable to the browser; no claim of an independent fresh binary download or reproduced GPU run.'
(out/'organ_label_mapping_audit.json').write_text(json.dumps(mapping,indent=2),encoding='utf-8')
methods={'05444':'nnInteractive correction','08534':'nnInteractive partial correction','01826':'Conventional component cleanup','03360':'Conventional component cleanup'}
categories={
    '05444':'scan truncation; fragmentation; potential original annotation error; suspected distal leakage',
    '02532':'scan truncation; suspected incorrect initial anatomy; unwanted nnInteractive changes; unresolved anatomical identity',
    '03091':'scan truncation; suspected in-field missing anatomy; fragmentation; conflicting original labels; unwanted nnInteractive changes; unresolved anatomical identity',
    '00950':'scan truncation; unresolved in-field boundary',
    '01826':'scan truncation; incorrect detached initial foreground; fragmentation; suspected distal leakage; unresolved anatomical identity',
    '08534':'scan truncation; in-field missing anatomy; fragmentation; unwanted rejected nnInteractive changes; unresolved right-sided identity',
    '03360':'isolated initial fragmentation; unwanted rejected nnInteractive changes',
    '07350':'preservation control; mild connectivity-dependent fragmentation',
    '02628':'preservation control',
    '04170':'preservation control; potential original annotation gaps',
}
qc=[]
for p in prov:
    cid,organ,phase=(p[k] for k in ('case_id','organ','phase'))
    stages=metrics[cid];raw=stages['raw'];final=stages['v18']; key=cid[-5:]
    confirmed,suspected,unresolved=findings[key]
    value=lambda stage:stage['overlap'][organ]['dice_with_annotation']
    def top(m):
        pairs=[(name,d) for name,d in m['overlap'].items() if name!=organ and d['intersection_voxels']]
        return '; '.join(f"{k} {x['intersection_voxels']:,} ({x['percent_candidate_overlap']:.1f}%)"
                         for k,x in sorted(pairs,key=lambda q:(-q[1]['intersection_voxels'],q[0]))[:5]) or 'None'
    qc.append(dict(case_id=cid,phase=phase,organ=organ,status='REVIEW_REQUIRED',retained_method=methods.get(key,'Unchanged DartSeg'),
                   categories=categories[key],label_mapping_error_found=False,
                   confirmed=confirmed,suspected=suspected,unresolved=unresolved,
                   raw_ml=raw['volume_ml'],v18_ml=final['volume_ml'],raw_annotation_dice=value(raw),v18_annotation_dice=value(final),
                   raw_components_6=raw['components_6'],raw_components_26=raw['components_26'],
                   v18_components_6=final['components_6'],v18_components_26=final['components_26'],
                   v18_added=final['added_vs_raw'],v18_removed=final['removed_vs_raw'],
                   raw_top_non_target=top(raw),v18_top_non_target=top(final),
                   raw_axial_low=raw['edge_z_low'],raw_axial_high=raw['edge_z_high'],
                   v18_axial_low=final['edge_z_low'],v18_axial_high=final['edge_z_high']))
qc.sort(key=lambda row: row['phase'])
with (out/'casewise_root_cause_summary.csv').open('w',newline='',encoding='utf-8') as f:
    writer=csv.DictWriter(f,fieldnames=list(qc[0]));writer.writeheader();writer.writerows(qc)
def save(name,lines):
    (out/name).write_text('\n'.join(lines)+'\n',encoding='utf-8')
plan=[
'# Proposed next experiment', '',
'Run a preregistered, paired comparison of current whole-volume prompting and a region-constrained edit on the same exported inputs. Do this in a new experiment only after independent anatomical review.', '',
'1. Have two readers independently trace the organ and nearby structures through the proposed correction region in three planes. Mark visible lumen or wall, trusted incoming and outgoing boundaries, adjacent organs, ambiguous gas pockets and acquisition cut planes. Resolve disagreements or leave the ROI unscored.',
'2. Start with a left-colon gap ROI in 08534 as the positive test and a genuinely verified non-target pocket in 2532 as the negative test. Use 03360 and 02628 as preservation controls, and reserve 03091 as a difficult holdout until its gas-space identity is reviewed. Treat 5444 and 950 as coverage and annotation-uncertainty cases.',
'3. Compare the existing raw baseline, a reviewed local edit, the current whole-volume prompt result and an nnInteractive result restricted to the correction ROI. Include image context around the ROI for inference. Permit output changes only in the prespecified editable core. Require exact equality outside the core and preserve valid disconnected bowel segments.',
'4. Place positive lines along adjudicated missing bowel and negative lines in verified non-target anatomy. Inspect every prompt in multiple planes and stop a trial if it crosses a verified wall or deletes trusted foreground. Apply overlap safeguards against independently verified adjacent anatomy. Use discordant PanTS labels as review alerts rather than absolute exclusion masks.',
'5. Use blinded CT-based review as the primary outcome. Record recovered or removed adjudicated error voxels, unchanged outside-ROI voxels, verified non-target overlap, 6- and 26-connectivity, boundary continuity, and prompt/runtime costs. Report annotation Dice as a secondary agreement metric. Keep all masks and reason codes reviewable.',
'6. If the seed lacks reliable anchors or covers the wrong structure extensively, compare a separate anatomically validated initial-mask strategy in the ROI, such as an independently verified model seed or a reader-defined seed. Do not use whole-volume prompting as rescue on an untrusted seed by default.',
'', 'This audit did not implement or run the proposed experiment.'
]
save('proposed_next_correction_methodology.md',plan)
excluded=[(p['case_id'],k) for p in prov for k,v in p['annotation_geometry'].items() if v['status']=='excluded']
geometry_verified=sum(v['status']=='lossless canonical match' for p in prov for v in p['annotation_geometry'].values())
report=['# v19 anatomical identity and root-cause audit','','All audited v18 candidates remain REVIEW_REQUIRED. No masks were edited and no new inference ran.','',
'## Findings','',
'**No label-conversion error was found in the traced v18 path.** PanTS publishes colon 6 and stomach 25. The DartSeg checkpoint used by the cohort runner selects text-embedding rows by name and returns independent boolean masks. The runner saves the selected named mask. The separate multiclass extraction example uses colon 6 and stomach 18, but that example is outside the named-prompt path. [Published PanTS class map](https://github.com/MrGiovanni/PanTS/blob/main/data/README.md) · [DART paper](https://arxiv.org/abs/2610.27605) · [Mapping evidence](organ_label_mapping_audit.json)','',
'**The difficult cases primarily expose errors or uncertainty in the seed, compounded by nonlocal interactive updates.** Several P1 and P2 seeds already contain extensive CT regions with uncertain identity, overlap conflicting organ labels, or omit likely in-field bowel. Thin tissue planes and luminal continuity matter more than intensity alone. Truncated coverage precludes whole-organ assessment in multiple hard cases. Some prompts recovered the intended local region but also removed existing foreground or expanded into other regions. Binary masks and the available source code cannot establish which learned model feature or training-domain effect caused a given failure. Native 2 mm patch processing is a plausible contributor to thin-wall ambiguity, rather than a demonstrated cause.','',
'**The controls primarily establish preservation.** P4 and P3 colon preserved the raw masks. P3 stomach and P2 stomach retained conventional component cleanup. The P1 5444 and P2 8534 successes were localized and do not establish whole-organ anatomical accuracy.','',
'## Provenance and measurement','',
'All ten stored initial masks matched the exact raw manifest sources after lossless orientation to RAS. The provenance file records CT and mask paths, SHA-256 digests, voxel values, geometry and historical v16 input hashes. Only the four P1 cases have archived historical v16 outputs.','',
f'Checked {geometry_verified} per-case PanTS annotation grids before overlap calculation. Exclusions: {excluded or "none"}. The CSV records every paired label, including zero overlap, and ranks the five largest non-target labels by intersection. Because PanTS organ labels can overlap one another, percentages must not be added. Dice reports agreement with the compared label. Baseline deltas are measured against the actual v16 seed for v16 and the raw seed for v18. Axial RAS low and high faces correspond to inferior and superior, respectively.','',
'### Historical seed comparisons','',
'| Case | Historical seed vs. raw added / removed | Matches v18 manifest postprocessed mask |',
'|---|---:|---|']
for p in p1:
    d=p['v16_seed_vs_v18_raw']
    report.append(f"| {p['case_id']} | {d['added_vs_raw']:,} / {d['removed_vs_raw']:,} | {d['exact_match_to_v18_manifest_postprocessed']} |")
report+=['','The v16 runner used the benchmark clean outputs for 5444, 2532 and 3091, and the v14 provenance clean source for 950. The 5444 historical seed differs from both the v18 raw and v18 manifest postprocessed masks. Three of four cases changed seed between v16 and v18, so cross-version differences are confounded by seed choice.','',
'## Case findings','']
for row in qc:
    cid=row['case_id'];organ=row['organ']; stages=metrics[cid]
    panels=f"panels/{cid}_{organ}"
    report += [f"### {cid} — {organ} ({row['phase']})",'',f"**Retained action** · {row['retained_method']}.",
               '',f"**Confirmed** · {row['confirmed']}",'',f"**Suspected** · {row['suspected']}",'',f"**Unresolved** · {row['unresolved']}",'',
               f"Raw → final: {row['raw_ml']:.2f} → {row['v18_ml']:.2f} mL; target Dice {row['raw_annotation_dice']:.4f} → {row['v18_annotation_dice']:.4f}; "
               f"components (6 / 26) {row['raw_components_6']} / {row['raw_components_26']} → {row['v18_components_6']} / {row['v18_components_26']}; "
               f"added {row['v18_added']:,}, removed {row['v18_removed']:,}.",
               '',f"Raw leading non-target overlaps: {row['raw_top_non_target']}.",f"Final leading non-target overlaps: {row['v18_top_non_target']}.",'']
    if 'v16' in stages:
        n=stages['v16']
        report.append(f"Historical v16 measured {n['volume_ml']:.2f} mL in {n['components_6']} / {n['components_26']} components and added {n['added_vs_baseline']:,}, removed {n['removed_vs_baseline']:,} versus its own seed.")
    for stage,n in stages.items():
        if 'rejected' in stage:
            target_dice=n['overlap'][organ]['dice_with_annotation']
            report.append(f"Rejected stage `{stage}` added {n['added_vs_raw']:,} and removed {n['removed_vs_raw']:,} voxels versus raw, with {n['components_6']} / {n['components_26']} components and target Dice {target_dice:.4f}.")
    report += ['',f"[Target-only CT]({panels}/target_only_2d_1.png) · [Matched 3D]({panels}/target_only_3d.png) · [Additions and removals]({panels}/added_removed_2d_1.png) · [3D changes]({panels}/added_removed_3d.png)",'']
dis=metrics['PanTS_00003091']['original']['overlap']
gas=metrics['PanTS_00003091']['trial02_rejected_REVIEW_REQUIRED']['overlap']
gst=metrics['PanTS_00005444']['raw']['overlap']['stomach']
report+=['## Review interpretation','',
         f"PanTS 03091 colon itself overlaps the left lung label at {dis['lung_left']['intersection_voxels']:,} voxels and the right lung label at {dis['lung_right']['intersection_voxels']:,} voxels. This is direct evidence of a label conflict, whose anatomical explanation remains unresolved. A rule that removes every lung-label intersection could discard valid colon. Assess adjoining compartments on CT before enforcing exclusions.",
         '', f"03091 trial 02 reached Dice 0.7941 yet overlapped {sum(gas[k]['intersection_voxels'] for k in ('lung_left','lung_right')):,} lung-label voxels when counted by label. It raised fragmentation from 25 / 23 to 104 / 33 and removed 435,326 raw voxels. These facts weigh against retaining the trial despite the higher score.",
         '', f"In 05444, raw DartSeg contains {gst['intersection_voxels']:,} of {gst['annotation_voxels']:,} annotated stomach voxels. The large raw-to-annotation ratio therefore reflects coverage of very different amounts of foreground, with little annotation foreground omitted by DartSeg. The panel evidence supports under-annotation as a hypothesis, with the distal contour still unresolved.",
         '', 'The panels use fixed slice indices per comparison, display target outlines only, and use shared physical limits and camera angles for 3D within each case. Added and removed voxels are separate rows and use each refinement’s actual baseline. Supplemental focused slices are stored with the matching panels.',
         '', '## Recommended next experiment','',
         'Test a prespecified, anatomically adjudicated ROI with strict outside-ROI preservation against the same raw seed and the same prompt in an unconstrained run. Audit local benefit and collateral damage independently. [Protocol](proposed_next_correction_methodology.md)',
         '', '[Complete overlap table](anatomical_overlap_metrics.csv) · [Case summary](casewise_root_cause_summary.csv) · [Provenance](segmentation_provenance.json)']
save('root_cause_report.md',report)
print('Written three audit reports. Geometry exclusions:',excluded)
