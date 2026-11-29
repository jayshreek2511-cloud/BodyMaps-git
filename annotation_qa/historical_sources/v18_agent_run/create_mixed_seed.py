from pathlib import Path
import SimpleITK as sitk
import numpy as np
p = Path(r'D:/PanTS_P1_AutoCorrections_v18_ControlValidation/synthetic')
out = Path('.v18-synthetic-mcp-run/mixed_seed_validation')
out.mkdir(exist_ok=False)
seed_image = sitk.DICOMOrient(sitk.ReadImage(str(p / 'synthetic_seed.nii.gz')), 'LPS')
truth_image = sitk.DICOMOrient(sitk.ReadImage(str(p / 'synthetic_truth_for_validation.nii.gz')), 'LPS')
seed = sitk.GetArrayFromImage(seed_image) > 0
truth = sitk.GetArrayFromImage(truth_image) > 0
z, y, x = np.ogrid[:seed.shape[0], :seed.shape[1], :seed.shape[2]]
blob = (z - 36)**2 + (y - 30)**2 + (x - 48)**2 <= 16
assert not (blob & truth).any()
result = sitk.GetImageFromArray((seed | blob).astype(np.uint8))
result.CopyInformation(seed_image)
sitk.WriteImage(result, str(out / 'initial_mixed_seed.nii.gz'))
print(f'Mixed seed: {(seed | blob).sum()} foreground, {blob.sum()} false positive, {(truth & ~seed).sum()} missing')
