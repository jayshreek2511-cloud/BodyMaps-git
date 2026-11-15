import numpy as np
import pandas as pd
import pytest

import synthetic_benchmark as bench


@pytest.fixture
def cube_case():
    shape = (160, 160, 160)
    spacing = (1.0, 1.0, 1.0)
    mask = np.zeros(shape, dtype=bool)
    mask[70:90, 70:90, 70:90] = True
    combined = np.zeros(shape, dtype=np.int16)
    combined[mask] = 6
    combined[5:7, 5:7, 5:7] = 14
    combined[153:155, 153:155, 153:155] = 24
    combined[90:102, 70:90, 70:90] = 14
    return mask, combined, spacing


@pytest.mark.parametrize("corruption", bench.CORRUPTIONS)
def test_each_corruption_changes_synthetic_cube(cube_case, corruption):
    mask, combined, spacing = cube_case
    result = bench.apply_corruption(mask, corruption, spacing, combined, np.random.default_rng(42))
    assert result.shape == mask.shape
    assert result.dtype == bool
    assert not np.array_equal(result, mask)
    if corruption in ("erode_3mm", "delete_top_25pct_z", "delete_chunk_20pct"):
        assert result.sum() < mask.sum()
    if corruption in ("dilate_5mm", "add_2_spheres_r10mm", "leak_neighbor_labels_15mm"):
        assert result.sum() > mask.sum()
    if corruption == "translate_15mm":
        before = np.argwhere(mask).mean(axis=0)
        after = np.argwhere(result).mean(axis=0)
        assert np.linalg.norm((after - before) * np.asarray(spacing)) == pytest.approx(15.0, abs=1.5)
    if corruption == "delete_top_25pct_z":
        assert result.sum() == pytest.approx(mask.sum() * 0.75, rel=0.02)
    if corruption == "delete_chunk_20pct":
        assert (mask.sum() - result.sum()) / mask.sum() == pytest.approx(0.20, abs=0.08)
    if corruption == "leak_neighbor_labels_15mm":
        added = result & ~mask
        assert np.all(np.isin(combined[added], [14, 24, 12, 13, 17]))
        assert int(added.sum()) <= int(np.floor(mask.sum() * 0.20))



def test_midrank_roc_ties_perfect_and_reversed():
    assert bench._roc([1, 2, 3], [1, 2, 3]) == pytest.approx(0.5)
    assert bench._roc([0, 1], [2, 3]) == pytest.approx(1.0)
    assert bench._roc([2, 3], [0, 1]) == pytest.approx(0.0)


def test_consistent_combined_volume_keeps_ratio_near_one(cube_case):
    mask, combined, spacing = cube_case
    for corruption in ("add_2_spheres_r10mm", "delete_chunk_20pct"):
        changed = bench.apply_corruption(mask, corruption, spacing, combined, np.random.default_rng(42))
        pair = bench.consistent_combined_volume(combined, mask, changed, bench.LABEL_IDS["colon"])
        features = bench.extract_features(
            pair, bench.LABEL_IDS["colon"], spacing, pair,
            label_ids=bench.LABEL_IDS, organ_mask=changed)
        assert features["combined_vs_separate_ratio"] == pytest.approx(1.0, abs=0.01)


def test_grid_metadata_is_copied_exactly_from_clean_row():
    clean = {"shape_x": 512, "shape_y": 512, "shape_z": 128,
             "spacing_x": "0.912109375", "spacing_y": "0.912109375", "spacing_z": "2.5"}
    corrupt = {k: 0 for k in clean}
    bench._restore_grid_metadata(corrupt, clean)
    assert corrupt == clean

def test_applied_false_rows_are_excluded_from_detection():
    rows = [
        {"applied": False, "a_flag": True, "z_flag": True},
        {"applied": True, "a_flag": False, "z_flag": False},
    ]
    assert bench._detection_counts(rows) == {"n_applied": 1, "a_n": 0, "z_n": 0, "either_n": 0}


def test_mask_result_is_identical_with_one_or_two_workers():
    mask = np.zeros((24, 24, 24), dtype=bool)
    mask[5:19, 5:19, 5:19] = True
    combined = np.zeros(mask.shape, dtype=np.int16)
    combined[mask] = 6
    tasks = [
        {"case_id": "PanTS_00000001", "mask": mask, "combined": combined,
         "spacing": (1.0, 1.0, 1.0), "corruption": "delete_chunk_20pct", "seed": 42},
        {"case_id": "PanTS_00000002", "mask": mask, "combined": combined,
         "spacing": (1.0, 1.0, 1.0), "corruption": "delete_chunk_20pct", "seed": 142},
    ]
    one = {case: result for case, result in bench._dispatch_tasks(bench._determinism_probe, tasks, 1)}
    two = {case: result for case, result in bench._dispatch_tasks(bench._determinism_probe, tasks, 2)}
    assert one == two


def test_seed_sample_is_prefix_stable():
    rows = []
    for organ in ("colon", "stomach"):
        for i in range(12):
            rows.append({"case_id": f"{organ}_{i:02d}", "organ": organ,
                         "n_components": 2, "lung_overlap_flag": "none",
                         "technical_error": "", "technical_error_score": "", "volume_ml": 3.0})
    frame = pd.DataFrame(rows)
    short = bench._select_prefix(frame, 4, 42)
    long = bench._select_prefix(frame, 9, 42)
    for organ in ("colon", "stomach"):
        a = short[short.organ == organ].case_id.tolist()
        b = long[long.organ == organ].case_id.tolist()
        assert a == b[:4]


def test_overwrite_refusal_without_touching_files(tmp_path):
    existing = tmp_path / "existing-output.csv"
    existing.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        bench.refuse_existing_outputs([existing])
    assert existing.read_text(encoding="utf-8") == "keep"
