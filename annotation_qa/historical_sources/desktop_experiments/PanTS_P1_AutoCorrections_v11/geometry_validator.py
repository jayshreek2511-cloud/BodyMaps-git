"""Header-only NIfTI geometry inspection; no resampling or header writes."""
from __future__ import annotations
from pathlib import Path
import numpy as np
import nibabel as nib

UNIT_TO_MM={'meter':1000.0,'mm':1.0,'micron':0.001}

def inspect_nifti(path):
    p=Path(path); img=nib.load(str(p)); shape=tuple(int(x) for x in img.shape[:3])
    if len(img.shape)<3 or len(img.shape)>3: raise ValueError(f'expected 3D NIfTI, got shape {img.shape}')
    hdr=img.header; spatial_unit=hdr.get_xyzt_units()[0]
    qform,qcode=hdr.get_qform(coded=True); sform,scode=hdr.get_sform(coded=True)
    aff=np.asarray(img.affine,dtype=float)
    zooms=tuple(float(x) for x in hdr.get_zooms()[:3])
    axcodes=tuple(nib.aff2axcodes(aff))
    io=nib.orientations.io_orientation(aff)
    ras=nib.orientations.axcodes2ornt(('R','A','S'))
    transform=nib.orientations.ornt_transform(io,ras)
    canon_aff=aff @ nib.orientations.inv_ornt_aff(transform,shape)
    canon_shape=tuple(shape[i] for i in np.argsort(transform[:,0].astype(int)))
    qarr=np.asarray(qform,dtype=float) if qform is not None else None
    sarr=np.asarray(sform,dtype=float) if sform is not None else None
    q_s_diff=float(np.max(np.abs(qarr-sarr))) if qarr is not None and sarr is not None else None
    scale=UNIT_TO_MM.get(spatial_unit)
    mm_aff=canon_aff.copy()*scale if scale is not None else None
    spacing_mm=tuple(float(x) for x in (np.linalg.norm(canon_aff[:3,:3],axis=0)*scale if scale else [np.nan]*3))
    return {'path':str(p),'shape':shape,'affine':aff.tolist(),'canonical_shape':canon_shape,'canonical_affine':canon_aff.tolist(),'axcodes':axcodes,'voxel_spacing_native':zooms,'spatial_unit':spatial_unit,'spacing_mm':spacing_mm,'unit_scale_to_mm':scale,'qform':qarr.tolist() if qarr is not None else None,'qform_code':int(qcode or 0),'sform':sarr.tolist() if sarr is not None else None,'sform_code':int(scode or 0),'qform_sform_max_abs_diff':q_s_diff,'dtype':str(hdr.get_data_dtype())}

def compare_grids(a,b,atol=1e-4):
    """Compare canonical voxel grid; unknown-unit affine equality is labeled explicitly."""
    if a['canonical_shape']!=b['canonical_shape']:
        return {'aligned':False,'status':'shape_mismatch','shape_a':a['canonical_shape'],'shape_b':b['canonical_shape'],'affine_max_abs_diff':None,'units_trustworthy':False}
    if a['unit_scale_to_mm'] is not None and b['unit_scale_to_mm'] is not None:
        aa=np.asarray(a['canonical_affine'])*a['unit_scale_to_mm']; bb=np.asarray(b['canonical_affine'])*b['unit_scale_to_mm']; unit_ok=True
    else:
        aa=np.asarray(a['canonical_affine']); bb=np.asarray(b['canonical_affine']); unit_ok=False
    delta=float(np.max(np.abs(aa-bb)))
    aligned=bool(np.allclose(aa,bb,atol=atol,rtol=0))
    return {'aligned':aligned,'status':('aligned_mm' if aligned and unit_ok else 'aligned_units_unknown' if aligned else 'affine_mismatch'),'shape_a':a['canonical_shape'],'shape_b':b['canonical_shape'],'affine_max_abs_diff':delta,'units_trustworthy':unit_ok}

def compare_qs(info,atol=1e-4):
    d=info['qform_sform_max_abs_diff']
    return {'available':d is not None,'consistent':None if d is None else d<=atol,'max_abs_diff':d,'codes':(info['qform_code'],info['sform_code'])}

