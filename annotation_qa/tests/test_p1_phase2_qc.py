import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p1_colon_qc import evaluate_colon
from p1_phase2_qc import _digest_overlap, _stage0_check, classify_candidate
from p1_stomach_qc import evaluate_stomach


def test_stomach_qc_reports_position_and_neighbor_overlap():
    affine=np.diag([2.0,2.0,3.0,1.0])
    combined=np.zeros((12,12,12),dtype=np.uint8)
    combined[1:3,1:3,1:3]=14
    mask=np.zeros_like(combined,dtype=bool)
    mask[6:9,6:9,6:9]=True
    combined[7,7,7]=14
    qc=evaluate_stomach(mask,(2.0,2.0,3.0),affine,combined)
    assert qc["volume_ml"]==pytest.approx(0.324)
    assert qc["n_components_26"]==1
    assert qc["neighbor_overlap_by_label"][14]["voxels"]==1
    assert len(qc["centroid_offset_from_body_center_mm"])==3
    assert "no rigid" in qc["interpretation"]


def test_colon_qc_preserves_component_and_slice_descriptions():
    combined=np.zeros((12,12,12),dtype=np.uint8)
    mask=np.zeros_like(combined,dtype=bool)
    mask[1:4,1:4,1:4]=True
    mask[7:9,7:9,8:10]=True
    combined[7,7,8]=15
    qc=evaluate_colon(mask,(1,1,1),np.eye(4),combined)
    assert qc["n_components_26"]==2
    assert qc["component_sizes_vox"]==[27,8]
    assert qc["occupied_axial_slices"]==5
    assert qc["neighbor_overlap_by_label"][15]["voxels"]==1
    assert len(qc["component_descriptors"])==2


def test_stage0_rule_reuses_existing_config_without_relabeling_neighbor_data():
    mask=np.zeros((30,30,30),dtype=bool)
    mask[5:25,5:25,5:25]=True
    combined=np.zeros(mask.shape,dtype=np.uint8)
    features,error=_stage0_check(mask,"colon",combined,(1.0,1.0,1.0))
    assert features["volume_ml"]==pytest.approx(8.0)
    assert error==""


def test_spatial_overlap_report_contains_voxel_and_physical_location():
    combined=np.zeros((8,8,8),dtype=np.uint8)
    candidate=np.zeros_like(combined,dtype=bool)
    candidate[2:5,2:5,2:5]=True
    combined[3,3,3]=15
    rows=_digest_overlap("case","colon","dart_clean",candidate,combined,6,np.diag([2.,2.,3.,1.]),0.012)
    assert len(rows)==1
    assert rows[0]["label_id"]==15
    assert rows[0]["overlap_voxels"]==1
    assert rows[0]["overlap_volume_ml"]==pytest.approx(0.012)
    assert rows[0]["bbox_min_ijk"]=="[3, 3, 3]"
    assert rows[0]["overlap_centroid_ras_mm"]=="[6.0, 6.0, 9.0]"


@pytest.mark.parametrize(
    "geometry,binary,nonempty,technical_error,expected",
    [(True,True,True,"","REVIEW"),(False,True,True,"","FAIL"),
     (True,False,True,"","FAIL"),(True,True,False,"","FAIL"),
     (True,True,True,"volume_below_5ml","FAIL")],
)
def test_valid_candidates_are_never_auto_approved(geometry,binary,nonempty,technical_error,expected):
    assert classify_candidate(geometry,binary,nonempty,technical_error) == expected
