import importlib.util
from pathlib import Path
import sys

import pandas as pd

SCRIPT = Path(__file__).resolve().parents[1] / "task1_flags.py"
spec = importlib.util.spec_from_file_location("task1_flags_under_test", SCRIPT)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)


def row(**updates):
    base = {
        "case_id": "PanTS_00000001", "organ": "colon", "status_v2": "provisional_ok",
        "empty_mask": False, "volume_ml": 20.0, "spacing_z": 1.0,
        "va2a_final_flag": False, "a_triggered": False, "z_triggered": False,
        "lung_overlap_flag": "none", "technical_error": "",
        "touches_scan_edge_z_min": False, "touches_scan_edge_z_max": False,
        "lung_left_z_min_mm": 100.0, "lung_right_z_min_mm": 110.0,
        "kidney_left_z_min_mm": 0.0, "kidney_right_z_min_mm": 5.0,
        "kidney_left_z_max_mm": 70.0, "kidney_right_z_max_mm": 50.0,
        "lung_left_centroid_below_liver": False, "lung_right_centroid_below_liver": False,
    }
    base.update(updates)
    return base


def test_row_count_and_unique_keys():
    rows = [row(case_id=f"PanTS_{i:08d}") for i in range(1, 19803)]
    result = mod.build_flags(pd.DataFrame(rows))
    assert len(result) == 19802
    assert not result.duplicated(["case_id", "organ"]).any()


def test_empty_masks_have_no_flags():
    result = mod.build_flags(pd.DataFrame([row(status_v2="not_assessable", empty_mask=True, volume_ml=0,
                                                   va2a_final_flag=True, a_triggered=True, z_triggered=True,
                                                   lung_overlap_flag="high", lung_left_centroid_below_liver=True,
                                                   technical_error="volume_below_5ml")]))
    assert not result.loc[0, mod.FAMILIES].any()
    assert not result.loc[0, mod.LUNG_FLAGS].any()
    assert result.loc[0, "n_families"] == 0


def test_families_reproduce_source_definitions():
    result = mod.build_flags(pd.DataFrame([row(
        va2a_final_flag=True, a_triggered=True, lung_overlap_flag="high",
        lung_left_z_min_mm=15.0, lung_right_z_min_mm=20.0,
        lung_left_centroid_below_liver=True, status_v2="range_warning",
        technical_error="volume_above_max")]))
    r = result.iloc[0]
    assert bool(r.F_geometry)
    assert bool(r.F_existing)
    assert bool(r.F_lung_overlap_high)
    assert bool(r.F_lung_kidney_near)
    assert bool(r.F_lung_centroid_below_liver)
    assert bool(r.F_lung)
    assert bool(r.F_range)
    assert r.technical_error == "volume_above_max"


def test_small_rule_and_edge_exclusion():
    result = mod.build_flags(pd.DataFrame([
        row(volume_ml=4.0),
        row(case_id="PanTS_00000002", volume_ml=4.0, touches_scan_edge_z_max=True),
    ]))
    assert result.F_small.tolist() == [True, False]
