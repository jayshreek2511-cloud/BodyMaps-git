import hashlib
import json
import shutil
from pathlib import Path

audit=Path('D:/PanTS_P1_AutoCorrections_v19_AnatomicalIdentityAudit')
out=Path('D:/PanTS_P1_AutoCorrections_v20_ROIConstrainedPilot')
provenance={r['case_id']:r for r in json.loads((audit/'segmentation_provenance.json').read_text(encoding='utf-8'))}
measurements=json.loads((audit/'case_metrics.json').read_text(encoding='utf-8'))
cases={
    'PanTS_00005444': {
        'finding':'The distal gastric contour approaches the stomach-duodenum transition, but the reviewed planes do not establish which part of the continuous contour is reliably gastric. The small PanTS annotation leaves much of the apparent organ unlabelled. The previously removed detached foreground is a different question from the distal boundary.',
        'review_needed':'Independently trace the distal stomach and proximal duodenum across consecutive slices. Mark the junction and a confidently editable segment of wall or lumen, with trusted contours on the incoming and outgoing sides.'
    },
    'PanTS_00003091': {
        'finding':'The reviewed CT shows candidate gaps beside distended gas spaces and tagged material. Their anatomical identity and continuity cannot be traced confidently enough to designate one in-field colon error. The inferior acquisition boundary truncates the organ, and the original colon and left-lung labels conflict.',
        'review_needed':'Independently trace one continuous in-field colon segment through adjacent slices and adjudicate the specific missing or false-positive region. Mark the compartments to preserve and the inferior acquisition limit. Do not use lung-label intersection as the sole criterion.'
    }
}

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

for cid in cases:
    for name in ('ct','manifest_raw','original'):
        source=provenance[cid]['sources'][name]
        src=Path(source['path'])
        if digest(src)!=source['sha256']:
            raise ValueError(f'Source digest differs from v19 for {cid}, {name}')

out.mkdir(exist_ok=False)
lines=['# v20 ROI-constrained pilot', '',
       'Both requested cases are BLOCKED_FOR_EXPERT_REVIEW. The eligibility assessment did not establish a defensible edit or independently reviewed ROI for either case. The retained candidate in each case is an exact copy of the verified raw seed and remains REVIEW_REQUIRED.', '',
       '| Case | Organ | Retained volume (mL) | Components (6 / 26) | PanTS Dice | Changes vs. seed |',
       '|---|---|---:|---:|---:|---:|']
review=[]
for cid,notes in cases.items():
    record=provenance[cid]
    organ=record['organ']
    folder=out/f'{cid}_{organ}_REVIEW_REQUIRED'
    folder.mkdir()
    for source, filenames in [
        ('manifest_raw',('raw_dartseg_seed.nii.gz','retained_initial_REVIEW_REQUIRED.nii.gz')),
        ('original',('original_pants_annotation.nii.gz',))
    ]:
        entry=record['sources'][source]
        for name in filenames:
            dest=folder/name
            shutil.copy2(entry['path'],dest)
            if digest(dest)!=entry['sha256']:
                raise ValueError(f'Export digest differs for {dest}')
    panels=audit/'panels'/f'{cid}_{organ}'
    for path in sorted(panels.glob('target_only_*.png')):
        shutil.copy2(path,folder/f'v19_reference_{path.name}')
    source=measurements[cid]['raw']
    original=measurements[cid]['original']
    lines.append(f"| {cid} | {organ} | {source['volume_ml']:.2f} | {source['components_6']} / {source['components_26']} | {source['overlap'][organ]['dice_with_annotation']:.4f} | 0 |")
    result=dict(case_id=cid,organ=organ,eligibility='BLOCKED_FOR_EXPERT_REVIEW',
                candidate_status='REVIEW_REQUIRED',**notes,
                independent_review='Required; no independent anatomical approval available.',
                editable_roi=None,roi_voxel_coordinates=None,roi_physical_coordinates=None,
                unrestricted_prediction=None,constrained_prediction=None,rejected_predictions=[],
                original_annotation_baseline_qc=original,raw_seed_baseline_qc=source,
                baseline_qc_provenance='Reused v19 measurements on SHA-256 verified source files.',
                retained={'method':'Preserve exact raw seed','sha256':record['sources']['manifest_raw']['sha256'],
                          'voxel_equal_to_seed':True,'added_voxels':0,'removed_voxels':0},
                inside_roi_changes=None,outside_roi_changes=None,constrained_outside_roi_equality=None,
                roi_boundary_discontinuities=None,inference_runtime_seconds=None,
                sources={k:record['sources'][k] for k in ('ct','manifest_raw','original')},
                reference_panels='Copied v19 target-only panels. Historical and v18 masks shown there are reference context; no v20 trial was run.')
    (folder/'qc_metrics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    (folder/'prompt_history.json').write_text(json.dumps(
        {'case_id':cid,'status':'BLOCKED_FOR_EXPERT_REVIEW','prompts':[],'inference_invocations':0,
         'reason':'No eligible ROI before inference.'},indent=2),encoding='utf-8')
    review.append((cid,organ,notes,folder.name))
for cid,organ,notes,folder in review:
    lines+=['',f'## {cid} — {organ}','',notes['finding'],'',notes['review_needed'],'',
            f'[Target-only CT reference]({folder}/v19_reference_target_only_2d_1.png) · [3D reference]({folder}/v19_reference_target_only_3d.png) · [QC and eligibility]({folder}/qc_metrics.json)']
lines+=['','## Comparison outcome','',
        'No editable ROI was defined, so no unrestricted or constrained prediction, rejection mask, ROI mask, or new comparison panel was generated. Inside-ROI and outside-ROI changes, ROI seam assessment, and inference runtime are recorded as unavailable. The retained copies are identical to their initial masks across the full grid. That equality does not measure the effect of ROI constraints. Neither collateral-damage reduction nor local anatomical improvement was demonstrated.']
(out/'experiment_report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
print('Saved both eligible-review packets and the comparison report.')
