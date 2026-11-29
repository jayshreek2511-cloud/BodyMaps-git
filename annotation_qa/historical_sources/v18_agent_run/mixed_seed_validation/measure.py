import json
import shutil
from pathlib import Path
import numpy as np
import SimpleITK as sitk
from scipy import ndimage

base = Path(r'D:/PanTS_P1_AutoCorrections_v18_ControlValidation/synthetic')
src = Path('.v18-synthetic-mcp-run/mixed_seed_validation')

def mask(path):
    return sitk.GetArrayFromImage(sitk.DICOMOrient(sitk.ReadImage(str(path)), 'LPS')) > 0

before = mask(src / 'initial_mixed_seed.nii.gz')
after = mask(src / 'synthetic_ct_instances.nii.gz')
truth = mask(base / 'synthetic_truth_for_validation.nii.gz')
blob = before & ~truth
missing = truth & ~before

def count(mask):
    return int(mask.sum())

def metrics(pred):
    tp = count(pred & truth)
    return dict(foreground=count(pred), true_positive=tp, false_positive=count(pred & ~truth),
                false_negative=count(truth & ~pred), components_6=ndimage.label(pred)[1],
                dice=2 * tp / (count(pred) + count(truth)))

report = dict(initial=metrics(before), refined=metrics(after),
              injected_blob_removed=count(blob & ~after), injected_blob_remaining=count(blob & after),
              missing_target_recovered=count(missing & after), initially_correct_target_lost=count(before & truth & ~after),
              new_false_positives=count(after & ~truth & ~before),
              added=count(after & ~before), removed=count(before & ~after))
dest = base / 'mcp_v18_mixed_seed_results'
dest.mkdir(exist_ok=False)
for old, new in [('initial_mixed_seed.nii.gz','initial_mixed_seed.nii.gz'),
                 ('synthetic_ct_instances.nii.gz','refined_prediction.nii.gz'),
                 ('objects.json','objects.json'), ('prompt_history.json','prompt_history.json'),
                 ('gpu_verification.json','gpu_verification.json')]:
    shutil.copy2(src / old, dest / new)
(dest / 'metrics.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2))
