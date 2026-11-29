import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np,nibabel as nib
from ct_path_resolver import resolve_ct,read_manifest,CTResolutionError,AmbiguousCTError
from geometry_validator import inspect_nifti,compare_grids,compare_qs
from pants_label_adapter import PUBLISHED_PANTS,LEGACY_BODYMAPS,organ_id,convert_label_volume
import pytest

def test_ct_resolution_manifest_and_roots(tmp_path):
    case='PanTS_00000001'; p=tmp_path/'root'/case/'ct.nii.gz'; p.parent.mkdir(parents=True); p.touch()
    manifest=tmp_path/'m.csv'; manifest.write_text(f'case_id,ct_path\n{case},{p}\n',encoding='utf-8')
    assert resolve_ct(case,manifest=read_manifest(manifest))==p.resolve()
    assert resolve_ct(case,roots=[p.parents[1]])==p.resolve()

def test_ct_resolution_missing_wrong_case_and_ambiguous(tmp_path):
    case='PanTS_00000002'; other=tmp_path/'root'/'PanTS_00000003'/'ct.nii.gz'; other.parent.mkdir(parents=True); other.touch()
    with pytest.raises(CTResolutionError):resolve_ct(case,roots=[tmp_path/'root'])
    with pytest.raises(CTResolutionError):resolve_ct(case,manifest={case:{'ct_path':str(other)}})
    a=tmp_path/'a'/case/'ct.nii.gz';b=tmp_path/'b'/case/'ct.nii.gz';a.parent.mkdir(parents=True);b.parent.mkdir(parents=True);a.touch();b.touch()
    with pytest.raises(AmbiguousCTError):resolve_ct(case,roots=[tmp_path/'a',tmp_path/'b'])

def test_geometry_canonical_grid_and_mismatch(tmp_path):
    arr=np.zeros((3,4,5),np.uint8); aff=np.diag([-2.,2.,3.,1.]);aff[0,3]=4
    a=tmp_path/'a.nii.gz';b=tmp_path/'b.nii.gz';c=tmp_path/'c.nii.gz'
    img1=nib.Nifti1Image(arr,aff); img1.set_qform(aff,code=1); img1.set_sform(aff,code=1); nib.save(img1,a); img2=nib.Nifti1Image(arr,aff); img2.set_qform(aff,code=1); img2.set_sform(aff,code=1); nib.save(img2,b)
    # Same grid when affine/data are actually the same.
    nib.save(img2,b)
    info1,info2=inspect_nifti(a),inspect_nifti(b)
    assert compare_grids(info1,info2)['aligned']
    assert compare_qs(info1)['available']
    aff2=aff.copy();aff2[0,3]+=.01;nib.save(nib.Nifti1Image(arr,aff2),c)
    assert compare_grids(info1,inspect_nifti(c))['status']=='affine_mismatch'
    nib.save(nib.Nifti1Image(np.zeros((4,4,5),np.uint8),aff),c)
    assert compare_grids(info1,inspect_nifti(c))['status']=='shape_mismatch'

def test_dataset_scoped_mappings_and_explicit_conversion():
    assert len(PUBLISHED_PANTS)==28 and 0 not in PUBLISHED_PANTS
    assert organ_id('colon',profile='published_pants_v1')==6
    assert organ_id('lung_left',profile='published_pants_v1')==15
    assert organ_id('lung_right',profile='published_pants_v1')==16
    assert organ_id('stomach',profile='published_pants_v1')==25
    assert organ_id('stomach',profile='legacy_bodymaps_git')==26
    assert [(i,PUBLISHED_PANTS[i],LEGACY_BODYMAPS[i]) for i in range(22,29)]==[(22,'postcava','pancreatic_lesion'),(23,'prostate','postcava'),(24,'spleen','prostate'),(25,'stomach','spleen'),(26,'superior_mesenteric_artery','stomach'),(27,'veins','superior_mesenteric_artery'),(28,'pancreatic_lesion','veins')]
    x=np.array([0,6,22,25,28],dtype=np.uint8)
    y=convert_label_volume(x,source_profile='published_pants_v1',target_profile='legacy_bodymaps_git')
    assert y.tolist()==[0,6,23,26,22]
    with pytest.raises(ValueError):convert_label_volume(np.array([29]),source_profile='published_pants_v1',target_profile='legacy_bodymaps_git')
    with pytest.raises(ValueError):organ_id('stomach',profile='unspecified')


def test_geometry_missing_forms_and_non_3d_rejected(tmp_path):
    arr=np.zeros((3,4,5),np.uint8); aff=np.eye(4)
    p=tmp_path/'qform_absent.nii.gz'; im=nib.Nifti1Image(arr,aff); im.set_qform(aff,code=0); im.set_sform(aff,code=2); nib.save(im,p)
    info=inspect_nifti(p)
    assert info['qform_code']==0 and info['sform_code']==2
    assert compare_qs(info)['available'] is False
    p2=tmp_path/'two_d.nii.gz'; nib.save(nib.Nifti1Image(np.zeros((3,4),np.uint8),np.eye(4)),p2)
    with pytest.raises(ValueError,match='expected 3D'):
        inspect_nifti(p2)
