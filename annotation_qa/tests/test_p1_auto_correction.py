import sys
import csv
from pathlib import Path

import nibabel as nib
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import p1_auto_correction as p1


def test_published_organ_ids_are_the_verified_ids():
    assert p1.PUBLISHED_IDS == {"colon": 6, "stomach": 25}


def test_cleanup_keeps_strictly_more_than_3000_voxels():
    mask = np.zeros((40, 40, 40), dtype=np.uint8)
    mask.flat[:3000] = 1
    mask.flat[5000:8001] = 1
    clean, n_components, n_kept, removed = p1.component_cleanup(mask)
    assert n_components == 2
    assert n_kept == 1
    assert int(clean.sum()) == 3001
    assert removed == 3000


def test_dice_iou_are_unavailable_for_empty_masks():
    empty = np.zeros((3, 4, 5), dtype=bool)
    assert p1.dice_iou(empty, empty) == (None, None)
    assert p1.dice_iou(empty, np.ones_like(empty)) == (None, None)


def test_neighbor_labels_are_preserved_when_merging_candidate():
    combined = np.zeros((4, 4, 4), dtype=np.uint8)
    combined[1, 1, 1] = 14
    combined[2, 2, 2] = 25
    original = combined.copy()
    candidate = np.zeros_like(combined, dtype=bool)
    candidate[1, 1, 1] = True
    candidate[2, 2, 2] = True
    candidate[3, 3, 3] = True
    merged, blocked, changed_other = p1.merge_preserving_neighbors(combined, candidate, 25)
    assert merged[1, 1, 1] == 14
    assert merged[2, 2, 2] == 25
    assert merged[3, 3, 3] == 25
    assert blocked == 1
    assert changed_other == 0
    assert np.array_equal(combined, original)


def test_merge_rejects_shape_mismatch():
    with pytest.raises(ValueError, match="share one 3D grid"):
        p1.merge_preserving_neighbors(np.zeros((2, 2, 2)), np.zeros((3, 2, 2)), 6)


def test_grid_validation_uses_shape_and_affine():
    a = nib.Nifti1Image(np.zeros((3, 4, 5), dtype=np.uint8), np.eye(4))
    b = nib.Nifti1Image(np.zeros((3, 4, 5), dtype=np.uint8), np.eye(4))
    c = nib.Nifti1Image(np.zeros((3, 4, 5), dtype=np.uint8), np.diag([1, 1, 1, 1]) + np.array([[0,0,0,1],[0,0,0,0],[0,0,0,0],[0,0,0,0]]))
    assert p1.grids_match(a, b)
    assert not p1.grids_match(a, c)


def test_exclusive_save_refuses_overwrite(tmp_path):
    image = nib.Nifti1Image(np.zeros((2, 2, 2), dtype=np.uint8), np.eye(4))
    out = tmp_path / "mask.nii.gz"
    p1._exclusive_save(image, out)
    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        p1._exclusive_save(image, out)


def test_mask_stats_include_empty_slices_and_physical_bbox():
    mask = np.zeros((5, 6, 7), dtype=bool)
    mask[1:4, 2:5, 2:6] = True
    stats = p1.mask_stats(mask, (0.5, 1.0, 2.0))
    assert stats["voxels"] == 36
    assert stats["bbox_mm"] == [1.5, 3.0, 8.0]
    assert stats["empty_slices_z"] == 3
    assert stats["n_components"] == 1
    assert p1.mask_stats(mask, (0.5, 1.0, 2.0)) == stats


def test_canonical_image_reorients_axis_without_resampling(tmp_path):
    data = np.zeros((3, 4, 5), dtype=np.uint8)
    data[0, 1, 2] = 1
    affine = np.diag([-2.0, 3.0, 4.0, 1.0])
    path = tmp_path / "flipped.nii.gz"
    nib.save(nib.Nifti1Image(data, affine), str(path))
    image, ras = p1.canonical_image(path)
    assert nib.aff2axcodes(image.affine) == ("R", "A", "S")
    assert image.shape == data.shape
    assert np.count_nonzero(ras) == 1
    assert ras[-1, 1, 2] == 1


class FakeInteractionClient:
    def __init__(self):
        self.calls = []

    def add_initial_seg_interaction(self, mask, run_prediction):
        self.calls.append(("baseline", mask.copy(), run_prediction))

    def add_point_interaction(self, point, include_interaction, run_prediction):
        self.calls.append(("point", tuple(point), include_interaction, run_prediction))


def test_nninteractive_baseline_on_off_share_polarity_and_prompt_order():
    target = np.zeros((8, 8, 8), dtype=np.uint8)
    baseline = np.zeros_like(target)
    baseline[2:5, 2:5, 2:5] = 1
    positive, negative = (3, 3, 3), (6, 6, 6)
    on = FakeInteractionClient()
    result = p1.apply_nninteractive_prompts(on, target, baseline, positive, negative, True)
    assert int(result.sum()) == 0
    assert [call[0] for call in on.calls] == ["baseline", "point", "point"]
    assert on.calls[1] == ("point", positive, True, True)
    assert on.calls[2] == ("point", negative, False, True)

    off = FakeInteractionClient()
    p1.apply_nninteractive_prompts(off, target, baseline, positive, negative, False)
    assert [call[0] for call in off.calls] == ["point", "point"]
    assert off.calls == on.calls[1:]


def test_automatic_prompts_are_inside_and_outside_candidate_in_voxel_coordinates():
    mask = np.zeros((32, 32, 32), dtype=bool)
    mask[10:20, 10:20, 10:20] = True
    positive, negative = p1.automatic_prompt_points(mask, (0.7, 0.7, 1.5))
    assert p1.automatic_prompt_points(mask, (0.7, 0.7, 1.5)) == (positive, negative)
    assert mask[positive]
    assert not mask[negative]
    assert all(3 <= negative[i] < mask.shape[i] - 3 for i in range(3))
    assert 5.0 <= ndimage_distance(mask, negative, (0.7, 0.7, 1.5)) <= 10.0


def ndimage_distance(mask, point, spacing):
    from scipy import ndimage
    distance = ndimage.distance_transform_edt(~mask, sampling=spacing)
    return float(distance[point])


def test_all_p1_selector_filters_and_orders_case_organ_pairs(tmp_path):
    path = tmp_path / "priority.csv"
    rows = [
        {"case_id": "PanTS_00000020", "organ": "colon", "priority": "P1"},
        {"case_id": "PanTS_00000003", "organ": "stomach", "priority": "P2"},
        {"case_id": "PanTS_00000002", "organ": "stomach", "priority": "P1"},
        {"case_id": "PanTS_00000002", "organ": "colon", "priority": "P1"},
    ]
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["case_id", "organ", "priority"])
        writer.writeheader(); writer.writerows(rows)
    assert p1.load_all_p1_pairs(path) == (
        ("PanTS_00000002", "colon"), ("PanTS_00000002", "stomach"),
        ("PanTS_00000020", "colon"),
    )

