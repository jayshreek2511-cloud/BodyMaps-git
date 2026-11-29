import csv

import nibabel as nib
import numpy as np

from dart_postprocess import (
    MIN_COMPONENT_VOXELS,
    STRUCTURES,
    clean_components,
    dice_or_not_assessable,
    geometry_equal,
    load_private_mappings,
    read_prediction_manifest,
    run_manifest,
)


def test_empty_mask_is_safe_and_binary_uint8():
    cleaned, stats = clean_components(np.zeros((20, 20, 20), dtype=np.uint8))
    assert cleaned.dtype == np.uint8
    assert not cleaned.any()
    assert stats["n_components_before"] == 0
    assert stats["n_components_retained"] == 0
    assert stats["n_components_removed"] == 0
    assert stats["voxels_removed"] == 0
    assert stats["empty_after_cleanup"] is True


def test_single_component_larger_than_threshold_is_retained():
    mask = np.zeros((20, 20, 20), dtype=np.uint8)
    mask[1:16, 1:16, 1:16] = 1  # 3,375 voxels
    cleaned, stats = clean_components(mask)
    assert cleaned.dtype == np.uint8
    assert int(cleaned.sum()) == 3375
    assert stats["n_components_before"] == 1
    assert stats["n_components_retained"] == 1
    assert stats["n_components_removed"] == 0


def test_component_of_exactly_3000_voxels_is_removed():
    mask = np.zeros((20, 20, 40), dtype=np.uint8)
    mask[1:11, 1:11, 1:31] = 1  # exactly 3,000 voxels
    cleaned, stats = clean_components(mask)
    assert int(mask.sum()) == MIN_COMPONENT_VOXELS
    assert not cleaned.any()
    assert stats["n_components_removed"] == 1
    assert stats["voxels_removed"] == 3000


def test_multiple_components_keep_only_component_larger_than_3000():
    mask = np.zeros((40, 40, 40), dtype=np.uint8)
    mask[1:11, 1:11, 1:31] = 1  # exactly 3,000, removed
    mask[20:35, 20:35, 1:16] = 1  # 3,375, retained
    cleaned, stats = clean_components(mask)
    assert stats["n_components_before"] == 2
    assert stats["n_components_retained"] == 1
    assert stats["n_components_removed"] == 1
    assert stats["voxels_removed"] == 3000
    assert int(cleaned.sum()) == 3375


def test_component_strictly_larger_than_3000_is_retained():
    mask = np.zeros((20, 20, 20), dtype=np.uint8)
    mask[1:16, 1:16, 1:16] = 1
    cleaned, stats = clean_components(mask)
    assert stats["original_voxels"] > MIN_COMPONENT_VOXELS
    assert np.array_equal(cleaned > 0, mask > 0)


def test_empty_reference_is_not_assessable_and_has_no_dice():
    prediction = np.zeros((3, 3, 3), dtype=np.uint8)
    prediction[1, 1, 1] = 1
    reference = np.zeros_like(prediction)
    assert dice_or_not_assessable(prediction, reference) == (None, "not_assessable")


def test_geometry_comparison_allows_small_affine_header_rounding():
    data = np.zeros((3, 3, 3), dtype=np.uint8)
    affine = np.eye(4)
    rounded = affine.copy()
    rounded[0, 3] = 2e-5
    true_mismatch = affine.copy()
    true_mismatch[0, 3] = 2e-4
    reference = nib.Nifti1Image(data, affine)
    assert geometry_equal(reference, nib.Nifti1Image(data, rounded))
    assert not geometry_equal(reference, nib.Nifti1Image(data, true_mismatch))


def test_two_case_manifest_processing_and_empty_reference(tmp_path):
    raw_root = tmp_path / "raw"
    label_root = tmp_path / "labels"
    output_root = tmp_path / "cleaned"
    manifest_path = raw_root / "predictions.csv"
    key_path = tmp_path / "sample_KEY.csv"
    raw_rows = []
    mapping_rows = [("B001", "PanTS_00000001"), ("B002", "PanTS_00000002")]
    affine = np.diag([1.0, 1.0, 1.0, 1.0])
    for blind_id, case_id in mapping_rows:
        for structure in STRUCTURES:
            prediction = np.zeros((20, 20, 20), dtype=np.uint8)
            prediction[1:16, 1:16, 1:16] = 1
            raw_path = raw_root / "preds" / blind_id / f"{structure}.nii.gz"
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            nib.save(nib.Nifti1Image(prediction, affine), str(raw_path))
            reference = prediction.copy()
            if blind_id == "B002" and structure == "lung_left":
                reference[:] = 0
            ref_path = label_root / case_id / "segmentations" / f"{structure}.nii.gz"
            ref_path.parent.mkdir(parents=True, exist_ok=True)
            nib.save(nib.Nifti1Image(reference, affine), str(ref_path))
            raw_rows.append({"blind_id": blind_id, "structure": structure, "status": "ok"})

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["blind_id", "structure", "status"])
        writer.writeheader()
        writer.writerows(raw_rows)
    with key_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["blind_id", "case_id", "group"])
        writer.writerows([(*row, "SECRET") for row in mapping_rows])

    blind_ids = read_prediction_manifest(manifest_path, ("B001", "B002"))
    case_map = load_private_mappings(key_path)
    rows = run_manifest(blind_ids, case_map, raw_root, label_root, output_root, run=True)

    assert len(rows) == 8
    assert len({(r["blind_id"], r["structure"]) for r in rows}) == 8
    empty_row = next(r for r in rows if r["blind_id"] == "B002" and r["structure"] == "lung_left")
    assert empty_row["reference_status"] == "not_assessable"
    assert empty_row["raw_dice"] == ""
    assert empty_row["postprocessed_dice"] == ""
    assert (output_root / "preds" / "B001" / "stomach.nii.gz").is_file()
    assert (output_root / "preds" / "B002" / "lung_left.nii.gz").is_file()
    with (output_root / "dice_comparison.csv").open(newline="", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 8
