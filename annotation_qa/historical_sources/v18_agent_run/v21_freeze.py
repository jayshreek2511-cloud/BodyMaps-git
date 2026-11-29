import csv
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import SimpleITK as sitk

root=Path('.v18-synthetic-mcp-run/v21')
spec=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
base=Path('D:/PanTS_P1_AutoCorrections_v21_ExpandedFiveCasePilot')
row=next(r for r in csv.DictReader((base/'selected_case_manifest.csv').open(encoding='utf-8-sig')) if r['case_id']==spec['case_id'])
ct=sitk.ReadImage(row['ct_path'])
shape=tuple(reversed(ct.GetSize()))
lo,hi=spec['bounds_zyx_half_open']
assert all(0<=a<b<=d for a,b,d in zip(lo,hi,shape))
assert all(all(a<=x<b for x,a,b in zip(p,lo,hi)) for p in spec['points'])
roi=np.zeros(shape,dtype=np.uint8)
roi[tuple(slice(a,b) for a,b in zip(lo,hi))]=1
image=sitk.GetImageFromArray(roi)
image.CopyInformation(ct)
corners=list(itertools.product(*[(a-.5,b-.5) for a,b in zip(lo,hi)]))
spec['physical_lps_mm_corners']=[ct.TransformContinuousIndexToPhysicalPoint(p[::-1]) for p in corners]
spec['native_axis_order']='MCP [axis0,axis1,axis2] = [z,y,x] in the CT stored orientation'
spec['status']='PROVISIONAL_AGENT_SELECTED'
out=root/spec['case_id']
out.mkdir(parents=True,exist_ok=False)
sitk.WriteImage(image,str(out/'editable_roi.nii.gz'))
(out/'roi_plan.json').write_text(json.dumps(spec,indent=2),encoding='utf-8')
print('Frozen ROI',spec['case_id'],spec['bounds_zyx_half_open'],int(roi.sum()),'voxels',flush=True)
