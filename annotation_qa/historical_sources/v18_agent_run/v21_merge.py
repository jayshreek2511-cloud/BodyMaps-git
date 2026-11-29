import csv,json
from pathlib import Path
import numpy as np
import SimpleITK as sitk
root=Path('.v18-synthetic-mcp-run/v21')
src=Path('D:/PanTS_P1_AutoCorrections_v21_ExpandedFiveCasePilot')
rows={r['case_id']:r for r in csv.DictReader((src/'selected_case_manifest.csv').open(encoding='utf-8-sig'))}
for folder in root.iterdir():
    if not (folder/'unrestricted/ct_instances.nii.gz').is_file(): continue
    row=rows[folder.name]
    ref=sitk.ReadImage(str(folder/'editable_roi.nii.gz'))
    orient=sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(ref.GetDirection())
    def read(path):
        img=sitk.DICOMOrient(sitk.ReadImage(str(path)),orient)
        assert img.GetSize()==ref.GetSize()
        for field in ('GetSpacing','GetOrigin','GetDirection'):
            assert np.allclose(getattr(ref,field)(),getattr(img,field)(),atol=1e-4,rtol=0)
        return sitk.GetArrayFromImage(img)>0
    roi=sitk.GetArrayFromImage(ref)>0
    raw=read(row['raw_prediction_path'])
    pred=read(folder/'unrestricted/ct_instances.nii.gz')
    merged=np.where(roi,pred,raw)
    assert np.array_equal(merged[~roi],raw[~roi])
    box=tuple(slice(max(0,v.min()-1),min(roi.shape[i],v.max()+2)) for i,v in enumerate(np.nonzero(roi)))
    a,b,area=raw[box],merged[box],roi[box]
    seam=[]
    for ax in range(3):
        left=[slice(None)]*3;right=left.copy();left[ax]=slice(None,-1);right[ax]=slice(1,None)
        l,r=tuple(left),tuple(right)
        across=area[l]^area[r]
        pre=a[l]^a[r];post=b[l]^b[r]
        seam.append(dict(axis=ax,new_transition_edges=int((across&post&~pre).sum()),
                         removed_transition_edges=int((across&pre&~post).sum())))
    qc=dict(unrestricted_inside_added=int((pred&~raw&roi).sum()),unrestricted_inside_removed=int((raw&~pred&roi).sum()),
            unrestricted_outside_added=int((pred&~raw&~roi).sum()),unrestricted_outside_removed=int((raw&~pred&~roi).sum()),
            constrained_outside_equal=True,seam_edge_counts=seam)
    print(folder.name,json.dumps(qc),flush=True)
    image=sitk.GetImageFromArray(merged.astype(np.uint8));image.CopyInformation(ref)
    sitk.WriteImage(image,str(folder/'roi_constrained.nii.gz'))
    (folder/'roi_mechanical_qc.json').write_text(json.dumps(qc,indent=2),encoding='utf-8')
