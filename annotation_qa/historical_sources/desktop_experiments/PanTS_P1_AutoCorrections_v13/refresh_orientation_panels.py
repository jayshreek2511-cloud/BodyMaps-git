import csv,sys
from pathlib import Path
ROOT=Path(r'D:\PanTS_P1_AutoCorrections_v13')
sys.path.insert(0,str(ROOT))
import build_review_packages as b
sel=b.load_csv(ROOT/'case_selection_manifest.csv')
images=b.load_csv(ROOT/'image_manifest.csv')
for s in sel:
 cid,org=s['case_id'],s['organ']; cdir=ROOT/'cases'/f'{cid}_{org}'
 cti,ct=b.load_ras(Path(s['ct_path']))
 _,orig=b.load_ras(Path(s['original_mask_path']))
 _,raw=b.load_ras(ROOT/'dart_fresh'/'raw'/cid/f'{org}.nii.gz')
 _,clean=b.load_ras(ROOT/'dart_fresh'/'postprocessed'/cid/f'{org}.nii.gz')
 for plane in ('axial','coronal','sagittal'):
  target=cdir/f'{plane}_comparison.png'
  indices=b.make_plane_image(ct,orig.astype(bool),raw.astype(bool),clean.astype(bool),plane,cti.affine,cti.header.get_xyzt_units()[0],target,f'{cid} | {org}',cti.header.get_zooms()[:3])
  rec=next(x for x in images if x['case_id']==cid and x['organ']==org and x['plane']==plane)
  rec['slice_indices']=';'.join(map(str,indices));rec['image_sha256']=b.sha256(target)
  print(cid,org,plane,rec['slice_indices'])
tmp=ROOT/'image_manifest.csv.tmp'
with tmp.open('x',encoding='utf-8',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(images[0]));w.writeheader();w.writerows(images)
tmp.replace(ROOT/'image_manifest.csv')
print('Refreshed 30 plane panels and image hashes; no source files changed.')
