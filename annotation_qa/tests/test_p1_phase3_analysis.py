import sys
from pathlib import Path
import nibabel as nib
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from p1_phase3_analysis import grids_match, overlap_records, remaining_manifest_rows


def test_conflict_map_keeps_only_overlapping_non_target_label_ids():
    raw=np.zeros((8,8,8),bool); raw[2:5,2:5,2:5]=True
    combined=np.zeros(raw.shape,np.uint8); combined[2,2,2]=15; combined[3,3,3]=16
    combined[4,4,4]=6; combined[1,1,1]=14
    conflict,rows=overlap_records('case','colon',raw,combined,np.eye(4),0.001)
    assert conflict[2,2,2]==15 and conflict[3,3,3]==16
    assert conflict[4,4,4]==0 and conflict[1,1,1]==0
    assert {r['label_id']:r['overlap_voxels'] for r in rows}=={15:1,16:1}


def test_grid_check_rejects_shifted_affine():
    a=nib.Nifti1Image(np.zeros((3,4,5)),np.eye(4))
    shifted=np.eye(4); shifted[0,3]=0.01
    b=nib.Nifti1Image(np.zeros((3,4,5)),shifted)
    assert grids_match(a,a)
    assert not grids_match(a,b)


def test_remaining_manifest_excludes_pilots_and_completed_pairs_preserving_reasons():
    rows=[
      {'case_id':'PanTS_00005444','organ':'stomach','priority':'P1','priority_reason':'pilot'},
      {'case_id':'PanTS_00000001','organ':'colon','priority':'P1','priority_reason':'keep me'},
      {'case_id':'PanTS_00000001','organ':'stomach','priority':'P1','priority_reason':'other pair'},
      {'case_id':'PanTS_00000002','organ':'colon','priority':'P2','priority_reason':'not P1'},
    ]
    pilot=(('PanTS_00005444','stomach'),)
    remain=remaining_manifest_rows(rows,pilot=pilot)
    assert [(r['case_id'],r['organ']) for r in remain]==[('PanTS_00000001','colon'),('PanTS_00000001','stomach')]
    assert remain[0]['priority_reason']=='keep me'
    assert remain[0]['pair_key']=='PanTS_00000001|colon'
    assert all(r['processing_status']=='pending' for r in remain)
    resumed=remaining_manifest_rows(rows,pilot=pilot,completed={('PanTS_00000001','colon')})
    assert [(r['case_id'],r['organ']) for r in resumed]==[('PanTS_00000001','stomach')]


def test_remaining_manifest_rejects_duplicate_pair():
    rows=[{'case_id':'PanTS_00000001','organ':'colon','priority':'P1'},
          {'case_id':'PanTS_00000001','organ':'colon','priority':'P1'}]
    with pytest.raises(ValueError,match='Duplicate'):
        remaining_manifest_rows(rows)
