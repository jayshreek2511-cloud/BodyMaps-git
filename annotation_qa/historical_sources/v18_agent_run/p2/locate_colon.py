import SimpleITK as s
import numpy as np
from scipy import ndimage as d
from pathlib import Path
p=Path('D:/PanTS_data/labels/PanTS_00008534/segmentations')
def read(x):
    return s.GetArrayFromImage(s.DICOMOrient(s.ReadImage(str(x)),'RAS'))
a=read(p/'colon.nii.gz')>0
seed=read('D:/PanTS_data/dart_candidate_full_2068_v1/raw/PanTS_00008534/colon.nii.gz')>0
ct=read('D:/PanTS_data/dart_candidate_full_2068_v1/ct/PanTS_00008534/ct.nii.gz')
for name,m in [('missing',a&~seed),('right_lung',seed&(read(p/'lung_right.nii.gz')>0)),('left_lung',seed&(read(p/'lung_left.nii.gz')>0))]:
    coords=np.where(m)
    bounds=tuple(slice(v.min(), v.max()+1) for v in coords)
    labels,n=d.label(m[bounds]); sizes=np.bincount(labels.ravel()); sizes[0]=0
    for i in sizes.argsort()[-3:][::-1]:
        if sizes[i] == 0: continue
        q=labels==i
        pos=np.unravel_index(d.distance_transform_edt(q).argmax(),q.shape)
        center=tuple(int(v+b.start) for v,b in zip(pos,bounds))
        print(name,int(sizes[i]),center,int(ct[center]))
