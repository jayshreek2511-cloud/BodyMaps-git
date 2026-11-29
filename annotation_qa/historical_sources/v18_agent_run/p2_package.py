import json, math, shutil, time
from pathlib import Path
import numpy as np
from scipy import ndimage as ndi
from PIL import Image, ImageDraw
import SimpleITK as sitk
from p3_qc import aligned_mask, dice

root = Path('.v18-synthetic-mcp-run')
dest = Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation/P2_REVIEW_REQUIRED')
started = 1795518214693/1000
cases = json.loads(r'''[{"id":"PanTS_00001826","organ":"stomach","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00001826/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00001826/stomach.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00001826/segmentations/stomach.nii.gz","final":"final","decision":"Conventional largest-component cleanup of the raw seed. Negative scribbles partially reduced a clearly extra-body superior component but left residual false foreground. Retained the dominant stomach without changing its contour. The stomach touches the inferior acquisition edge; no extrapolation or reliable in-field main-contour correction was established.","prompts":[{"axis":0,"positive":false,"points":[[482,310,91],[482,322,90],[482,332,89]],"wall_seconds":1.935,"result":["prompt #1: negative scribble in axis0=482, 23 px long\nline: 100% inside the current mask; intensity along the line median -914 (5-95%: -990 to -846)\nchange: +151 / -1,019 voxels\n354,555 voxels (150 ml)\nbbox (half-open): axis0 0-485, axis1 119-427, axis2 78-470\nconnected components: 8 (largest 98%; sizes 348,175, 3,426, 1,967, 647, 204, ...)\nintensity inside: median 69 (5-95%: -954 to 121)\ntouches image border at axis0=0, axis0=484, axis2=469\nwarning: axis0: empty slices inside the object at 221-467 (object split along axis0)\nwarning: axis1: empty slices inside the object at 245-301, 347-383 (object split along axis1)\nwarning: axis2: empty slices inside the object at 99-243, 392-425, 453-465 (object split along axis2)"],"mcp_seconds":1.3,"stage":"trial01","decision":"Rejected as final. Targeted superior extra-body foreground; artifact was only partially removed."},{"axis":0,"positive":false,"points":[[482,308,88],[482,321,84],[482,332,85]],"wall_seconds":1.836,"result":["prompt #1: negative scribble in axis0=482, 25 px long\nline: 96% inside the current mask; intensity along the line median -944 (5-95%: -995 to -843)\nchange: +40 / -958 voxels\n353,637 voxels (150 ml)\nbbox (half-open): axis0 0-485, axis1 119-427, axis2 81-470\nconnected components: 9 (largest 98%; sizes 348,175, 3,426, 846, 647, 204, ...)\nintensity inside: median 69 (5-95%: -950 to 121)\ntouches image border at axis0=0, axis0=484, axis2=469\nwarning: axis0: empty slices inside the object at 221-467 (object split along axis0)\nwarning: axis1: empty slices inside the object at 245-301, 314-317, 347-383 (object split along axis1)\nwarning: axis2: empty slices inside the object at 99-243, 392-425, 453-465 (object split along axis2)"],"mcp_seconds":1.3,"stage":"trial02","decision":"Rejected as final. Shifted the line into residual extra-body foreground; residual and other outliers remained. Started from trial01 mask after export and re-open."}],"pairs":{"orthogonal":[48,58],"surface":[46,59],"artifact":[49,57]},"images":{"initial_axial":47,"trial01_preview":50,"trial01_overlay":51,"trial02_preview":52,"trial02_overlay":53,"inferior_coverage":56}},{"id":"PanTS_00008534","organ":"colon","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00008534/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00008534/colon.nii.gz","ann":"D:/PanTS_data/labels/PanTS_00008534/segmentations/colon.nii.gz","final":"trial02","decision":"Retained the independent positive-scribble prediction. It filled the visible gas-filled left-colon gap on orthogonal and axial views. The right-sided gas-space interface, residual overlap, and inferior scan truncation remain review issues.","prompts":[{"axis":0,"positive":false,"points":[[75,145,416],[75,145,423],[75,145,428]],"wall_seconds":1.075,"result":["prompt #1: negative scribble in axis0=75, 13 px long\nline: 100% inside the current mask; intensity along the line median -967 (5-95%: -994 to -838)\nchange: +101,318 / -14,065 voxels\n822,540 voxels (362 ml)\nbbox (half-open): axis0 0-106, axis1 94-287, axis2 92-455\nconnected components: 23 (largest 60%; sizes 489,447, 317,267, 11,812, 2,077, 802, ...)\nintensity inside: median -989 (5-95%: -1000 to -2)\ntouches image border at axis0=0\nwarning: axis1: empty slices inside the object at 266-270 (object split along axis1)\nwarning: axis2: empty slices inside the object at 239-304 (object split along axis2)"],"mcp_seconds":0.58,"stage":"trial01","decision":"Rejected. Targeted a small false foreground focus in a right basal gas space. The update enlarged adjacent foreground substantially; a neighboring label alone cannot disambiguate this interface."},{"axis":0,"positive":true,"points":[[35,129,145],[35,132,155],[35,134,165]],"wall_seconds":1.159,"result":["prompt #1: positive scribble in axis0=35, 21 px long\nline: 0% inside the current mask; intensity along the line median -1000 (5-95%: -1000 to -971)\nchange: +64,132 / -56,594 voxels\n742,825 voxels (327 ml)\nbbox (half-open): axis0 0-107, axis1 91-287, axis2 91-451\nconnected components: 22 (largest 68%; sizes 508,797, 228,047, 1,351, 1,137, 1,031, ...)\nintensity inside: median -991 (5-95%: -1000 to -49)\ntouches image border at axis0=0\nwarning: axis0: empty slices inside the object at 90-94 (object split along axis0)\nwarning: axis1: empty slices inside the object at 266-270 (object split along axis1)\nwarning: axis2: empty slices inside the object at 199, 212-215, 223-305 (object split along axis2)"],"mcp_seconds":0.66,"stage":"trial02","decision":"Retained. Restarted from the raw seed and traced an unlabelled, visible gas-filled lumen between left-colon contours."}],"pairs":{"orthogonal":[64,76],"surface":[62,75],"axial":[63,77],"target_gap":[72,74]},"images":{"trial01_preview":66,"trial01_overlay":67,"inferior_coverage":68,"trial02_preview":73}}]''')

def image_path(number):
    return next((root/'renders').glob(f'{number:04d}_*.png'))

def panel(pair, path):
    images = [Image.open(image_path(i)).convert('RGB') for i in pair]
    result = Image.new('RGB',(max(i.width for i in images),sum(i.height + 28 for i in images)), '#111111')
    draw = ImageDraw.Draw(result)
    y = 0
    for image, title in zip(images,('INITIAL DARTSEG','FINAL CANDIDATE - REVIEW_REQUIRED')):
        draw.text((12,y+7),title,fill='white')
        result.paste(image,(0,y+28))
        y += image.height+28
    result.save(path)

def metrics(mask, voxel_ml):
    bounds = tuple(slice(int(v.min()), int(v.max())+1) for v in np.nonzero(mask))
    cropped = mask[bounds]
    counts = {}
    for connectivity, rank in ((6,1),(26,3)):
        labels, count = ndi.label(cropped, structure=ndi.generate_binary_structure(3,rank))
        counts[f'components_{connectivity}'] = count
        counts[f'largest_component_voxels_{connectivity}'] = int(np.bincount(labels.ravel())[1:].max())
    return dict(voxels=int(mask.sum()),volume_ml=float(mask.sum()*voxel_ml),
                inferior_edge_voxels=int(mask[0].sum()),superior_edge_voxels=int(mask[-1].sum()),**counts)

dest.mkdir(exist_ok=False)
summary=[]
for case in cases:
    out = dest/f"{case['id']}_{case['organ']}_REVIEW_REQUIRED"
    work = root/'p2'/case['organ']
    out.mkdir()
    ann = Path(case['ann'])
    shutil.copy2(ann,out/'original_pants_annotation.nii.gz')
    shutil.copy2(case['mask'],out/'initial_dartseg.nii.gz')
    for name in ('trial01','trial02'):
        shutil.copy2(work/name/'ct_instances.nii.gz',out/f'{name}_{"retained" if name==case["final"] else "rejected"}_REVIEW_REQUIRED.nii.gz')
    shutil.copy2(work/case['final']/'ct_instances.nii.gz',out/'final_REVIEW_REQUIRED.nii.gz')
    shutil.copy2(work/case['final']/'objects.json',out/'objects.json')
    for name,pair in case['pairs'].items():
        panel(pair,out/f'{name}_comparison.png')
    for name,i in case['images'].items():
        shutil.copy2(image_path(i),out/f'{name}.png')
    ref = sitk.ReadImage(case['ct'])
    voxel_ml = math.prod(ref.GetSpacing())/1000
    annotation = aligned_mask(ann,ref)
    initial = aligned_mask(case['mask'],ref)
    masks={'initial':initial}
    for stage in ('trial01','trial02','final'):
        masks[stage]=aligned_mask(work/(case['final'] if stage=='final' else stage)/'ct_instances.nii.gz',ref)
    result = dict(status='REVIEW_REQUIRED',case_id=case['id'],organ=case['organ'],decision=case['decision'],
                  annotation=metrics(annotation,voxel_ml),stages={},
                  mcp_prompt_seconds=sum(p['mcp_seconds'] for p in case['prompts']))
    for stage,mask in masks.items():
        result['stages'][stage]=dict(**metrics(mask,voxel_ml),dice_vs_original_annotation=dice(mask,annotation),
            dice_vs_initial=dice(mask,initial),added_voxels=int((mask & ~initial).sum()),
            removed_voxels=int((initial & ~mask).sum()),non_target_overlap_voxels={})
    for label in sorted(ann.parent.glob('*.nii.gz')):
        if label == ann:
            continue
        neighbor = aligned_mask(label,ref)
        for name,mask in masks.items():
            result['stages'][name]['non_target_overlap_voxels'][label.name.removesuffix('.nii.gz')]=int((mask & neighbor).sum())
    (out/'qc_metrics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    (out/'prompt_history.json').write_text(json.dumps(dict(status='REVIEW_REQUIRED',decision=case['decision'],
        timing='MCP prompt duration includes inference and response handling; client wall timing also recorded.',
        coordinates='MCP voxel indices [axis0, axis1, axis2].',prompts=case['prompts']),indent=2),encoding='utf-8')
    summary.append(result)
    for stage,q in result['stages'].items():
        overlaps=q['non_target_overlap_voxels']
        print(case['organ'],stage,{k:v for k,v in q.items() if k!='non_target_overlap_voxels'},
              'lung',overlaps.get('lung_right',0)+overlaps.get('lung_left',0),
              'nonzero overlap', {k:v for k,v in overlaps.items() if v},flush=True)
report=dict(status='REVIEW_REQUIRED',total_experiment_wall_seconds=round(time.time()-started,1),cases=summary)
(dest/'comparison.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print('Total experiment wall seconds:',report['total_experiment_wall_seconds'])
