import csv,json
from pathlib import Path
import nibabel as nib,numpy as np
ROOT=Path(r"D:\PanTS_P1_AutoCorrections_v14")
src=list(csv.DictReader((ROOT/"validation"/"provenance_manifest.csv").open(encoding="utf-8-sig",newline="")))
rows=[]
for r in src:
 if r["role"] not in ("ct","reference","raw","clean"):continue
 im=nib.load(r["path"]);can=nib.as_closest_canonical(im);m=np.asanyarray(can.dataobj)!=0
 if r["role"]=="ct":continue
 coords=np.where(m)
 lo=[int(x.min()) for x in coords] if len(coords[0]) else []
 hi=[int(x.max()) for x in coords] if len(coords[0]) else []
 world=[]
 if lo:
  xyz=[(can.affine@np.array([x,y,z,1.]))[:3].tolist() for x in (lo[0],hi[0]) for y in (lo[1],hi[1]) for z in (lo[2],hi[2])]
  world={"min_RAS_mm":np.round(np.min(xyz,axis=0),3).tolist(),"max_RAS_mm":np.round(np.max(xyz,axis=0),3).tolist()}
 row={"case_id":r["case_id"],"organ":r["organ"],"mask":r["role"],"voxels":int(m.sum()),"bbox_voxel_min":lo,"bbox_voxel_max":hi,"bbox_voxel_size":[hi[i]-lo[i]+1 for i in range(3)] if lo else [],"bbox_world_via_mask_affine":json.dumps(world),"mask_units":can.header.get_xyzt_units()[0],"world_mm_source":"CT world grid; mask affine numerically matched after RAS"}
 for ax,name in enumerate(("x","y","z")):
  occ=np.flatnonzero(np.any(m,axis=tuple(i for i in range(3) if i!=ax)));g=np.diff(occ)-1
  row[name+"_occupied_slices"]=len(occ);row[name+"_first_index"]=int(occ[0]) if len(occ) else "";row[name+"_last_index"]=int(occ[-1]) if len(occ) else "";row[name+"_internal_empty_slices"]=int(np.maximum(g,0).sum()) if len(g) else 0;row[name+"_largest_gap"]=int(g.max()) if len(g) else 0
 row.update({"touch_x_min":bool(m[0].any()),"touch_x_max":bool(m[-1].any()),"touch_y_min":bool(m[:,0].any()),"touch_y_max":bool(m[:,-1].any()),"touch_z_min":bool(m[:,:,0].any()),"touch_z_max":bool(m[:,:,-1].any())})
 rows.append(row)
p=ROOT/"validation"/"spatial_extent_profiles.csv"
if p.exists():raise FileExistsError(str(p))
with p.open("w",encoding="utf-8-sig",newline="") as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
print("wrote",p,"rows",len(rows))
