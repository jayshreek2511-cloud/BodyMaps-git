import csv,hashlib,json,shutil
from pathlib import Path
import nibabel as nib,numpy as np
from scipy import ndimage as ndi
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
OUT=Path(r"D:\PanTS_P1_AutoCorrections_v14"); SRC=Path(r"D:\PanTS_P1_AutoCorrections_v13"); LAB=Path(r"D:\PanTS_data\labels")
PAIRS=[("PanTS_00000950","stomach"),("PanTS_00001802","stomach"),("PanTS_00003049","colon"),("PanTS_00001026","colon")]
NAMES={6:"colon",8:"duodenum",12:"kidney_left",13:"kidney_right",14:"liver",15:"lung_left",16:"lung_right",17:"pancreas",24:"spleen",25:"stomach"}
def csvread(p):
 with open(p,encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def csvwrite(p,rows):
 p.parent.mkdir(parents=True,exist_ok=True)
 with open(p,"w",encoding="utf-8-sig",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else []);w.writeheader();w.writerows(rows)
def sha(p):
 h=hashlib.sha256()
 with open(p,"rb") as f:
  for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
 return h.hexdigest()
def load(p):
 im=nib.load(str(p));can=nib.as_closest_canonical(im)
 return im,can,np.asanyarray(can.dataobj)
def match(a,b):return a[1].shape==b[1].shape and np.allclose(a[1].affine,b[1].affine,atol=1e-4,rtol=0)
def stats(m):
 m=np.asarray(m,bool)
 if not m.any():return (0,0,0,[])
 lab,n=ndi.label(m,structure=np.ones((3,3,3),np.uint8));sz=np.bincount(lab.ravel())[1:]
 return int(n),int(sz.max()),float(sz.max()/m.sum()),sorted(map(int,sz),reverse=True)
def dice(a,b):
 d=int(a.sum()+b.sum());return 2*int(np.count_nonzero(a&b))/d if d else ""
def iou(a,b):
 d=int(np.count_nonzero(a|b));return int(np.count_nonzero(a&b))/d if d else ""
def bbox(m):
 c=np.where(m)
 if not len(c[0]):return ""
 lo=[int(x.min()) for x in c];hi=[int(x.max()) for x in c];return json.dumps({"min":lo,"max":hi,"size":[hi[i]-lo[i]+1 for i in range(3)]})
def profile(m):
 occ=np.flatnonzero(np.any(m,axis=(0,1)));g=np.diff(occ)-1
 return {"z_slices":int(len(occ)),"z_first":int(occ[0]) if len(occ) else "","z_last":int(occ[-1]) if len(occ) else "","z_internal_empty":int(np.maximum(g,0).sum()) if len(g) else 0,"z_longest_gap":int(g.max()) if len(g) else 0}
def plane(a,p,i):return a[:,:,i].T if p=="axial" else a[:,i,:].T if p=="coronal" else a[i,:,:].T
def qidx(m,axis,q):
 x=np.flatnonzero(np.any(m,axis=tuple(j for j in range(3) if j!=axis)))
 return int(np.rint(np.quantile(x,q))) if len(x) else m.shape[axis]//2
def down(m,f=6):
 a=np.asarray(m,bool);pad=[(0,(-s)%f) for s in a.shape];a=np.pad(a,pad);s=a.shape
 return a.reshape(s[0]//f,f,s[1]//f,f,s[2]//f,f).any(axis=(1,3,5))
def figset(cid,org,ct,ref,raw,clean,comb,folder):
 folder.mkdir(parents=True,exist_ok=True);u=ref|raw|clean;planes=[("axial",2),("coronal",1),("sagittal",0)]
 inds={n:qidx(u,a,.5) for n,a in planes}
 fig,axs=plt.subplots(3,3,figsize=(13,11),constrained_layout=True)
 for r,(name,m,c) in enumerate([("Original",ref,"#00E5FF"),("DART raw",raw,"#FF4141"),("DART cleaned",clean,"#FF9A28")]):
  for j,(p,a) in enumerate(planes):
   i=inds[p];ax=axs[r,j];ax.imshow(np.clip((plane(ct,p,i).astype(float)+160)/400,0,1),cmap="gray",origin="lower",vmin=0,vmax=1)
   sl=plane(m,p,i)
   if sl.any():ax.contour(sl.astype(float),levels=[.5],colors=[c],linewidths=1)
   ax.set_title(f"{p} index {i}",fontsize=8);ax.set_xticks([]);ax.set_yticks([])
   if j==0:ax.set_ylabel(name)
 fig.suptitle(f"{cid} {org} | CT L40 W400 | cyan original, red raw, orange cleaned");fig.savefig(folder/"multiplanar_central.png",dpi=180);plt.close(fig)
 fig,axs=plt.subplots(3,3,figsize=(14,12),constrained_layout=True)
 for r,(p,a) in enumerate(planes):
  for j,q in enumerate((.2,.5,.8)):
   i=qidx(u,a,q);ax=axs[r,j];ax.imshow(np.clip((plane(ct,p,i).astype(float)+160)/400,0,1),cmap="gray",origin="lower",vmin=0,vmax=1)
   for m,c in [(ref,"#00E5FF"),(raw,"#FF4141"),(clean,"#FF9A28")]:
    sl=plane(m,p,i)
    if sl.any():ax.contour(sl.astype(float),levels=[.5],colors=[c],linewidths=.8)
   ax.set_title(f"{p} q{int(q*100)} index {i}",fontsize=8);ax.set_xticks([]);ax.set_yticks([])
 fig.suptitle(f"{cid} {org} | same union-extent slice indices | full extent");fig.savefig(folder/"full_extent_3x3.png",dpi=180);plt.close(fig)
 fig,axs=plt.subplots(2,3,figsize=(14,9),constrained_layout=True)
 for r,(name,cand) in enumerate([("raw",raw),("clean",clean)]):
  d=ref^cand
  for j,(p,a) in enumerate(planes):
   ctg=np.sum(d,axis=tuple(k for k in range(3) if k!=a));i=int(np.argmax(ctg)) if ctg.max() else inds[p]
   ax=axs[r,j];ax.imshow(np.clip((plane(ct,p,i).astype(float)+160)/400,0,1),cmap="gray",origin="lower",vmin=0,vmax=1)
   rr=plane(ref,p,i);cc=plane(cand,p,i)
   if (rr&~cc).any():ax.contourf((rr&~cc).astype(float),levels=[.5,1.5],colors=["#00E5FF"],alpha=.4)
   if (cc&~rr).any():ax.contourf((cc&~rr).astype(float),levels=[.5,1.5],colors=["#FF9A28"],alpha=.4)
   ax.set_title(f"{name} vs original: {p} index {i}",fontsize=8);ax.set_xticks([]);ax.set_yticks([])
 fig.suptitle(f"{cid} {org} | cyan reference-only; orange prediction-only");fig.savefig(folder/"difference_maps.png",dpi=180);plt.close(fig)
 fig=plt.figure(figsize=(14,5),constrained_layout=True)
 for j,(name,m,c) in enumerate([("Original",ref,"#00E5FF"),("DART raw",raw,"#FF4141"),("DART cleaned",clean,"#FF9A28")]):
  ax=fig.add_subplot(1,3,j+1,projection="3d");v=down(m)
  if v.any():ax.voxels(v,facecolors=c,edgecolor="none",alpha=.65)
  ax.set_title(name+" | block-max factor 6");ax.set_xlabel("R index");ax.set_ylabel("A index");ax.set_zlabel("S index");ax.view_init(24,-58)
 fig.suptitle(f"{cid} {org} | downsampled 3D voxel views, not meshes");fig.savefig(folder/"3d_voxel_views.png",dpi=160);plt.close(fig)
 tid={"colon":6,"stomach":25}[org];counts={}
 for v,n in NAMES.items():
  z=int(np.count_nonzero(raw&(comb==v)))
  if z and v!=tid:counts[f"{v}:{n}"]=z
 cfl=raw&(comb!=0)&(comb!=tid);iz=int(np.argmax(np.sum(cfl,axis=(0,1))) if cfl.any() else inds["axial"])
 fig,axs=plt.subplots(1,2,figsize=(10,4),constrained_layout=True);ax=axs[0];ax.imshow(np.clip((ct[:,:,iz].T.astype(float)+160)/400,0,1),cmap="gray",origin="lower",vmin=0,vmax=1)
 if raw[:,:,iz].any():ax.contour(raw[:,:,iz].T.astype(float),levels=[.5],colors=["#FF4141"])
 ax.set_title(f"CT + raw outline | axial index {iz}");
 if counts:
  axs[1].bar(list(counts),list(counts.values()));axs[1].tick_params(axis="x",rotation=55,labelsize=7)
 else:
  axs[1].text(.5,.5,"No raw candidate voxels intersected\nnon-target combined-label IDs",ha="center",va="center",transform=axs[1].transAxes,fontsize=11)
 axs[1].set_title("Raw voxels at non-target label IDs");fig.suptitle(f"{cid} | encoded ID co-occurrence, not anatomy");fig.savefig(folder/"neighbor_label_conflicts.png",dpi=160);plt.close(fig)
 return inds,iz
def main():
 if OUT.exists():raise FileExistsError("Refusing to overwrite "+str(OUT))
 for d in ["cases","figures","validation","reports","slicer","tests"]:(OUT/d).mkdir(parents=True,exist_ok=True)
 manifest=csvread(SRC/"case_selection_manifest.csv");look={(x["case_id"],x["organ"]):x for x in manifest}
 qcs={(x["case_id"],x["organ"]):x for x in csvread(SRC/"ten_case_qc.csv")}
 run={(x["case_id"],x["organ"]):x for x in csvread(SRC/"dart_fresh"/"metrics.csv")}
 prov=[];geo=[];conf=[];images=[];rows=[]
 for cid,org in PAIRS:
  m=look[(cid,org)];paths={"ct":Path(m["ct_path"]),"reference":Path(m["original_mask_path"]),"combined":LAB/cid/"combined_labels.nii.gz","raw":SRC/"dart_fresh"/"raw"/cid/(org+".nii.gz"),"clean":SRC/"dart_fresh"/"postprocessed"/cid/(org+".nii.gz")}
  if run[(cid,org)]["status"]!="ok" or not all(p.is_file() for p in paths.values()):raise RuntimeError("Missing/unverified input "+cid)
  ims={k:load(p) for k,p in paths.items()};ctmeta=ims["ct"]
  for k,(im,can,a) in ims.items():
   ok=match(ctmeta,(im,can,a));u=can.header.get_xyzt_units()[0]
   geo.append({"case_id":cid,"organ":org,"role":k,"path":str(paths[k]),"native_shape":str(im.shape),"native_axcodes":"".join(nib.aff2axcodes(im.affine)),"canonical_shape":str(can.shape),"canonical_axcodes":"".join(nib.aff2axcodes(can.affine)),"spacing":str(can.header.get_zooms()[:3]),"spatial_units":u,"affine_native":json.dumps(np.round(im.affine,8).tolist()),"affine_RAS":json.dumps(np.round(can.affine,8).tolist()),"matches_CT_after_RAS":ok,"tolerance":1e-4,"resampled":False})
   prov.append({"case_id":cid,"organ":org,"role":k,"path":str(paths[k]),"bytes":paths[k].stat().st_size,"sha256":sha(paths[k]),"spatial_units":u})
   if not ok:raise RuntimeError(f"Grid mismatch {cid} {k}; no resampling.")
  ct=ims["ct"][2];ref=ims["reference"][2]!=0;comb=ims["combined"][2];raw=ims["raw"][2]!=0;clean=ims["clean"][2]!=0
  for name,a in [("reference",ref),("raw",raw),("clean",clean)]:
   if not set(np.unique(a).tolist()).issubset({0,1}):raise ValueError(f"Nonbinary {cid}/{name}")
  cs={k:stats(x) for k,x in [("reference",ref),("raw",raw),("clean",clean)]};cnt={k:int(x.sum()) for k,x in [("reference",ref),("raw",raw),("clean",clean)]};tid={"colon":6,"stomach":25}[org];other={}
  for lid,nm in NAMES.items():
   for variant,x in [("reference",ref),("raw",raw),("clean",clean)]:
    n=int(np.count_nonzero(x&(comb==lid)))
    if n:conf.append({"case_id":cid,"organ":org,"variant":variant,"label_id":lid,"label_name":nm,"overlap_voxels":n,"fraction_of_mask":n/int(x.sum())})
    if variant=="raw" and lid!=tid and n:other[f"{lid}:{nm}"]=n
  nonraw=int(np.count_nonzero(raw&(comb!=0)&(comb!=tid)));nonclean=int(np.count_nonzero(clean&(comb!=0)&(comb!=tid)))
  prof={k:profile(x) for k,x in [("reference",ref),("raw",raw),("clean",clean)]}
  def hu(x):
   v=ct[x].astype(float);return {"n":int(v.size),"mean":float(v.mean()) if v.size else "","median":float(np.median(v)) if v.size else "","p5":float(np.percentile(v,5)) if v.size else "","p95":float(np.percentile(v,95)) if v.size else ""}
  units="CT="+str(ims["ct"][1].header.get_xyzt_units()[0])+"; reference="+str(ims["reference"][1].header.get_xyzt_units()[0])+"; raw="+str(ims["raw"][1].header.get_xyzt_units()[0])+"; clean="+str(ims["clean"][1].header.get_xyzt_units()[0]);spacing=ims["ct"][1].header.get_zooms()[:3]
  def ml(k):return cnt[k]*float(np.prod(spacing))/1000 if ims[k][1].header.get_xyzt_units()[0]=="mm" else ""
  row={"case_id":cid,"organ":org,"original_QA_status":m["original_QA_status"],"original_QA_reason":m["original_QA_reason"],"selection_stratum":m["selection_stratum"],"grid_status":"PASS numeric shape/affine after lossless RAS canonicalization","technical_status_v13":qcs[(cid,org)]["technical_status"],"anatomical_status":"ANATOMICAL_UNREVIEWED","CT_native_shape":str(ims["ct"][0].shape),"CT_native_axcodes":"".join(nib.aff2axcodes(ims["ct"][0].affine)),"RAS_shape":str(ims["ct"][1].shape),"CT_spacing":str(spacing),"units":units,"reference_voxels":cnt["reference"],"raw_voxels":cnt["raw"],"clean_voxels":cnt["clean"],"reference_mL_if_header_mm":ml("reference"),"raw_mL_if_header_mm":ml("raw"),"clean_mL_if_header_mm":ml("clean"),"dice_raw":dice(ref,raw),"dice_clean":dice(ref,clean),"iou_raw":iou(ref,raw),"iou_clean":iou(ref,clean),"raw_count_ratio":cnt["raw"]/cnt["reference"],"clean_count_ratio":cnt["clean"]/cnt["reference"],"components_ref_26":cs["reference"][0],"components_raw_26":cs["raw"][0],"components_clean_26":cs["clean"][0],"largest_fraction_ref":cs["reference"][2],"largest_fraction_raw":cs["raw"][2],"largest_fraction_clean":cs["clean"][2],"raw_component_sizes_desc":json.dumps(cs["raw"][3]),"clean_component_sizes_desc":json.dumps(cs["clean"][3]),"voxels_removed_by_cleanup":int(np.count_nonzero(raw&~clean)),"voxels_added_clean_vs_raw":int(np.count_nonzero(clean&~raw)),"clean_subset_of_raw":not bool(np.any(clean&~raw)),"ref_bbox_voxels":bbox(ref),"raw_bbox_voxels":bbox(raw),"clean_bbox_voxels":bbox(clean),"ref_slice_profile":json.dumps(prof["reference"]),"raw_slice_profile":json.dumps(prof["raw"]),"clean_slice_profile":json.dumps(prof["clean"]),"ref_HU":json.dumps(hu(ref)),"raw_HU":json.dumps(hu(raw)),"clean_HU":json.dumps(hu(clean)),"raw_non_target_ID_voxels":nonraw,"clean_non_target_ID_voxels":nonclean,"raw_non_target_ID_counts":json.dumps(other),"reference_vs_combined_target_dice":dice(ref,comb==tid),"note":"Voxel agreement and label-ID overlap are not anatomical truth."}
  rows.append(row);case=OUT/"cases"/(cid+"_"+org);md=case/"masks";md.mkdir(parents=True)
  for name,src in [("original_reference",paths["reference"]),("dart_raw",paths["raw"]),("dart_cleaned",paths["clean"])]:
   dst=md/(name+".nii.gz");shutil.copy2(src,dst)
   if sha(dst)!=sha(src):raise IOError("Mask copy hash mismatch")
  inds,iz=figset(cid,org,ct,ref,raw,clean,comb,OUT/"figures"/(cid+"_"+org));images.append({"case_id":cid,"organ":org,"central_slices":json.dumps(inds),"conflict_axial_index":iz})
  (case/"case_findings.json").write_text(json.dumps(row,indent=2),encoding="utf-8")
 # Include model/config provenance and all input hashes.
 model=Path(r"D:\PanTS_data\dart_seg\model.safetensors");config=Path(r"D:\PanTS_data\dart_seg\config.json")
 for role,p in [("dart_checkpoint",model),("dart_config",config)]:prov.append({"case_id":"","organ":"","role":role,"path":str(p),"bytes":p.stat().st_size,"sha256":sha(p),"spatial_units":""})
 for name,data in [("four_case_findings.csv",rows),("geometry_validation.csv",geo),("provenance_manifest.csv",prov),("neighbor_conflict_counts.csv",conf),("image_manifest.csv",images)]:
  csvwrite(OUT/("reports" if name=="four_case_findings.csv" else "validation")/name,data)
 before=[{"path":x["path"],"role":x["role"],"case_id":x["case_id"],"organ":x["organ"],"sha256_before":x["sha256"]} for x in prov];csvwrite(OUT/"validation"/"source_hashes_before.csv",before)
 after=[]
 for x in before:
  p=Path(x["path"]);h=sha(p) if p.is_file() else "";after.append({"path":str(p),"role":x["role"],"case_id":x["case_id"],"organ":x["organ"],"sha256_before":x["sha256_before"],"sha256_after":h,"unchanged":h==x["sha256_before"]})
 csvwrite(OUT/"validation"/"source_hashes_after.csv",after);same=all(x["unchanged"] for x in after)
 (OUT/"validation"/"source_hash_check.txt").write_text(f"Inputs checked: {len(after)}; unchanged: {sum(x['unchanged'] for x in after)}/{len(after)}; all_unchanged={same}. No source path was intentionally written. Prediction/reference copies are separate v14 files.\\n",encoding="utf-8")
 provtxt=(SRC/"model_provenance.txt").read_text(encoding="utf-8");(OUT/"reports"/"model_provenance.txt").write_text(provtxt+f"\\nPhase 6.8: model_sha256={sha(model)}; config_sha256={sha(config)}. Model not loaded; no inference run.\\n",encoding="utf-8")
 (OUT/"reports"/"review_form.csv").write_text("case_id,organ,original_defective,dart_recovers_missing_anatomy,dart_false_positives,candidate_better,further_correction_needed,comments,reviewer,date\\n"+"".join(f"{c},{o},,,,,,,,\\n" for c,o in PAIRS),encoding="utf-8")
 report=["PHASE 6.8 FOUR-CASE PILOT","No inference or resampling was performed. Original CTs and labels were not written. Existing v13 raw/clean predictions were reused; masks were copied byte-for-byte.",
 "Geometry: CT, separate reference, combined labelmap, raw and clean shapes/affines match after nibabel.as_closest_canonical (axis reindexing only), tolerance 1e-4. Native orientation and affines are recorded in geometry_validation.csv.",
 "Spatial units: CT headers declare mm. Stomach reference headers declare mm; colon reference and all raw/clean prediction headers declare unknown. Physical volumes are therefore omitted for masks with unknown units; voxel counts are primary. CT-grid world coords are inherited from the matching CT affine.",
 "DART model/config hashes are in model_provenance.txt. V13 used selected-organ prompts and 26-connectivity cleanup retaining components strictly greater than 3,000 voxels. No further cleanup was applied.",
 "NNInteractive was not run. Local package 2.7.0 and model directory exist, but no valid anatomical prompt locations were available. No service contacted or started.",
 "No additional candidate D was justified or created. All anatomy remains UNREVIEWED. Dice is agreement with existing masks, not correctness. 3D panels use block-max voxel rendering, not triangulated meshes."]
 for r in rows:
  report += ["",f"{r['case_id']} {r['organ']} | {r['grid_status']} | {r['anatomical_status']}",f"voxels ref/raw/clean={r['reference_voxels']}/{r['raw_voxels']}/{r['clean_voxels']}; Dice={r['dice_raw']:.6f}/{r['dice_clean']:.6f}; IoU={r['iou_raw']:.6f}/{r['iou_clean']:.6f}; count ratios={r['raw_count_ratio']:.4f}/{r['clean_count_ratio']:.4f}.",f"26-components ref/raw/clean={r['components_ref_26']}/{r['components_raw_26']}/{r['components_clean_26']}; cleanup removed {r['voxels_removed_by_cleanup']} voxels; non-target combined IDs raw/clean={r['raw_non_target_ID_voxels']}/{r['clean_non_target_ID_voxels']}; raw label counts={r['raw_non_target_ID_counts']}."]
 report += ["","Limitations: no independent expert ground truth; source annotations may be wrong; model omissions and false positives remain possible; four selected pairs are not representative; label-ID overlap is not anatomy; unknown mask units limit physical volume claims; 3D downsampling is approximate; Slicer was not detected in PATH/common locations, so its script is not interactively tested.","Next steps: obtain expert review of CT overlays and Slicer views, record defects/omissions/false positives and preferred mask, then decide whether a separate refinement is warranted."]
 (OUT/"phase68_final_report.txt").write_text("\\n".join(report)+"\\n",encoding="utf-8")
 scrip=r'''import csv,os
from pathlib import Path
import numpy as np,vtk,slicer
ROOT=Path(__file__).resolve().parents[1];M=ROOT/"validation"/"provenance_manifest.csv";CASE=os.environ.get("PHASE68_CASE_ID","PanTS_00000950")
rows=list(csv.DictReader(M.open(encoding="utf-8-sig",newline="")));cr=[r for r in rows if r["case_id"]==CASE and r["role"]=="ct"];orgs={r["organ"] for r in rows if r["case_id"]==CASE and r["organ"]}
if len(cr)!=1 or len(orgs)!=1:raise RuntimeError("Set PHASE68_CASE_ID to one of the four cases")
org=next(iter(orgs));ct=slicer.util.loadVolume(cr[0]["path"],{"name":CASE+"_CT"});ct.GetDisplayNode().SetWindowLevel(400,40);dims=tuple(ct.GetImageData().GetDimensions())
def mat(n):
 m=vtk.vtkMatrix4x4();n.GetIJKToRASMatrix(m);return np.array([[m.GetElement(i,j) for j in range(4)] for i in range(4)])
aff=mat(ct);logic=slicer.modules.segmentations.logic()
for fn,name,color in [("original_reference.nii.gz","Original annotation",(0,.9,1)),("dart_raw.nii.gz","DART raw",(1,.2,.2)),("dart_cleaned.nii.gz","DART cleaned",(1,.6,.12))]:
 p=ROOT/"cases"/(CASE+"_"+org)/"masks"/fn;lab=slicer.util.loadLabelVolume(str(p))
 if tuple(lab.GetImageData().GetDimensions())!=dims or not np.allclose(mat(lab),aff,atol=1e-4,rtol=0):slicer.mrmlScene.RemoveNode(lab);raise RuntimeError("Grid mismatch; overlay refused")
 seg=slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode",CASE+"_"+name.replace(" ","_"));seg.CreateDefaultDisplayNodes();seg.SetReferenceImageGeometryParameterFromVolumeNode(ct)
 if not logic.ImportLabelmapToSegmentationNode(lab,seg):raise RuntimeError("Import failed")
 slicer.mrmlScene.RemoveNode(lab);s=seg.GetSegmentation();sid=s.GetNthSegmentID(0);s.GetSegment(sid).SetName(name);s.GetSegment(sid).SetColor(*color);d=seg.GetDisplayNode();d.SetOpacity2DFill(.14);d.SetOpacity2DOutline(.95);d.SetOpacity3D(.3);d.SetVisibility(True);seg.CreateClosedSurfaceRepresentation()
slicer.app.layoutManager().setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView);slicer.util.setSliceViewerLayers(background=ct);slicer.util.resetSliceViews();print("Loaded",CASE,org,"with grids checked.")
'''
 (OUT/"slicer"/"load_review_case.py").write_text(scrip,encoding="utf-8")
 (OUT/"slicer"/"README.md").write_text("""Slicer was not detected in PATH or common Program Files locations; the loader is provided but not interactively tested.
Open Slicer, set a case in the Python console: import os; os.environ["PHASE68_CASE_ID"]="PanTS_00000950"
Then run: exec(open(r"D:\\PanTS_P1_AutoCorrections_v14\\slicer\\load_review_case.py",encoding="utf-8").read())
The script loads the CT from provenance_manifest.csv and exact mask copies, checks dimensions and IJK-to-RAS matrices, and configures four-up views. It does not save or modify source files.
""",encoding="utf-8")
 print("Built",len(rows),"pairs; no inference; output",OUT)
 for r in rows:print(r["case_id"],r["organ"],"vox",r["reference_voxels"],r["raw_voxels"],r["clean_voxels"],"Dice",r["dice_raw"],r["dice_clean"],"components",r["components_ref_26"],r["components_raw_26"],r["components_clean_26"],"other labels",r["raw_non_target_ID_counts"])
if __name__=="__main__":main()
