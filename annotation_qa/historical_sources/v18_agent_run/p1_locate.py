from pathlib import Path
import numpy as np
import SimpleITK as sitk
from scipy import ndimage as ndi
from p3_qc import aligned_mask

for id,org in [('PanTS_00005444','stomach'),('PanTS_00002532','colon'),('PanTS_00003091','colon'),('PanTS_00000950','stomach')]:
    base=Path('D:/PanTS_data/dart_candidate_full_2068_v1')
    ct=sitk.ReadImage(str(base/'ct'/id/'ct.nii.gz'))
    seed=aligned_mask(base/'raw'/id/f'{org}.nii.gz',ct)
    labels=Path('D:/PanTS_data/labels')/id/'segmentations'
    ann=aligned_mask(labels/f'{org}.nii.gz',ct)
    print(id, 'orientation',sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(ct.GetDirection()), 'annotation',ann.sum(), 'contained', (seed&ann).sum(), flush=True)
    for path in sorted(labels.glob('*.nii.gz')):
        if path.name not in ('stomach.nii.gz','colon.nii.gz','lung_left.nii.gz','lung_right.nii.gz','small_bowel.nii.gz','duodenum.nii.gz'): continue
        mask=(ann&~seed) if path.name==f'{org}.nii.gz' else (seed&aligned_mask(path,ct))
        coordinates=np.nonzero(mask)
        if len(coordinates[0])<50: continue
        box=tuple(slice(v.min(),v.max()+1) for v in coordinates)
        crop=mask[box]
        comps,n=ndi.label(crop)
        sizes=np.bincount(comps.ravel()); sizes[0]=0
        for i in sizes.argsort()[-2:][::-1]:
            if sizes[i]<50: continue
            point=np.unravel_index(ndi.distance_transform_edt(comps==i).argmax(),crop.shape)
            print(path.name,int(mask.sum()),int(sizes[i]),tuple(int(x+b.start) for x,b in zip(point,box)),flush=True)
