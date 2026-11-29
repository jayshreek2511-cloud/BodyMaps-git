import importlib.util
from pathlib import Path
import sys
import nibabel as nib
import numpy as np

SCRIPT=Path(__file__).resolve().parents[1]/"dart_abc_ras_pilot.py"
spec=importlib.util.spec_from_file_location("dart_abc_ras_pilot_testmod",SCRIPT)
mod=importlib.util.module_from_spec(spec); sys.modules[spec.name]=mod; spec.loader.exec_module(mod)


def test_ras_axis_flip_reorients_without_interpolation():
    raw=np.arange(3*4*5,dtype=np.int16).reshape(3,4,5)
    aff=np.eye(4); aff[0,0]=-1; aff[0,3]=2
    flipped=nib.Nifti1Image(raw,aff)
    expected=nib.Nifti1Image(raw[::-1,:,:].copy(),np.eye(4))
    a_img,a,_=mod.canonical_array_and_affine(flipped)
    b_img,b,_=mod.canonical_array_and_affine(expected)
    np.testing.assert_array_equal(a,b)
    assert mod.grids_match(a_img,b_img)


def test_dice_values_and_empty_status():
    a=np.zeros((12,12,12),bool); a[2:6,2:6,2:6]=1
    same,status=mod.dice(a,a); assert same==1 and status=="ok"
    empty=np.zeros_like(a)
    val,status=mod.dice(empty,a); assert val==0 and status=="empty_prediction"
    val,status=mod.dice(empty,empty); assert val==1 and status=="both_empty"


def test_hd95_known_shifted_cubes_and_empty():
    a=np.zeros((32,32,32),bool); b=np.zeros_like(a)
    a[5:12,8:15,8:15]=1; b[8:15,8:15,8:15]=1
    assert np.isclose(mod.hd95_mm(a,b,(1.,1.,2.)),3.0,atol=1e-6)
    assert np.isnan(mod.hd95_mm(np.zeros_like(a),a,(1,1,1)))


def test_exact_cleanup_cutoff_and_emptying():
    x=np.zeros((3,2,3005),np.uint8); x[0,0,:3000]=1; x[2,0,2:3003]=1
    y,n,k,removed=mod.clean_mask(x)
    assert (n,k,removed,int(y.sum()))==(2,1,3000,3001)
    assert y.dtype==np.uint8
    speck=np.zeros((20,20,20),np.uint8); speck[2:12,2:12,2:12]=1
    z,_,_,_=mod.clean_mask(speck)
    assert z.sum()==0


def test_holm_adjustment_and_classification_boundaries():
    adj=mod.holm_adjust([0.01,0.04,0.03,0.002])
    np.testing.assert_allclose(adj,[0.03,0.06,0.06,0.008])
    assert mod.classify_dice_change(0.001)=="improved"
    assert mod.classify_dice_change(0.00099)=="unchanged"
    assert mod.classify_dice_change(-0.001)=="worsened"
    assert mod.classify_hd95_change(-1.0)=="improved"
    assert mod.classify_hd95_change(0.999)=="unchanged"
    assert mod.classify_hd95_change(1.0)=="worsened"


def test_voxel_volume_bins_use_exact_requested_boundaries():
    assert mod.voxel_volume_bin(0.000999999)=="<0.001 mL"
    assert mod.voxel_volume_bin(0.001)=="0.001-0.003 mL"
    assert mod.voxel_volume_bin(0.003)=="0.001-0.003 mL"
    assert mod.voxel_volume_bin(0.003000001)==">0.003 mL"
