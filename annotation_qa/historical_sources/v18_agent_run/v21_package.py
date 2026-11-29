import csv,json,hashlib,shutil,time
from pathlib import Path
import nibabel as nib
import numpy as np
from v19_audit import canon,mask,describe,dice,bbox,draw_2d,draw_3d

root=Path('D:/PanTS_P1_AutoCorrections_v21_ExpandedFiveCasePilot')
work=Path('.v18-synthetic-mcp-run/v21')
notes={n['case_id']:n for n in json.loads(r'''[{"center":[60,143,391],"note":"Raw follows part of the left upper abdominal contour but also encloses a separate inferior edge component. The region of disagreement abuts a heterogeneous contrast-bright structure and adjacent soft tissue. Across CT planes I could not trace its wall and continuity confidently enough to prescribe a stomach addition or removal. Raw inferior face contact limits interpretation of the detached inferior segment.","status":"BLOCKED_FOR_EXPERT_REVIEW","review_seconds":230,"case_id":"PanTS_00004155","retained":"initial","decision":"Preserve the raw seed; neither the local defect nor an anatomically defensible editable ROI could be established."},{"center":[71,224,121],"note":"Raw includes recognizable pelvic and peripheral bowel but also thick-slice upper-left gas-containing foreground and several intervening clusters. The superior chamber could be gastric or splenic-flexure lumen; the wall and connections are insufficiently resolved at 5 mm axial spacing to draw a defensible exclusion. Neither target mask touches an acquisition face.","status":"BLOCKED_FOR_EXPERT_REVIEW","review_seconds":29,"case_id":"PanTS_00005279","retained":"initial","decision":"Preserve the raw seed; neither the local defect nor an anatomically defensible editable ROI could be established."},{"center":[88,267,291],"overview":[30,218,300],"note":"Dominant upper abdominal mask follows a gas/fluid stomach silhouette. The selected anterior pelvic component is separated by many slices and cannot be continuous gastric lumen. Remaining mid-abdominal detached components and the distal gastric boundary were not edited. No baseline target touches an acquisition face.","status":"PROMPTED","review_seconds":239,"case_id":"PanTS_00003911","retained":"constrained","decision":"Provisional ROI-constrained nnInteractive correction. Detached pelvic foreground removed; the upper contour remained identical and the ROI introduced no boundary transitions. Unrestricted output rejected for broad extra changes.","prompt":{"wall_seconds":6.779,"axis":0,"positive":false,"points":[[88,267,260],[88,267,291],[88,267,311]],"response":["prompt #1: negative scribble in axis0=88, 52 px long\nline: 100% inside the current mask; intensity along the line median 47 (5-95%: 23.2 to 68.4)\nchange: +2,628 / -53,983 voxels\n360,551 voxels (1.4e+03 ml)\nbbox (half-open): axis0 18-79, axis1 117-345, axis2 81-405\nconnected components: 4 (largest 100%; sizes 359,876, 491, 169, 15)\nintensity inside: median 100 (5-95%: -989 to 181)\nwarning: axis0: empty slices inside the object at 45-69 (object split along axis0)\nwarning: axis2: empty slices inside the object at 99-100, 114-144 (object split along axis2)"],"mcp_seconds":0.92}},{"center":[174,201,53],"overview":[177,217,115],"note":"The right-sided gas-filled bowel contour has a visible lateral underfill notch within a continuous lumen. A targeted positive attempt filled it. The much larger left-sided gas-space disagreement remains uncertain; inferior acquisition contact precludes tracing the full colon. No inference extension outside the CT was attempted.","status":"PROMPTED","review_seconds":61,"case_id":"PanTS_00002974","retained":"initial","decision":"Both predictions rejected. The target notch filled, but the restrained mask terminates sharply along the box face and creates new transitions across ROI faces. The unrestricted output also changes substantial foreground elsewhere. Preserve the raw seed.","prompt":{"wall_seconds":1.953,"axis":0,"positive":true,"points":[[174,190,51],[174,201,53],[174,213,54]],"response":["prompt #1: positive scribble in axis0=174, 24 px long\nline: 0% inside the current mask; intensity along the line median -999 (5-95%: -999 to -972)\nchange: +110,874 / -50,318 voxels\n1,395,743 voxels (682 ml)\nbbox (half-open): axis0 24-214, axis1 118-316, axis2 45-413\nconnected components: 18 (largest 49%; sizes 684,536, 615,874, 59,131, 23,131, 7,684, ...)\nintensity inside: median -988 (5-95%: -999 to -119)\ntouches image border at axis0=213\nwarning: axis2: empty slices inside the object at 158-159, 162-219 (object split along axis2)"],"mcp_seconds":1.14}},{"center":[148,345,77],"overview":[98,179,67],"note":"Several separated segments have gas/stool and plausible colonic wall. The conspicuous inferior pelvic component resembles bowel on CT and cannot be safely deleted merely because the annotation omits it. Native axis 0 is left-right and touches both lateral acquisition faces. The 5 mm superior-inferior spacing and interrupted course limit confidence in a bridge or exclusion.","status":"BLOCKED_FOR_EXPERT_REVIEW","review_seconds":66,"case_id":"PanTS_00001937","retained":"initial","decision":"Preserve the raw seed; neither the local defect nor an anatomically defensible editable ROI could be established."}]''')}
rows=list(csv.DictReader((root/'selected_case_manifest.csv').open(encoding='utf-8-sig')))
summary=[];flat=[]
report=['# v21 five-case ROI-constrained pilot','','All candidates are REVIEW_REQUIRED. ROIs were selected by the agent and remain provisional pending independent anatomical review.','',
'| Case | Priority | Target | Dice raw → retained | Components 6 / 26 raw → retained | mL raw → retained | Retained method | Observed local improvement | Outside-ROI changes in retained mask | Remaining concern | Status |',
'|---|---|---|---:|---|---:|---|---|---|---|---|']
def write_json(path,obj):
    path.write_text(json.dumps(obj,indent=2),encoding='utf-8')
def signed_changes(candidate,initial,area):
    return {'added':int((candidate & ~initial & area).sum()),'removed':int((initial & ~candidate & area).sum())}
def ras_point(native,ct,ijk):
    return np.rint(nib.affines.apply_affine(np.linalg.inv(ct.affine),nib.affines.apply_affine(native.affine,ijk[::-1]))).astype(int)

for r in rows:
    started=time.monotonic()
    cid,organ,priority=[r[k] for k in ('case_id','organ','priority')]
    n=notes[cid]; w=work/cid
    out=root/f'{cid}_{organ}_REVIEW_REQUIRED'
    out.mkdir(exist_ok=False)
    native=nib.load(r['ct_path'])
    ct=canon(r['ct_path'])
    spacing=tuple(nib.affines.voxel_sizes(ct.affine))
    vml=float(abs(np.linalg.det(ct.affine[:3,:3]))/1000)
    ct_data=np.asanyarray(ct.dataobj)
    trials='prompt' in n
    sources={'original':Path(r['existing_annotation_path']),'initial':Path(r['raw_prediction_path'])}
    if trials:
        sources.update(unrestricted=w/'unrestricted/ct_instances.nii.gz',constrained=w/'roi_constrained.nii.gz')
        shutil.copy2(w/'editable_roi.nii.gz',out/'editable_roi.nii.gz')
        shutil.copy2(w/'roi_plan.json',out/'roi_plan.json')
        seams=json.loads((w/'roi_mechanical_qc.json').read_text())
        plan=json.loads((w/'roi_plan.json').read_text())
        roi=mask(w/'editable_roi.nii.gz',ct)[0]
    else:
        roi=None;seams=None;plan=None
    masks={k:mask(p,ct)[0] for k,p in sources.items()}
    original,seed=masks['original'],masks['initial']
    if trials:
        assert np.array_equal(masks['constrained'][~roi],seed[~roi])
        assert np.array_equal(masks['constrained'][roi],masks['unrestricted'][roi])
    sources['retained']=sources[n['retained']]
    masks['retained']=masks[n['retained']]
    filemap={'original':'original_pants_annotation.nii.gz','initial':'initial_raw_dartseg.nii.gz',
             'unrestricted':'unrestricted_rejected_REVIEW_REQUIRED.nii.gz',
             'constrained':('roi_constrained_retained' if n['retained']=='constrained' else 'roi_constrained_rejected')+'_REVIEW_REQUIRED.nii.gz',
             'retained':'final_REVIEW_REQUIRED.nii.gz'}
    hashes={}
    for k,p in sources.items():
        dst=out/filemap[k]
        shutil.copy2(p,dst)
        with dst.open('rb') as f: hashes[k]=dict(source=str(p),sha256=hashlib.file_digest(f,'sha256').hexdigest(),export=dst.name)
    assert hashes['initial']['sha256']==hashes['retained']['sha256'] if n['retained']=='initial' else True
    qc={}
    for k,m in masks.items():
        metrics=describe(m,vml)
        size=metrics['voxels']
        metrics.update(dice_vs_annotation=dice(int((m&original).sum()),size,int(original.sum())),
                       dice_vs_initial=dice(int((m&seed).sum()),size,int(seed.sum())),
                       added=int((m&~seed).sum()),removed=int((seed&~m).sum()),
                       inside_roi=signed_changes(m,seed,roi) if trials else None,
                       outside_roi=signed_changes(m,seed,~roi) if trials else None,
                       outside_roi_equal=bool(np.array_equal(m[~roi],seed[~roi])) if trials else None,
                       non_target={})
        qc[k]=metrics
    excluded={}
    boxes={k:bbox(m) for k,m in masks.items()}
    for file in sorted(sources['original'].parent.glob('*.nii.gz')):
        if file==sources['original']: continue
        try: label,_=mask(file,ct)
        except (ValueError,OSError,nib.filebasedimages.ImageFileError) as error:
            excluded[file.name]=str(error);continue
        for key,m in masks.items():
            bounds=boxes[key]
            count=int((m[bounds]&label[bounds]).sum()) if bounds else 0
            total=qc[key]['voxels']
            qc[key]['non_target'][file.name.removesuffix('.nii.gz')]=dict(voxels=count,percent_candidate=100*count/total if total else None)
    colors='#eac655'
    selected=[('PanTS annotation',original,colors),('Raw DartSeg',seed,colors)]
    if trials:
        selected.extend([('Unrestricted (rejected)',masks['unrestricted'],colors),
                         ('ROI constrained'+(' (rejected)' if n['retained']=='initial' else ''),masks['constrained'],colors)])
    selected.append(('Final retained',masks['retained'],colors))
    all_boxes=[bbox(m) for _,m,_ in selected if m.any()]
    overall=tuple(slice(max(0,min(b[i].start for b in all_boxes)-12),min(ct.shape[i],max(b[i].stop for b in all_boxes)+12)) for i in range(3))
    center=ras_point(native,ct,n['center'])
    scope=overall
    title=f'{cid} {organ} | REVIEW_REQUIRED'
    if trials:
        rb=bbox(roi)
        scope=tuple(slice(max(0,b.start-20),min(ct.shape[i],b.stop+20)) for i,b in enumerate(rb))
        draw_2d(out/'target_only_roi_2d.png',selected+[('Editable ROI (provisional)',roi,'#43d7ff')],center,scope,ct_data,spacing,title)
        delta=[]
        for method in ('unrestricted','constrained'):
            m=masks[method]
            delta.extend([(method+' added',m&~seed,'#31e787'),(method+' removed',seed&~m,'#ff7373')])
        draw_2d(out/'added_removed_2d.png',delta+[('Editable ROI',roi,'#43d7ff')],center,scope,ct_data,spacing,title)
        draw_3d(out/'added_removed_3d.png',delta,overall,spacing,title)
        if cid.endswith('02974'):
            draw_2d(out/'roi_seam_2d.png',selected+[('Editable ROI',roi,'#43d7ff')],
                    ras_point(native,ct,[205,232,61]),scope,ct_data,spacing,title)
    else:
        empty=np.zeros_like(seed)
        draw_2d(out/'added_removed_2d.png',[('Retained added (none)',empty,'#31e787'),('Retained removed (none)',empty,'#ff7373')],center,overall,ct_data,spacing,title)
    draw_2d(out/'target_only_overview_2d.png',selected,ras_point(native,ct,n.get('overview',n['center'])),overall,ct_data,spacing,title)
    draw_3d(out/'target_only_3d.png',selected,overall,spacing,title)
    post=time.monotonic()-started
    mcp=n.get('prompt',{}).get('mcp_seconds')
    wall=n.get('prompt',{}).get('wall_seconds')
    result=dict(case_id=cid,priority=priority,organ=organ,status='REVIEW_REQUIRED',
                outcome=n['status'],decision=n['decision'],anatomy=n['note'],independent_review='Pending',
                roi=plan,roi_mechanical_qc=seams,stages=qc,excluded_non_target_geometry=excluded,sources=hashes,
                prompt_count=int(trials),mcp_prompt_seconds=mcp,client_prompt_wall_seconds=wall,
                case_processing_seconds=round(n['review_seconds']+post,2),
                timing_scope='MCP case work intervals from first load through last relevant inspection plus measured packaging time; excludes inter-case waits and shared baseline and merge scripts.',
                acquisition_axes='Canonical RAS x left-right, y posterior-anterior, z inferior-superior')
    write_json(out/'qc_metrics.json',result)
    write_json(out/'prompt_history.json',dict(status='REVIEW_REQUIRED',prompts=[n['prompt']] if trials else [],roi=plan,decision=n['decision'],regular_full_resolution_extent=[310,310,310]))
    (out/'anatomical_assessment.md').write_text(f'# {cid} {organ}\n\n{n["note"]}\n\n{n["decision"]}\n\nIndependent review pending.\n',encoding='utf-8')
    summary.append(result)
    for key,m in qc.items():
        inside=m['inside_roi'] or {};outside=m['outside_roi'] or {}
        flat.append(dict(case_id=cid,priority=priority,organ=organ,stage=key,status='REVIEW_REQUIRED',
            **{a:b for a,b in m.items() if a not in ('inside_roi','outside_roi','non_target')},
            inside_added=inside.get('added'),inside_removed=inside.get('removed'),
            outside_added=outside.get('added'),outside_removed=outside.get('removed'),
            non_target_overlap=json.dumps(m['non_target'],separators=(',',':')), prompt_count=int(trials),
            mcp_prompt_seconds=mcp,case_processing_seconds=result['case_processing_seconds']))
    si,sf=qc['initial'],qc['retained']
    method='ROI-constrained nnInteractive' if n['retained']=='constrained' else 'Unchanged raw DartSeg'
    improve='Detached pelvic foreground removed' if n['retained']=='constrained' else 'None retained' if trials else 'Unassessed'
    concern={'04155':'Gastric wall and inferior limits','05279':'Gastric vs. splenic-flexure chamber','03911':'Other detached regions and distal junction','02974':'New ROI seam and inferior cutoff','01937':'Segment identity and lateral cutoff'}[cid[-5:]]
    cc=lambda q:f"{q['components_6']} / {q['components_26']}"
    report.append(f"| {cid} | {priority} | {organ} | {si['dice_vs_annotation']:.4f} → {sf['dice_vs_annotation']:.4f} | {cc(si)} → {cc(sf)} | {si['volume_ml']:.2f} → {sf['volume_ml']:.2f} | {method} | {improve} | {'0' if trials else 'N/A (no ROI)'} | {concern} | REVIEW_REQUIRED |")
    print(cid,n['retained'],si['dice_vs_annotation'],sf['dice_vs_annotation'],cc(si),cc(sf),round(si['volume_ml'],2),round(sf['volume_ml'],2),excluded,flush=True)
with (root/'comparison_metrics.csv').open('x',encoding='utf-8',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(flat[0]));writer.writeheader();writer.writerows(flat)
write_json(root/'comparison_metrics.json',summary)
report+=['','## Paired experiment outcome','',
         'Five assessed, two eligible, two prompted, one provisional retained correction, three blocked. The second prompted case retained its raw seed after both prediction versions were rejected. No conventional component cleanup was used. Four final masks are unchanged.','',
         'For PanTS_00003911 the negative scribble removed 9,160 voxels inside the frozen ROI with zero additions. The unconstrained result also added 2,628 and removed 44,823 outside it. The constrained candidate preserved every outside voxel, with zero changed crossing edges at the ROI boundary. The detached pelvic foreground disappeared while the superior gastric mask was preserved.','',
         'For PanTS_00002974 the positive scribble filled the lateral notch and changed 22,230 added and 2,142 removed voxels within the ROI. The unrestricted result added 88,644 and removed 48,176 elsewhere. The constrained form eliminated those outside changes and created 921 new boundary transitions, with a flat seam visible in review. It was rejected along with the unrestricted prediction.','',
         'Outside-ROI equality was verified exactly for both paired trials, but it was not sufficient for acceptance. Next, evaluate a prespecified ROI that follows the traced bowel wall and verify the seam in consecutive slices before retaining a positive correction. Submit the stomach candidate and both colon trials for independent review.','',
         'Dice measures agreement with PanTS. The per-case JSON records acquisition faces, geometry-checked non-target overlap, prompt coordinates, ROI physical corners, prediction timing, and case processing time. Failed geometry checks are listed separately. No anatomy outside the scan was reconstructed.']
(root/'experiment_report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
