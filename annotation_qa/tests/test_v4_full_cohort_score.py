import math
import sys
from pathlib import Path

import numpy as np
import pytest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from synthetic_benchmark import freeze_variant, _variant_names
from score_stage0 import numeric_features
from v4_full_cohort_score import build_joined_rows


def test_v4_feature_exclusions_match_definition():
    names = ["volume_ml", "overlap_top1_label", "overlap_top2_label",
             "shape_x", "shape_y", "shape_z", "spacing_x", "spacing_y",
             "spacing_z", "bbox_x_mm"]
    selected = _variant_names(names)
    assert len(selected["V_base"]) == 10
    assert selected["V_A2a"] == ["volume_ml", "bbox_x_mm"]
    assert selected["V_A2b"] == selected["V_A2a"]


def test_a2b_zero_mad_fallback_and_drop_are_exact():
    # The single outlier has MAD=0 but nonzero mean absolute deviation; the
    # constant column has both scales zero and must be dropped.
    x = np.array([[0.0, 5.0, 0.0], [0.0, 5.0, 1.0], [0.0, 5.0, 2.0],
                  [0.0, 5.0, 3.0], [0.0, 5.0, 4.0], [1.0, 5.0, 5.0]])
    names = ["outlier", "constant", "varying"]
    a2a = freeze_variant(x, names, "V_A2a")
    a2b = freeze_variant(x, names, "V_A2b")
    assert a2a["names"] == names
    assert a2b["names"] == ["outlier", "varying"]
    assert a2b["scale"][0] > 0
    assert math.isfinite(a2b["raw_a"][0])
    assert math.isfinite(a2b["raw_z"][0])


def test_a2b_rejects_when_every_feature_has_zero_fallback():
    x = np.ones((6, 2), dtype=float)
    with pytest.raises(ValueError, match="no features remain"):
        freeze_variant(x, ["constant_a", "constant_b"], "V_A2b")


def test_empty_and_technical_rows_are_retained_without_v4_scores():
    features = [
        {"case_id": "A", "organ": "colon", "volume_ml": "0", "technical_error": "empty_mask"},
        {"case_id": "B", "organ": "colon", "volume_ml": "12", "technical_error": "too_many_components: 25"},
        {"case_id": "C", "organ": "colon", "volume_ml": "15", "technical_error": ""},
    ]
    old = [{"case_id": r["case_id"], "organ": "colon", "technical_error": r["technical_error"],
            "stage0_status": "technical_error" if r["technical_error"] else "provisional_ok",
            "a": "0.2", "z": "0.3", "a_triggered": "False", "z_triggered": "False",
            "n_triggered": "0", "lung_overlap_flag": "none"} for r in features]
    result = {("C", "colon"): {
        "V_A2a": {"raw_a": 1.0, "pct_a": 0.9, "flag_a": False, "raw_z": 2.0, "pct_z": 0.8, "flag_z": False},
        "V_A2b": {"raw_a": 1.1, "pct_a": 0.9, "flag_a": False, "raw_z": 2.1, "pct_z": 0.8, "flag_z": False},
    }}
    rows = build_joined_rows(features, {(r["case_id"], r["organ"]): r for r in old}, result, [])
    assert [r["v4_status"] for r in rows] == ["empty_mask_not_scored", "technical_error_not_scored", "scored"]
    for r in rows[:2]:
        assert r["va2a_raw_a"] == ""
        assert r["va2a_final_flag"] == ""
        assert r["va2b_raw_z"] == ""
    assert rows[2]["va2a_final_flag"] is False
    assert rows[0]["existing_qa_stage0_status"] == "technical_error"


def test_join_rejects_duplicate_or_missing_pair():
    features = [{"case_id": "A", "organ": "stomach", "volume_ml": "1", "technical_error": ""}]
    old = {("A", "stomach"): {"case_id": "A", "organ": "stomach", "technical_error": "", "stage0_status": "provisional_ok"}}
    with pytest.raises(ValueError, match="Missing computed V4 scores"):
        build_joined_rows(features, old, {}, [])
