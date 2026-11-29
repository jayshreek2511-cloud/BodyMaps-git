import json
import shutil
import subprocess
import sys
from pathlib import Path
from PIL import Image, ImageDraw

root = Path('.v18-synthetic-mcp-run')
dest = Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation/P3_REVIEW_REQUIRED')
cases = json.loads(r'''[{"id":"PanTS_00003360","organ":"stomach","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00003360/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00003360/stomach.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00003360/segmentations/stomach.nii.gz","decision":"Rejected the negative-point inference because it altered the dominant stomach well beyond the detached three-voxel component. Re-injected the original seed and used MCP commit minimum component size 4 to remove only the detached component.","prompts":[{"position":[109,204,232],"positive":false,"tool":"point","status":"rejected","mcp_runtime_seconds":0.37,"client_wall_seconds":0.937,"result":[{"type":"text","text":"prompt #1: negative point [109, 204, 232]\npoint is inside the current mask; intensity there 57\nchange: +4,879 / -634 voxels\n66,503 voxels (134 ml)\nbbox (half-open): axis0 95-128, axis1 115-233, axis2 259-331\nconnected components: 1\nintensity inside: median 67 (5-95%: -580 to 121)"}]}],"panels":{"orthogonal":["0027_view.png","0035_view.png"],"fragment":["0029_view.png","0036_view.png"],"surface":["0026_render3d.png","0034_render3d.png"]},"extras":{"initial_axial_montage":"0028_montage.png","rejected_inference_overlay":"0031_view.png"}},{"id":"PanTS_00007350","organ":"colon","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00007350/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00007350/colon.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00007350/segmentations/colon.nii.gz","decision":"Preserved the raw mask. CT and 3D views showed a continuous large-bowel course; focused hepatic-flexure and distal rectal views did not show a definite focal error. The baseline volume discrepancy alone did not localize a reliable correction.","prompts":[],"panels":{"orthogonal":["0040_view.png","0040_view.png"],"surface":["0039_render3d.png","0039_render3d.png"]},"extras":{"initial_axial_montage":"0041_montage.png","hepatic_flexure_detail":"0042_view.png","distal_rectal_detail":"0043_view.png"}}]''')

def make_panel(files, destination):
    imgs = []
    for file in files:
        with Image.open(root/'renders'/file) as image:
            imgs.append(image.convert('RGB'))
    canvas = Image.new('RGB',(max(im.width for im in imgs),sum(im.height+30 for im in imgs)), '#101010')
    draw = ImageDraw.Draw(canvas)
    y = 0
    for im, label in zip(imgs, ('INITIAL DARTSEG','FINAL - REVIEW_REQUIRED')):
        draw.text((10,y+8),label,fill='white')
        canvas.paste(im,(0,y+30))
        y += im.height+30
    canvas.save(destination)

dest.mkdir(exist_ok=False)
summary = []
for case in cases:
    work = root/'p3'/case['organ']
    out = dest/f"{case['id']}_{case['organ']}_REVIEW_REQUIRED"
    out.mkdir()
    final = out/'final_REVIEW_REQUIRED.nii.gz'
    shutil.copy2(work/'final'/'ct_instances.nii.gz',final)
    shutil.copy2(work/'final'/'objects.json',out/'objects.json')
    shutil.copy2(case['mask'],out/'initial_dartseg.nii.gz')
    shutil.copy2(case['ann'],out/'original_pants_annotation.nii.gz')
    extra_args = []
    intermediate_paths = []
    if case['prompts']:
        intermediate = out/'intermediate_01_rejected_REVIEW_REQUIRED.nii.gz'
        shutil.copy2(work/'rejected'/'ct_instances.nii.gz',intermediate)
        extra_args = ['--intermediate',str(intermediate)]
        intermediate_paths.append(intermediate.name)
    history = dict(status='REVIEW_REQUIRED',decision=case['decision'],prompts=case['prompts'],
                   intermediate_predictions=intermediate_paths,
                   inference_timing_definition='MCP tool elapsed time including prediction handling; client wall time also logged for each prompt.',
                   total_mcp_prompt_seconds=sum(p['mcp_runtime_seconds'] for p in case['prompts']))
    (out/'prompt_history.json').write_text(json.dumps(history,indent=2),encoding='utf-8')
    for name, files in case['panels'].items():
        make_panel(files,out/f'{name}_comparison.png')
    for name, file in case['extras'].items():
        shutil.copy2(root/'renders'/file,out/f'{name}.png')
    command = [sys.executable,str(root/'p3_qc.py'),case['ct'],case['ann'],case['mask'],str(final),*extra_args]
    qc = json.loads(subprocess.check_output(command,text=True))
    qc.update(case_id=case['id'],organ=case['organ'],decision=case['decision'],
              total_mcp_prompt_seconds=history['total_mcp_prompt_seconds'])
    (out/'qc_metrics.json').write_text(json.dumps(qc,indent=2),encoding='utf-8')
    summary.append(qc)
(dest/'comparison.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
for item in summary:
    for stage, qc in item['stages'].items():
        nz = {label:n for label,n in qc['non_target_overlap_voxels'].items() if n}
        print(item['case_id'],stage,{**qc,'non_target_overlap_voxels':nz},'labels checked',len(qc['non_target_overlap_voxels']))
