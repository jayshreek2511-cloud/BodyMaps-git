import importlib.util
from pathlib import Path
import sys
import numpy as np

SCRIPT=Path(__file__).resolve().parents[1]/"dart_abc_pilot.py"
spec=importlib.util.spec_from_file_location("dart_abc_pilot_testmod",SCRIPT)
mod=importlib.util.module_from_spec(spec); sys.modules[spec.name]=mod; spec.loader.exec_module(mod)


def test_dice_exact_and_empty_status():
    a=np.zeros((8,8,8),bool); a[1:4,1:4,1:4]=1
    score,status=mod.dice_score(a,a)
    assert score==1.0 and status=="ok"
    z=np.zeros_like(a)
    score,status=mod.dice_score(z,a)
    assert score==0 and status=="empty_prediction"
    score,status=mod.dice_score(z,z)
    assert np.isnan(score) and status=="both_empty"


def test_hd95_for_known_shifted_cubes():
    a=np.zeros((32,32,32),bool); b=np.zeros_like(a)
    a[5:12,8:15,8:15]=1
    b[8:15,8:15,8:15]=1
    # Identical cubes shifted exactly 3 voxels along axis 0 (1 mm spacing).
    d=mod.hd95_mm(a,b,(1.0,1.0,2.0))
    assert np.isclose(d,3.0,atol=1e-6), d


def test_official_cleanup_removes_3000_keeps_3001():
    mask=np.zeros((3,2,3005),dtype=np.uint8)
    mask[0,0,0:3000]=1
    mask[2,0,2:3003]=1
    cleaned,n_before,n_kept,removed=mod.clean_mask(mask)
    assert n_before==2
    assert n_kept==1
    assert removed==3000
    assert int(cleaned.sum())==3001
    assert cleaned.dtype==np.uint8
    assert not cleaned[0,0,:].any()
    assert cleaned[2,0,2:3003].all()


def test_cleaning_can_empty_prediction():
    mask=np.zeros((20,20,20),dtype=np.uint8); mask[2:12,2:12,2:12]=1
    cleaned,_,_,removed=mod.clean_mask(mask)
    assert int(mask.sum())==1000 and removed==1000
    assert int(cleaned.sum())==0
