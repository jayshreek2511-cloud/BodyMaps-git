from api.utils import (
    _local_pants_case_catalog,
    get_case_nifti_paths,
    local_pants_case_ids,
    resolve_pants_ct_path,
    resolve_pants_label_path,
)
from constants import Constants


def _touch_case(ct_root, label_root, case_id):
    ct_dir = ct_root / case_id
    label_dir = label_root / case_id
    ct_dir.mkdir(parents=True, exist_ok=True)
    (label_dir / "segmentations").mkdir(parents=True, exist_ok=True)
    (ct_dir / "ct.nii.gz").write_bytes(b"ct")
    (label_dir / "combined_labels.nii.gz").write_bytes(b"labels")
    (label_dir / "segmentations" / "colon.nii.gz").write_bytes(b"organ")


def test_local_catalog_discovers_complete_pairs_across_configured_roots(tmp_path, monkeypatch):
    ct_root = tmp_path / "archive_ct"
    test_ct_root = tmp_path / "test_image_only"
    label_root = tmp_path / "labels"
    _touch_case(ct_root, label_root, "PanTS_00000040")
    _touch_case(test_ct_root, label_root, "PanTS_00000001")
    (ct_root / "PanTS_00000002").mkdir(parents=True)
    (ct_root / "PanTS_00000003").mkdir(parents=True)
    (label_root / "PanTS_00000003").mkdir(parents=True)
    monkeypatch.setattr(Constants, "PANTS_PATH", str(tmp_path / "standard"))
    monkeypatch.setattr(Constants, "PANTS_CT_ROOTS", (str(ct_root), str(test_ct_root)))
    monkeypatch.setattr(Constants, "PANTS_LABEL_ROOT", str(label_root))
    monkeypatch.setattr(Constants, "PANTS_CT_MANIFEST", "")

    expected = ["PanTS_00000001", "PanTS_00000040"]
    assert local_pants_case_ids() == expected
    assert _local_pants_case_catalog(None)["case_id"].tolist() == expected
    assert resolve_pants_ct_path("40") == str(ct_root / "PanTS_00000040" / "ct.nii.gz")
    assert resolve_pants_label_path("PanTS_00000040") == str(label_root / "PanTS_00000040" / "combined_labels.nii.gz")
    assert get_case_nifti_paths("40")["image"] == str(ct_root / "PanTS_00000040" / "ct.nii.gz")


def test_local_catalog_maps_blind_ct_paths_without_using_other_columns(tmp_path, monkeypatch):
    import csv

    ct_root = tmp_path / "labels"
    ct_root.mkdir()
    ct_dir = tmp_path / "ct"
    ct_dir.mkdir()
    blind_ct = ct_dir / "B001.nii.gz"
    blind_ct.write_bytes(b"ct")
    case_dir = ct_root / "PanTS_00001234"
    case_dir.mkdir()
    (case_dir / "combined_labels.nii.gz").write_bytes(b"labels")
    manifest = tmp_path / "sample_KEY.csv"
    with manifest.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["blind_id", "case_id", "group"])
        writer.writeheader()
        writer.writerow({"blind_id": "B001", "case_id": "PanTS_00001234", "group": "PRIVATE"})
    monkeypatch.setattr(Constants, "PANTS_PATH", str(tmp_path / "standard"))
    monkeypatch.setattr(Constants, "PANTS_CT_ROOTS", ())
    monkeypatch.setattr(Constants, "PANTS_LABEL_ROOT", str(ct_root))
    monkeypatch.setattr(Constants, "PANTS_CT_MANIFEST", str(manifest))

    assert local_pants_case_ids() == ["PanTS_00001234"]
    assert resolve_pants_ct_path("1234") == str(blind_ct)
    assert get_case_nifti_paths("1234")["mask"] == str(case_dir / "combined_labels.nii.gz")
