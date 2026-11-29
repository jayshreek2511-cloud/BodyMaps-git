import json
from pathlib import Path
import nibabel as nib
import numpy as np
root=Path('D:/PanTS_P1_AutoCorrections_v19_AnatomicalIdentityAudit')
f=root/'segmentation_provenance.json'
p=json.loads(f.read_text(encoding='utf-8'))
lines=['','## Non-target geometry exclusions','','These labels cannot be compared on the exact CT voxel grid after lossless reorientation. No overlap value was imputed or resampled.','','| Case | Label | CT RAS shape | Label RAS shape | Maximum absolute affine difference |','|---|---|---|---|---:|']
for c in p:
    for label,info in c['annotation_geometry'].items():
        if info['status']!='excluded': continue
        a=nib.as_closest_canonical(nib.load(c['sources']['ct']['path']))
        source=Path(c['stored_original_annotation']).parent/f'{label}.nii.gz'
        b=nib.as_closest_canonical(nib.load(source))
        delta=float(np.max(np.abs(a.affine-b.affine)))
        info.update(path=str(source),ct_shape_ras=a.shape,annotation_shape_ras=b.shape,
                    ct_affine_ras=a.affine.tolist(),annotation_affine_ras=b.affine.tolist(),
                    max_absolute_affine_difference=delta)
        lines.append(f"| {c['case_id']} | {label} | {a.shape} | {b.shape} | {delta:.6g} |")
        print(lines[-1])
f.write_text(json.dumps(p,indent=2),encoding='utf-8')
report=root/'root_cause_report.md'
with report.open('a',encoding='utf-8') as handle: handle.write('\n'.join(lines)+'\n')
