import json, shutil
from pathlib import Path
import SimpleITK as sitk
from scipy import ndimage
p=Path('D:/PanTS_P1_AutoCorrections_v18_ControlValidation/synthetic')
w=Path('C:/Users/PC-019/Desktop/BodyMaps-git/.v18-synthetic-mcp-run/output')
out=p/'mcp_v18_interactive_results'
def mask(path):
    return sitk.GetArrayFromImage(sitk.DICOMOrient(sitk.ReadImage(str(path)), 'LPS'))>0
seed=mask(p/'synthetic_seed.nii.gz')
truth=mask(p/'synthetic_truth_for_validation.nii.gz')
pred=mask(w/'synthetic_ct_instances.nii.gz')
def summary(a):
    return dict(voxels=int(a.sum()), connected_components_6=ndimage.label(a)[1], dice_vs_truth=float(2*(a&truth).sum()/(a.sum()+truth.sum())))
metrics=dict(seed=summary(seed),refined=summary(pred),refined_vs_seed=dict(dice=float(2*(pred&seed).sum()/(pred.sum()+seed.sum())),added=int((pred&~seed).sum()),removed=int((seed&~pred).sum()),changed=int((pred^seed).sum())),prompts=[dict(positive=True,points=[[36,46,38],[36,46,40],[36,46,46],[36,46,55],[36,46,58]],added=3271,removed=1),dict(positive=False,points=[[36,36,40],[36,36,48],[36,36,56]],added=2818,removed=24)],gpu=dict(server_pid=27912,post_run_gpu_3d_running_time_raw=178094037,post_run_gpu_copy_running_time_raw=6831836,prompt_attribution='Unverified; the live monitor failed with PerformanceCounterCategory does not contain a method named GetInstances.'),model_license='CC BY-NC-SA 4.0')
out.mkdir(exist_ok=False)
shutil.copy2(w/'synthetic_ct_instances.nii.gz',out/'refined_prediction.nii.gz')
shutil.copy2(w/'objects.json',out/'objects.json')
(out/'metrics.json').write_text(json.dumps(metrics,indent=2),encoding='utf-8')
print(json.dumps(metrics))
