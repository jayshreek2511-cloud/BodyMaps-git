import importlib.util
from pathlib import Path
import sys
import nibabel as nib
import numpy as np

SCRIPT=Path(__file__).resolve().parents[1]/"dart_abc_grid_audit.py"
spec=importlib.util.spec_from_file_location("dart_abc_grid_audit_testmod",SCRIPT)
mod=importlib.util.module_from_spec(spec); sys.modules[spec.name]=mod; spec.loader.exec_module(mod)


def test_orientation_only_mismatch_has_common_canonical_grid():
    shape=(5,6,7); ras=np.diag([1.,1.,1.,1.]); ras[:3,3]=[0,0,0]
    flip=np.diag([-1.,1.,1.,1.]); flip[0,3]=4
    assert not mod.same_grid(shape,ras,shape,flip)
    # The audit classification records an orientation-only reason when canonical grids agree.
    reason=mod.classify_geometry(False,True,True,('R','A','S'),('L','A','S'),[1,1,1],[1,1,1],False,True)
    assert reason=="stored_orientation_axis_order_only"


def test_origin_difference_is_not_called_orientation_only():
    reason=mod.classify_geometry(False,False,False,('R','A','S'),('R','A','S'),[1,1,1],[1,1,1],False,False)
    assert reason=="unresolved_origin_and_physical_fov"


def test_physical_bbox_for_identity_grid():
    lo,hi=mod.corners_world((10,20,30),np.eye(4))
    np.testing.assert_allclose(lo,[-0.5,-0.5,-0.5])
    np.testing.assert_allclose(hi,[9.5,19.5,29.5])


def test_common_grid_requires_shape_and_affine_match():
    affine=np.eye(4)
    assert mod.same_grid((4,5,6),affine,(4,5,6),affine)
    assert not mod.same_grid((4,5,6),affine,(4,5,7),affine)
    shifted=affine.copy(); shifted[0,3]=0.01
    assert not mod.same_grid((4,5,6),affine,(4,5,6),shifted)
