import itertools,json
from pathlib import Path
import numpy as np
import SimpleITK as sitk
base=Path('.v18-synthetic-mcp-run/followup_01826')
base.mkdir(exist_ok=False)
ct=sitk.ReadImage('D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00001826/ct.nii.gz')
lo=(55,207,303);hi=(74,224,327)
mask=np.zeros(tuple(reversed(ct.GetSize())),dtype=np.uint8);mask[55:74,207:224,303:327]=1
roi=sitk.GetImageFromArray(mask);roi.CopyInformation(ct)
sitk.WriteImage(roi,str(base/'roi.nii.gz'))
corners=itertools.product(*[(a-.5,b-.5) for a,b in zip(lo,hi)])
plan=dict(bounds_zyx_half_open=[lo,hi],physical_lps_corners_mm=[ct.TransformContinuousIndexToPhysicalPoint(p[::-1]) for p in corners],
    prompt=dict(axis=0,positive=False,points=[[62,214,311],[62,214,313],[62,214,315]]),
    reason="Trial on apparent narrow superior soft-tissue spur separate from visible distal gastric gas on reviewed slices; no bridging. Preserve stomach established outside the box.")
(base/'plan.json').write_text(json.dumps(plan,indent=2),encoding='utf-8')
