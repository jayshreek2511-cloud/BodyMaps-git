import json
import math
import shutil
from pathlib import Path

import numpy as np
import SimpleITK as sitk
from PIL import Image, ImageDraw
from scipy import ndimage

root = Path('.v18-synthetic-mcp-run')
destination = Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation/P4_REVIEW_REQUIRED')
cases = json.loads(r'''[{"id":"PanTS_00002628","organ":"stomach","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00002628/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00002628/stomach.nii.gz","notes":"The body, fundus and distal segment follow the visible gastric contour on the reviewed planes. Review the gastroesophageal and pyloric junction boundaries.","panels":{"orthogonal":"0016_view.png","axial_montage":"0015_montage.png","surface":"0014_render3d.png"}},{"id":"PanTS_00004170","organ":"colon","ct":"D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00004170/ct.nii.gz","mask":"D:/PanTS_data/dart_candidate_full_2068_v1/retry_62_stream_manifest_v2/raw/PanTS_00004170/colon.nii.gz","notes":"The 3D surface follows a continuous large-bowel course. Focused views supported the cecal and rectosigmoid contours. Review the rectal endpoint convention and flexure boundaries.","panels":{"orthogonal":"0019_view.png","axial_montage":"0021_montage.png","surface":"0020_render3d.png","rectosigmoid_detail":"0022_view.png","cecal_detail":"0023_view.png"}}]''')

def describe(mask, volume_per_voxel):
    voxels = int(mask.sum())
    return dict(voxels=voxels, volume_ml=voxels * volume_per_voxel,
                connected_components_6=ndimage.label(mask)[1])

def comparison(src, dst):
    with Image.open(src) as png:
        image = png.convert('RGB')
    panel = Image.new('RGB', (image.width, 2 * (image.height + 30)), '#111111')
    draw = ImageDraw.Draw(panel)
    for index, label in enumerate(('INITIAL DARTSEG', 'FINAL CANDIDATE - REVIEW_REQUIRED')):
        y = index * (image.height + 30)
        draw.text((12, y + 8), label, fill='white')
        panel.paste(image, (0, y + 30))
    panel.save(dst)

summaries = []
for case in cases:
    organ = case['organ']
    final_path = root / 'p4' / organ / 'ct_instances.nii.gz'
    final_image = sitk.ReadImage(str(final_path))
    initial_image = sitk.ReadImage(case['mask'])
    orientation = sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(final_image.GetDirection())
    aligned = sitk.DICOMOrient(initial_image, orientation)
    assert aligned.GetSize() == final_image.GetSize()
    for getter in ('GetSpacing', 'GetOrigin', 'GetDirection'):
        assert np.allclose(getattr(aligned, getter)(), getattr(final_image, getter)(), rtol=0, atol=1e-4)
    initial = sitk.GetArrayFromImage(aligned) > 0
    final = sitk.GetArrayFromImage(final_image) > 0
    assert np.array_equal(initial, final), f"Unexpected mask change for {case['id']}"
    volume_per_voxel = math.prod(final_image.GetSpacing()) / 1000
    qc = dict(case_id=case['id'], organ=organ, status='REVIEW_REQUIRED',
              seed_variant='raw DartSeg prediction', seed_path=case['mask'],
              initial=describe(initial, volume_per_voxel),
              final=describe(final, volume_per_voxel),
              initial_vs_final_dice=1.0, added_voxels=0, removed_voxels=0,
              prompt_count=0, intermediate_masks=[], visual_review=case['notes'])
    summaries.append(qc)

destination.mkdir(exist_ok=False)
for case, qc in zip(cases, summaries):
    organ = case['organ']
    work = root / 'p4' / organ
    out = destination / f"{case['id']}_{organ}_REVIEW_REQUIRED"
    out.mkdir()
    shutil.copy2(case['mask'], out/'initial_dartseg.nii.gz')
    shutil.copy2(work/'ct_instances.nii.gz', out/'final_REVIEW_REQUIRED.nii.gz')
    shutil.copy2(work/'objects.json', out/'objects.json')
    for name, filename in case['panels'].items():
        comparison(root/'renders'/filename, out/f'{name}_comparison.png')
    (out/'prompt_history.json').write_text(json.dumps(
        dict(status='REVIEW_REQUIRED', prompts=[], intermediate_masks=[],
             decision='Preserve initial segmentation after CT review.'), indent=2), encoding='utf-8')
    (out/'qc_metrics.json').write_text(json.dumps(qc, indent=2), encoding='utf-8')
(destination/'comparison.json').write_text(json.dumps(summaries, indent=2), encoding='utf-8')
print(json.dumps(summaries, indent=2))
