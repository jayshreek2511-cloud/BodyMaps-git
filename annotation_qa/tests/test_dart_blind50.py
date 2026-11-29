import csv
from pathlib import Path

import numpy as np
import pytest

from dart_blind50 import (
    ManifestRow, _metric, _read_csv_dicts, dice_or_status, expected_output_counts, metric_failure_row,
    read_private_manifest, select_manifest, validate_expected_counts,
)


def test_manifest_reads_mapping_without_group(tmp_path):
    path = tmp_path / "key.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["blind_id", "case_id", "group"])
        for i in range(1, 51):
            w.writerow([f"B{i:03d}", f"PanTS_{i:08d}", "SECRET_GROUP"])
    manifest = read_private_manifest(path)
    assert len(manifest) == 50
    assert not hasattr(manifest[0], "group")
    assert expected_output_counts(manifest) == (50, 200, 100)


def test_manifest_rejects_duplicate_or_incomplete_mapping(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("blind_id,case_id\nB001,PanTS_00000001\n", encoding="utf-8")
    with pytest.raises(ValueError, match="exactly 50 unique"):
        read_private_manifest(path)


@pytest.mark.parametrize(
    "payload",
    [
        "blind_id,notes\nB001,reviewer’s note\n".encode("utf-8"),
        b"\xef\xbb\xbf" + "blind_id,notes\nB001,reviewer’s note\n".encode("utf-8"),
        "blind_id,notes\nB001,reviewer’s note\n".encode("cp1252"),
    ],
    ids=["utf8", "utf8-bom", "windows-1252"],
)
def test_review_csv_reader_supports_utf8_bom_and_windows_1252(tmp_path, payload):
    path = tmp_path / "review.csv"
    path.write_bytes(payload)
    assert _read_csv_dicts(path) == [{"blind_id": "B001", "notes": "reviewer’s note"}]


def test_manifest_limit_selects_prefix_and_default_keeps_all():
    manifest = [ManifestRow(f"B{i:03d}", f"PanTS_{i:08d}") for i in range(1, 51)]
    assert select_manifest(manifest, 1) == manifest[:1]
    assert len(select_manifest(manifest, 1)) == 1
    assert select_manifest(manifest) == manifest
    assert len(select_manifest(manifest)) == 50


@pytest.mark.parametrize("limit", [0, -1, 51])
def test_manifest_limit_rejects_invalid_values(limit):
    manifest = [ManifestRow(f"B{i:03d}", f"PanTS_{i:08d}") for i in range(1, 51)]
    with pytest.raises(ValueError, match="--limit"):
        select_manifest(manifest, limit)


def test_empty_reference_is_not_assessable_not_dice_one():
    empty = np.zeros((4, 4, 4), dtype=bool)
    assert dice_or_status(empty, empty) == (None, "not_assessable")
    pred = empty.copy()
    pred[1, 1, 1] = True
    assert dice_or_status(pred, empty) == (None, "not_assessable")


@pytest.mark.parametrize(
    "key_field,key_value",
    [("organ", "stomach"), ("organ", "colon"), ("lung_side", "left"), ("lung_side", "right")],
)
@pytest.mark.parametrize("failure_status", ["inference_failed", "failed"])
def test_empty_reference_failure_status_always_wins(key_field, key_value, failure_status):
    # Covers inference failure and prediction-save/metric failure paths for all organs.
    row = metric_failure_row("B015", key_field, key_value, True, failure_status, 1.25)
    assert row["metric_status"] == "not_assessable"
    assert row["dice"] == ""
    assert row["reference_voxels"] == 0


@pytest.mark.parametrize("failure_status", ["inference_failed", "failed"])
def test_nonempty_reference_keeps_failure_status(failure_status):
    row = metric_failure_row("B001", "organ", "colon", False, failure_status, 0.5)
    assert row["metric_status"] == failure_status
    assert row["dice"] == ""


def test_expected_counts_and_unique_keys():
    manifest = [ManifestRow(f"B{i:03d}", f"PanTS_{i:08d}") for i in range(1, 51)]
    structures = ("stomach", "colon", "lung_left", "lung_right")
    preds = [{"blind_id": r.blind_id, "structure": s} for r in manifest for s in structures]
    main = [{"blind_id": r.blind_id, "organ": o} for r in manifest for o in ("stomach", "colon")]
    lungs = [{"blind_id": r.blind_id, "lung_side": s} for r in manifest for s in ("left", "right")]
    validate_expected_counts(manifest, preds, main, lungs)
    one = manifest[:1]
    validate_expected_counts(one, preds[:4], main[:2], lungs[:2])
    with pytest.raises(ValueError, match="Expected "):
        validate_expected_counts(manifest, preds[:-1], main, lungs)


def test_successful_and_failed_lung_rows_share_lung_side_schema():
    manifest = [ManifestRow("B001", "PanTS_00000001")]
    predictions = [
        {"blind_id": "B001", "structure": name}
        for name in ("stomach", "colon", "lung_left", "lung_right")
    ]
    main = [
        {"blind_id": "B001", "organ": name}
        for name in ("stomach", "colon")
    ]
    mask = np.ones((2, 2, 2), dtype=bool)
    successful = _metric(
        "B001", "left", mask, None, mask, 0.1, False, key_field="lung_side"
    )
    failed = metric_failure_row(
        "B001", "lung_side", "right", False, "failed", 0.1
    )
    assert successful["lung_side"] == "left"
    assert "organ" not in successful
    assert failed["lung_side"] == "right"
    assert "organ" not in failed
    validate_expected_counts(manifest, predictions, main, [successful, failed])

