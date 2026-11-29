"""Builds v12 pilot QC tables and consistent full-volume visual comparisons. Read-only inputs; new outputs only under this folder."""
from __future__ import annotations
import csv, hashlib, json, math, sys
from pathlib import Path
import nibabel as nib
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from scipy import ndimage as ndi

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(Path(r'D:\PanTS_P1_AutoCorrections_v11')))
from geometry_validator import inspect_nifti, compare_grids
from pants_label_adapter import PUBLISHED_PANTS, organ_id
CT_ROOT=Path(r'D:\PanTS_data\dart_candidate_full_2068_v1\ct')
LABELS=Path(r'D:\PanTS_data\labels')
V6=Path(r'D:\PanTS_P1_AutoCorrections_v6\predictions')
V11=Path(r'D:\PanTS_P1_AutoCorrections_v11\dart_fresh_5444')
CASES=[('PanTS_00005444','stomach'),('PanTS_00002532','colon'),('PanTS_00003091','colon')]
NEIGHBORS=['liver','kidney_left','kidney_right','spleen','pancreas','lung_left','lung_right']
COLORS={'original':'#00D5FF','dart_raw':'#FF4545','dart_clean':'#FFD23F','lung_left':'#00FF7F','lung_right':'#FF4DE1','conflict':'#FFFF00'}
STRUCT=np.ones((3,3,3),dtype=bool)

def sha256(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def load_canonical(path):
 img=nib.as_closest_canonical(nib.load(str(path)))
 data=np.asanyarray(img.dataobj)
 if data.ndim!=3:raise ValueError(f'expected 3D NIfTI: {path}, got {data.shape}')
 return img,data

def world(affine,ijk):
 return (np.asarray(affine)@np.array([ijk[0],ijk[1],ijk[2],1.0]))[:3]

def quantile_slice(mask,axis,q):
 occupied=np.flatnonzero(mask.sum(axis=tuple(i for i in range(3) if i!=axis))>0)
 if not len(occupied):return mask.shape[axis]//2
 return int(np.quantile(occupied,q).round())

def plane(arr,axis,index):
 if axis==2:return arr[:,:,index].T
 if axis==1:return arr[:,index,:].T
 return arr[index,:,:].T

def plane_world(affine,axis,index):
 ijk=[0,0,0]; ijk[axis]=index
 # use volume midpoint on other axes for an interpretable physical slice coordinate
 return world(affine,[index if k==axis else 0 for k in range(3)])[axis]

def draw_mask(ax,mask,axis,index,color,*,fill=True,alpha=.16,lw=.7):
 sl=plane(mask.astype(np.uint8),axis,index)
 if np.any(sl):
  if fill:ax.imshow(np.ma.masked_where(sl==0,sl),cmap=matplotlib.colors.ListedColormap([color]),alpha=alpha,origin='lower',interpolation='nearest')
  ax.contour(sl,levels=[.5],colors=[color],linewidths=lw,origin='lower')

def metrics_for(mask,ref,ct_img,grid_status,candidate,mask_path,neighbors,combined,organ_id_value):
 mask=np.asarray(mask)>0; ref=np.asarray(ref)>0; vox=int(mask.sum()); refvox=int(ref.sum())
 spacing=np.asarray(ct_img.header.get_zooms()[:3],dtype=float); voxel_ml=float(np.prod(spacing)/1000.)
 if vox:
  coords=np.where(mask); lo=np.array([int(x.min()) for x in coords]); hi=np.array([int(x.max()) for x in coords]); extent=(hi-lo+1)*spacing
  labels,ncomp=ndi.label(mask,structure=STRUCT); sizes=np.bincount(labels.ravel())[1:]; largest=float(sizes.max()/vox) if len(sizes) else 0.
  occ=(mask.sum(axis=(0,1))>0); zlo,zhi=int(np.flatnonzero(occ)[0]),int(np.flatnonzero(occ)[-1]); filled=int(occ.sum()); zfill=filled/(zhi-zlo+1)
  eroded=ndi.binary_erosion(mask,structure=STRUCT,border_value=0); surface=float(np.count_nonzero(mask&~eroded)/vox)
  edge={'x_min':bool(mask[0,:,:].any()),'x_max':bool(mask[-1,:,:].any()),'y_min':bool(mask[:,0,:].any()),'y_max':bool(mask[:,-1,:].any()),'z_min':bool(mask[:,:,0].any()),'z_max':bool(mask[:,:,-1].any())}
 else:
  extent=np.zeros(3); ncomp=0; largest=0.; zlo=zhi=-1; filled=0; zfill=0.; surface=0.; edge={k:False for k in ('x_min','x_max','y_min','y_max','z_min','z_max')}
 inter=int(np.count_nonzero(mask&ref)); dice=float(2*inter/(vox+refvox)) if vox+refvox else ''
 overlaps={};
 for name,arr in neighbors.items():
  overlaps[name]=int(np.count_nonzero(mask&arr))/vox if vox else ''
 non_target=''; non_target_vox=''; combined_status='not_available'
 if combined is not None:
  combined_status=combined['grid_status']
  if combined['aligned']:
   vals=combined['data']; non_target_mask=(vals!=0)&(vals!=organ_id_value)
   non_target_vox=int(np.count_nonzero(mask&non_target_mask)); non_target=non_target_vox/vox if vox else ''
 return {'candidate':candidate,'mask_path':str(mask_path),'mask_sha256':sha256(mask_path),'grid_status':grid_status,'binary':bool(set(np.unique(mask.astype(np.uint8)).tolist())<= {0,1}),
  'voxels':vox,'volume_ml':vox*voxel_ml,'reference_voxels':refvox,'reference_volume_ml':refvox*voxel_ml,'dice_vs_reference':dice,
  'volume_ratio_to_reference':(vox/refvox if refvox else ''),'n_components_26':int(ncomp),'largest_component_fraction':largest,
  'bbox_x_mm':float(extent[0]),'bbox_y_mm':float(extent[1]),'bbox_z_mm':float(extent[2]),'z_min_index':zlo,'z_max_index':zhi,'occupied_z_slices':filled,'z_slice_fill_fraction':float(zfill),'surface_voxel_fraction':surface,
  **{f'touches_{k}':v for k,v in edge.items()},**{f'overlap_{k}_fraction':v for k,v in overlaps.items()},
  'combined_grid_status':combined_status,'combined_non_target_overlap_voxels':non_target_vox,'combined_non_target_overlap_fraction':non_target}

def surface_points(mask,affine,max_points=6000):
 mask=np.asarray(mask)>0
 if not mask.any():return np.empty((0,3))
 surf=mask&~ndi.binary_erosion(mask,structure=STRUCT,border_value=0)
 coords=np.argwhere(surf)
 step=max(1,math.ceil(len(coords)/max_points)); coords=coords[::step]
 hom=np.column_stack((coords,np.ones(len(coords))))
 return (np.asarray(affine)@hom.T).T[:,:3]

def create_visual(case,organ,ct_img,ct,ref,raw,clean,lungs,outdir):
 path=outdir/f'case_{case[-5:]}_{organ}_comparison.png'
 path3=outdir/f'case_{case[-5:]}_{organ}_3d_comparison.png'
 if path.exists() or path3.exists():raise FileExistsError('refusing to overwrite existing visualization')
 cmap={'Original':(ref,COLORS['original']),'DART raw':(raw,COLORS['dart_raw']),'DART cleaned':(clean,COLORS['dart_clean'])}
 qs=[.25,.50,.75]; axes=[2,1,0]; plane_names=['Axial','Coronal','Sagittal']; slices=[[quantile_slice(ref,axis,q) for q in qs] for axis in axes]
 fig,axs=plt.subplots(3,3,figsize=(15,13),constrained_layout=True)
 for r,axis in enumerate(axes):
  for c,(title,(shown,color)) in enumerate(cmap.items()):
   ax=axs[r,c]; idx=slices[r][1]
   bg=plane(ct,axis,idx).astype(np.float32); ax.imshow(np.clip(bg,-160,240),cmap='gray',vmin=-160,vmax=240,origin='lower')
   if title=='Original':draw_mask(ax,ref,axis,idx,COLORS['original'])
   else:
    draw_mask(ax,ref,axis,idx,COLORS['original'],fill=False,alpha=0,lw=.9)
    draw_mask(ax,shown,axis,idx,color,fill=True,alpha=.15,lw=.75)
    if organ=='colon':
     conflict=shown & (lungs.get('lung_left',np.zeros_like(shown))|lungs.get('lung_right',np.zeros_like(shown)))
     draw_mask(ax,conflict,axis,idx,COLORS['conflict'],fill=True,alpha=.32,lw=.6)
   if organ=='colon':
    for lname,lcolor in [('lung_left',COLORS['lung_left']),('lung_right',COLORS['lung_right'])]:
     if lname in lungs:draw_mask(ax,lungs[lname],axis,idx,lcolor,fill=False,alpha=0,lw=.45)
   mm=world(ct_img.affine,[idx if k==axis else (ct.shape[k]-1)/2 for k in range(3)])[axis]
   ax.set_title(f'{plane_names[r]} | idx {idx} | RAS {"XYZ"[axis]}={mm:.1f} mm\n{title} | CT L40 W400',fontsize=9)
   if r==0:ax.set_xlabel('X (RAS mm)'); ax.set_ylabel('Y (RAS mm)')
   elif r==1:ax.set_xlabel('X (RAS mm)'); ax.set_ylabel('Z (RAS mm)')
   else:ax.set_xlabel('Y (RAS mm)'); ax.set_ylabel('Z (RAS mm)')
   ax.set_aspect('equal')
 fig.suptitle(f'{case} | {organ} | full-volume aligned comparison (lossless RAS axis reorientation only)',fontsize=14)
 legend=[Patch(facecolor=COLORS['original'],alpha=.45,label='Original'),Patch(facecolor=COLORS['dart_raw'],alpha=.45,label='DART raw'),Patch(facecolor=COLORS['dart_clean'],alpha=.55,label='DART cleaned'),Patch(facecolor=COLORS['conflict'],alpha=.8,label='Candidate ∩ lung labels')]
 if organ=='colon': legend += [Patch(facecolor=COLORS['lung_left'],label='lung_left boundary'),Patch(facecolor=COLORS['lung_right'],label='lung_right boundary')]
 fig.legend(handles=legend,loc='lower center',ncol=len(legend),fontsize=9);fig.savefig(path,dpi=180,bbox_inches='tight');plt.close(fig)
 # Same RAS physical limits and camera for three side-by-side 3D point-cloud surface views.
 masks=[('Original',ref,COLORS['original']),('DART raw',raw,COLORS['dart_raw']),('DART cleaned',clean,COLORS['dart_clean'])]
 clouds=[surface_points(m,ct_img.affine) for _,m,_ in masks]
 if organ=='colon': clouds += [surface_points(x,ct_img.affine,3000) for x in lungs.values()]
 points=np.concatenate([x for x in clouds if len(x)],axis=0) if any(len(x) for x in clouds) else np.zeros((1,3))
 lo=points.min(0);hi=points.max(0);pad=np.maximum((hi-lo)*.06,1.)
 fig=plt.figure(figsize=(15,5),constrained_layout=True)
 for i,(title,mask,color) in enumerate(masks,1):
  ax=fig.add_subplot(1,3,i,projection='3d')
  refpts=surface_points(ref,ct_img.affine)
  if title!='Original' and len(refpts):ax.scatter(*refpts.T,s=.18,c=COLORS['original'],alpha=.22,depthshade=False)
  pts=surface_points(mask,ct_img.affine)
  if len(pts):ax.scatter(*pts.T,s=.18,c=color,alpha=.45,depthshade=False)
  if organ=='colon':
   for n,lcolor in [('lung_left',COLORS['lung_left']),('lung_right',COLORS['lung_right'])]:
    if n in lungs:
     lp=surface_points(lungs[n],ct_img.affine,2500)
     if len(lp):ax.scatter(*lp.T,s=.12,c=lcolor,alpha=.18,depthshade=False)
  ax.set_xlim(lo[0]-pad[0],hi[0]+pad[0]);ax.set_ylim(lo[1]-pad[1],hi[1]+pad[1]);ax.set_zlim(lo[2]-pad[2],hi[2]+pad[2]);ax.set_box_aspect(np.maximum(hi-lo,1))
  ax.view_init(elev=20,azim=-60);ax.set_title(title);ax.set_xlabel('RAS X mm');ax.set_ylabel('RAS Y mm');ax.set_zlabel('RAS Z mm')
 fig.suptitle(f'{case} | {organ} | 3D surfaces: original boundary shown cyan on candidate views',fontsize=13)
 fig.savefig(path3,dpi=180,bbox_inches='tight');plt.close(fig)
 return path,path3,slices

def main():
 vis=HERE/'visuals';vis.mkdir(exist_ok=True)
 qc=[];selected=[];metric_rows=[];prov=[]
 for case,organ in CASES:
  ct_path=CT_ROOT/case/'ct.nii.gz';ref_path=LABELS/case/'segmentations'/f'{organ}.nii.gz'
  raw_path=(V11/'raw'/case/f'{organ}.nii.gz') if case=='PanTS_00005444' else (HERE/'dart_fresh'/'raw'/case/f'{organ}.nii.gz')
  clean_path=(V11/'postprocessed'/case/f'{organ}.nii.gz') if case=='PanTS_00005444' else (HERE/'dart_fresh'/'postprocessed'/case/f'{organ}.nii.gz')
  ct_img,ct=load_canonical(ct_path); ref_img,ref0=load_canonical(ref_path); ref=np.asarray(ref0)>0
  ctinfo,refinfo=inspect_nifti(ct_path),inspect_nifti(ref_path); ref_grid=compare_grids(ctinfo,refinfo)
  if not ref_grid['aligned']:raise RuntimeError(f'{case} {organ} CT/reference mismatch; refusing visuals')
  raw_img,raw0=load_canonical(raw_path);clean_img,clean0=load_canonical(clean_path);raw=np.asarray(raw0)>0;clean=np.asarray(clean0)>0
  raw_grid=compare_grids(ctinfo,inspect_nifti(raw_path));clean_grid=compare_grids(ctinfo,inspect_nifti(clean_path))
  if not raw_grid['aligned'] or not clean_grid['aligned']:raise RuntimeError(f'{case} {organ} prediction grid mismatch')
  neighbors={}
  for name in NEIGHBORS:
   p=LABELS/case/'segmentations'/f'{name}.nii.gz'
   if p.is_file():
    ni,na=load_canonical(p)
    if compare_grids(ctinfo,inspect_nifti(p))['aligned']:neighbors[name]=np.asarray(na)>0
  compath=LABELS/case/'combined_labels.nii.gz'; cimg,ca=load_canonical(compath); cg=compare_grids(ctinfo,inspect_nifti(compath))
  combined={'data':np.asarray(ca),'aligned':bool(cg['aligned']),'grid_status':cg['status']}
  oid=organ_id(organ,profile='published_pants_v1')
  masks=[('original',ref,ref_path,ref_grid['status']),('dart_raw',raw,raw_path,raw_grid['status']),('dart_clean',clean,clean_path,clean_grid['status'])]
  results=[]
  for cand,mask,path,grid in masks:
   row=metrics_for(mask,ref,ct_img,grid,cand,path,neighbors,combined,oid)
   row.update(case_id=case,organ=organ,geometry_units_trustworthy=grid=='aligned_mm',non_target_merge_safe=bool(row['combined_non_target_overlap_voxels']==0) if isinstance(row['combined_non_target_overlap_voxels'],int) else '')
   # Technical validity is recorded separately from anatomical acceptance.
   if grid.startswith('shape_mismatch') or grid.startswith('affine_mismatch') or not row['binary'] or not row['voxels']:
    row.update(qc_status='FAIL',qc_reason='technical geometry/binary/empty-mask failure')
   else:
    row.update(qc_status='REVIEW',qc_reason='no independent anatomical adjudication; reference agreement, volume, components and label conflicts are descriptive only')
   qc.append(row);results.append(row)
  v6raw=V6/'raw'/case/f'{organ}.nii.gz'; old_status='missing';old_dice='';old_exact=''
  if v6raw.is_file():
   oi,oa=load_canonical(v6raw);oa=np.asarray(oa)>0
   if oa.shape==raw.shape:old_dice=float(2*np.count_nonzero(raw&oa)/(raw.sum()+oa.sum())) if raw.sum()+oa.sum() else 1.;old_exact=bool(np.array_equal(raw,oa));old_status='compared'
  metric_path=(HERE/'dart_fresh'/'metrics.csv') if case!='PanTS_00005444' else (V11.parent/'dart_fresh_5444'/'metrics.csv')
  with metric_path.open(encoding='utf-8-sig',newline='') as f:
   dm=next(r for r in csv.DictReader(f) if r['case_id']==case and r['organ']==organ)
  outrow={'case_id':case,'organ':organ,'status':dm['status'],'reused_v11_inference':case=='PanTS_00005444','inference_seconds':dm['seconds'],'voxel_volume_ml':dm['voxel_volume_ml'],'label_ml':dm['label_ml'],'raw_ml':dm['raw_ml'],'clean_ml':dm['clean_ml'],'dice_raw':dm['dice_raw'],'dice_clean':dm['dice_clean'],'volume_ratio_raw':dm['volume_ratio_raw'],'n_components_label':dm['n_components_label'],'n_components_raw':dm['n_components_raw'],'n_components_clean':dm['n_components_clean'],'voxels_removed':dm['voxels_removed'],'fraction_raw_in_lungs':dm['fraction_of_raw_pred_inside_label_lungs'],'fresh_vs_v6_dice':old_dice,'fresh_equals_v6_voxelwise':old_exact,'fresh_vs_v6_status':old_status,'ct_sha256':sha256(ct_path),'reference_sha256':sha256(ref_path),'raw_sha256':sha256(raw_path),'clean_sha256':sha256(clean_path),'checkpoint_sha256':'38c85203248cedcfef8fd79b549090c477735eb1d2681d71511b9652516dabb9','config_sha256':'80b3f6d8fee49888f5abba72fafba726b259354903973da8798eff89ea548e3d','reference_grid_status':ref_grid['status'],'combined_grid_status':cg['status']}
  metric_rows.append(outrow)
  concerns=[]
  if ref_grid['status']!='aligned_mm':concerns.append('reference spatial units unknown')
  if cg['status']!='aligned_mm':concerns.append('combined grid units unknown')
  if any((r['combined_non_target_overlap_voxels'] or 0)>0 for r in results[1:]):concerns.append('candidate overlaps non-target combined labels; no merge attempted')
  if organ=='colon' and any((r.get('overlap_lung_left_fraction') or 0)>0 or (r.get('overlap_lung_right_fraction') or 0)>0 for r in results[1:]):concerns.append('candidate overlaps separate lung labels; displayed as a conflict only')
  if float(dm['volume_ratio_raw'])<1 or float(dm['volume_ratio_raw'])>1:concerns.append('candidate/reference volumes differ; no volume cutoff applied')
  for r in results:
   selected.append({'case_id':case,'organ':organ,'candidate':r['candidate'],'qc_status':r['qc_status'],'technical_geometry_status':r['grid_status'],'reason':' ; '.join(concerns) if r['candidate']!='original' else 'Reference retained unchanged; human review pending.','human_approved':False,'recommendation':'review_before_any_use'})
  create_visual(case,organ,ct_img,ct,ref,raw,clean,neighbors,vis)
 # Exclusive-create all tables; the output root is new.
 def write_csv(name,rows):
  p=HERE/name
  if p.exists():raise FileExistsError(p)
  fields=list(dict.fromkeys(k for r in rows for k in r))
  with p.open('x',encoding='utf-8',newline='') as f:
   w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
 write_csv('qc_results.csv',qc);write_csv('candidate_selection_report.csv',selected);write_csv('three_case_metrics.csv',metric_rows)
 print('cases',len(CASES),'fresh_inferences',2,'reused_inferences',1,'candidate_masks',6,'qc_rows',len(qc),'candidate_rows',len(selected))
 print('qc_status_counts',{s:sum(r['qc_status']==s for r in qc) for s in ('PASS','REVIEW','FAIL')})
 print('tables',HERE/'qc_results.csv',HERE/'candidate_selection_report.csv',HERE/'three_case_metrics.csv')
 print('visuals',len(list(vis.glob('*.png'))),'in',vis)
if __name__=='__main__':main()

