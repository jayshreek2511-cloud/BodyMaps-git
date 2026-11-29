import csv
from pathlib import Path
import numpy as np
import SimpleITK as sitk
from scipy import ndimage as ndi
root=Path('D:/PanTS_P1_AutoCorrections_v21_ExpandedFiveCasePilot')
for r in csv.DictReader((root/'selected_case_manifest.csv').open(encoding='utf-8-sig')):
    ct=sitk.ReadImage(r['ct_path'])
    orient=sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(ct.GetDirection())
    a,b=[sitk.GetArrayFromImage(sitk.DICOMOrient(sitk.ReadImage(r[k]),orient))>0 for k in ('raw_prediction_path','existing_annotation_path')]
    print(r['case_id'],orient,a.shape,flush=True)
    for key,m in [('raw',a),('missing',b&~a),('extra',a&~b)]:
        axes=np.where(m); bounds=tuple(slice(v.min(),v.max()+1) for v in axes)
        labels,n=ndi.label(m[bounds],structure=np.ones((3,3,3)))
        sizes=np.bincount(labels.ravel());sizes[0]=0
        objects=ndi.find_objects(labels)
        for i in sizes.argsort()[-4:][::-1]:
            if not sizes[i]:continue
            obj=objects[i-1]
            local=labels[obj]==i
            p=np.unravel_index(ndi.distance_transform_edt(local).argmax(),local.shape)
            lo=tuple(int(x.start+y.start) for x,y in zip(bounds,obj))
            hi=tuple(int(x.start+y.stop) for x,y in zip(bounds,obj))
            print(key,int(sizes[i]),tuple(int(x+y) for x,y in zip(lo,p)),lo,hi,flush=True)
