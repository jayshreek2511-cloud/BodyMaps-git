"""Tests for ct_stream_view helpers.

Covers:
  * stream_archive: tiny synthetic tar.gz — only ct.nii.gz extracted, existing
    files skipped (not overwritten), no .part files left, free-space guard halts
    before writing, dry_run_bytes stops early.
  * make_mask_links / make_ct_all_links: hard-link creation, skip non-matching dirs.
  * write_inventory / write_header_check: CSV structure and counts.
  * env_is_ignored / set_env_pants_path / print_env_var_names.
  * member_case_id (imported from ct_stream_all) is tested incidentally.

The archive streaming tests use a *real* in-memory tar.gz so they exercise the
full code path without any network call.
"""
from __future__ import annotations

import csv
import io
import os
import tarfile
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import nibabel as nib
import numpy as np
import pytest

# Module under test
import ct_stream_view as csv_mod
# Helpers shared with ct_stream_all
from ct_stream_all import SHARDS


# ---------------------------------------------------------------------------
# NIfTI fixture helpers
# ---------------------------------------------------------------------------
def _make_nifti_gz(shape=(8, 8, 8), affine=None):
    """Return gzip-compressed NIfTI bytes by saving to a temp file, then reading."""
    import tempfile
    if affine is None:
        affine = np.diag([1.5, 1.5, 3.0, 1.0])
    img = nib.Nifti1Image(np.zeros(shape, dtype=np.int16), affine)
    with tempfile.NamedTemporaryFile(suffix=".nii.gz", delete=False) as tf:
        tmp = Path(tf.name)
    try:
        nib.save(img, str(tmp))
        return tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)


def _write_nifti_gz(path: Path, shape=(8, 8, 8), affine=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_make_nifti_gz(shape, affine))


# ---------------------------------------------------------------------------
# Synthetic tar.gz factory
# ---------------------------------------------------------------------------
def _make_tar_gz(members: list[tuple[str, bytes]]) -> bytes:
    """Return a gzip-compressed tar archive with the given (name, data) members."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. stream_archive: basic extraction
# ---------------------------------------------------------------------------
class TestStreamArchiveExtraction:
    _SHARD = SHARDS[0].name  # PanTSMini_ImageTr_00000001_00001000.tar.gz

    def _ct_gz(self):
        return _make_nifti_gz()

    def _archive_bytes(self, cases):
        members = [(f"{c}/ct.nii.gz", self._ct_gz()) for c in cases]
        return _make_tar_gz(members)

    def _patch_stream(self, monkeypatch, archive_bytes):
        def fake_open(shard_name, timeout):
            return io.BytesIO(archive_bytes)
        monkeypatch.setattr(csv_mod, "_open_stream", fake_open)

    def test_ct_extracted_to_correct_path(self, tmp_path, monkeypatch):
        case = "PanTS_00000001"
        data = self._archive_bytes([case])
        self._patch_stream(monkeypatch, data)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)
        r = csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        out = tmp_path / "image_only" / case / "ct.nii.gz"
        assert out.is_file(), "ct.nii.gz was not written"
        assert r["extracted"] == 1
        assert r["failed"] == []

    def test_only_ct_nii_gz_extracted(self, tmp_path, monkeypatch):
        """Extra tar members (label files, README) must not be extracted."""
        ct_bytes = self._ct_gz()
        archive = _make_tar_gz([
            ("PanTS_00000001/ct.nii.gz", ct_bytes),
            ("PanTS_00000001/combined_labels.nii.gz", ct_bytes),
            ("README.txt", b"irrelevant"),
        ])
        self._patch_stream(monkeypatch, archive)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)
        r = csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        image_root = tmp_path / "image_only" / "PanTS_00000001"
        assert (image_root / "ct.nii.gz").is_file()
        assert not (image_root / "combined_labels.nii.gz").exists()
        assert r["extracted"] == 1

    def test_existing_complete_file_skipped_not_overwritten(self, tmp_path, monkeypatch):
        """A file with the right size is skipped; its mtime must not change."""
        case = "PanTS_00000001"
        ct_bytes = self._ct_gz()
        archive = _make_tar_gz([(f"{case}/ct.nii.gz", ct_bytes)])
        self._patch_stream(monkeypatch, archive)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)

        # Pre-write a file with the same content (same size) to simulate resume
        out = tmp_path / "image_only" / case / "ct.nii.gz"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(ct_bytes)
        original_mtime = out.stat().st_mtime

        r = csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        assert r["skipped"] == 1
        assert r["extracted"] == 0
        assert out.stat().st_mtime == original_mtime, "skipped file must not be touched"

    def test_no_part_files_left_on_success(self, tmp_path, monkeypatch):
        """No .part files remain after a clean extraction."""
        cases = ["PanTS_00000001", "PanTS_00000002"]
        data = self._archive_bytes(cases)
        self._patch_stream(monkeypatch, data)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)
        csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        part_files = list((tmp_path / "image_only").rglob("*.part*"))
        assert part_files == [], f"leftover .part files: {part_files}"

    def test_no_part_files_left_on_error(self, tmp_path, monkeypatch):
        """No .part files remain even when streaming raises partway through."""
        def fake_open(shard_name, timeout):
            raise OSError("simulated connection reset")
        monkeypatch.setattr(csv_mod, "_open_stream", fake_open)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)
        r = csv_mod.stream_archive(self._SHARD, dest_root=tmp_path, retries=1)
        part_files = list(tmp_path.rglob("*.part*"))
        assert part_files == [], f"leftover .part files: {part_files}"
        assert r["stopped"] == "stream_failed"

    def test_free_space_guard_halts_before_writing(self, tmp_path, monkeypatch):
        """When free space is below MIN_FREE_GB, no CT is written."""
        case = "PanTS_00000001"
        data = self._archive_bytes([case])
        self._patch_stream(monkeypatch, data)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 10.0)  # below 450 GB
        r = csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        out = tmp_path / "image_only" / case / "ct.nii.gz"
        assert not out.exists(), "file should not be written when disk is too full"
        assert r["stopped"] == "low_disk_space"

    def test_dry_run_reads_but_extracts_nothing(self, tmp_path, monkeypatch):
        """dry_run_bytes: bytes are read from stream but nothing is written."""
        cases = ["PanTS_00000001", "PanTS_00000002"]
        data = self._archive_bytes(cases)
        self._patch_stream(monkeypatch, data)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)
        r = csv_mod.stream_archive(
            self._SHARD, dest_root=tmp_path,
            dry_run_bytes=len(data) + 1,  # limit larger than archive: reads all
        )
        assert r["stopped"] == "dry_run_limit"
        assert not (tmp_path / "image_only").exists() or not any(
            (tmp_path / "image_only").rglob("ct.nii.gz")
        ), "dry run must not extract any files"
        assert r["bytes_read"] > 0

    def test_case_outside_shard_range_ignored(self, tmp_path, monkeypatch):
        """Member case IDs outside the shard's range are silently ignored."""
        cases = ["PanTS_00000001", "PanTS_00005000"]  # 5000 not in shard 1-1000
        data = self._archive_bytes(cases)
        self._patch_stream(monkeypatch, data)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)
        r = csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        assert r["extracted"] == 1
        assert (tmp_path / "image_only" / "PanTS_00000001" / "ct.nii.gz").is_file()
        assert not (tmp_path / "image_only" / "PanTS_00005000" / "ct.nii.gz").exists()

    def test_seed_reproducible_across_runs(self, tmp_path, monkeypatch):
        """Two calls with the same synthetic archive produce identical files."""
        case = "PanTS_00000001"
        ct_bytes = self._ct_gz()
        archive = _make_tar_gz([(f"{case}/ct.nii.gz", ct_bytes)])
        self._patch_stream(monkeypatch, archive)
        monkeypatch.setattr(csv_mod, "free_gb", lambda p: 2000.0)
        # first run
        csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        out = tmp_path / "image_only" / case / "ct.nii.gz"
        content1 = out.read_bytes()
        # second run: should detect skip (same size) and not overwrite
        self._patch_stream(monkeypatch, archive)
        csv_mod.stream_archive(self._SHARD, dest_root=tmp_path)
        content2 = out.read_bytes()
        assert content1 == content2


# ---------------------------------------------------------------------------
# 2. make_mask_links
# ---------------------------------------------------------------------------
class TestMakeMaskLinks:
    def test_combined_labels_linked(self, tmp_path):
        labels = tmp_path / "labels"
        case = labels / "PanTS_00000001"
        (case).mkdir(parents=True)
        lab = case / "combined_labels.nii.gz"
        _write_nifti_gz(lab)
        dest = tmp_path / "view"
        r = csv_mod.make_mask_links(dest_root=dest, labels_root=labels)
        dst = dest / "mask_only" / "PanTS_00000001" / "combined_labels.nii.gz"
        assert dst.is_file()
        assert r["linked_cases"] == 1

    def test_per_organ_files_linked(self, tmp_path):
        labels = tmp_path / "labels"
        case = labels / "PanTS_00000001"
        (case / "segmentations").mkdir(parents=True)
        _write_nifti_gz(case / "combined_labels.nii.gz")
        for organ in ("colon", "stomach"):
            _write_nifti_gz(case / "segmentations" / f"{organ}.nii.gz")
        dest = tmp_path / "view"
        csv_mod.make_mask_links(dest_root=dest, labels_root=labels)
        for organ in ("colon", "stomach"):
            assert (dest / "mask_only" / "PanTS_00000001" / "segmentations"
                    / f"{organ}.nii.gz").is_file()

    def test_non_case_dirs_ignored(self, tmp_path):
        labels = tmp_path / "labels"
        (labels / "PanTS_00000001").mkdir(parents=True)
        _write_nifti_gz(labels / "PanTS_00000001" / "combined_labels.nii.gz")
        (labels / "some_other_dir").mkdir()
        dest = tmp_path / "view"
        r = csv_mod.make_mask_links(dest_root=dest, labels_root=labels)
        assert r["linked_cases"] == 1
        assert not (dest / "mask_only" / "some_other_dir").exists()

    def test_case_without_combined_labels_skipped(self, tmp_path):
        labels = tmp_path / "labels"
        (labels / "PanTS_00000001").mkdir(parents=True)
        # no combined_labels.nii.gz
        dest = tmp_path / "view"
        r = csv_mod.make_mask_links(dest_root=dest, labels_root=labels)
        assert r["linked_cases"] == 0
        assert r["skipped"] == 1

    def test_labels_root_never_modified(self, tmp_path):
        """make_mask_links must not write inside labels_root."""
        labels = tmp_path / "labels"
        case = labels / "PanTS_00000001"
        case.mkdir(parents=True)
        lab = case / "combined_labels.nii.gz"
        _write_nifti_gz(lab)
        before = set(labels.rglob("*"))
        dest = tmp_path / "view"
        csv_mod.make_mask_links(dest_root=dest, labels_root=labels)
        after = set(labels.rglob("*"))
        assert before == after, "labels_root must not be modified"


# ---------------------------------------------------------------------------
# 3. make_ct_all_links
# ---------------------------------------------------------------------------
class TestMakeCTAllLinks:
    def test_hardlink_created_from_image_only(self, tmp_path):
        view = tmp_path / "view"
        image_root = view / "image_only" / "PanTS_00000001"
        image_root.mkdir(parents=True)
        _write_nifti_gz(image_root / "ct.nii.gz")
        ct_all = tmp_path / "ct_all"
        r = csv_mod.make_ct_all_links(dest_root=view, ct_all=ct_all)
        dst = ct_all / "PanTS_00000001" / "ct.nii.gz"
        assert dst.is_file()
        assert r["linked"] == 1
        assert r["missing"] == []

    def test_non_case_dirs_ignored(self, tmp_path):
        view = tmp_path / "view"
        image_root = view / "image_only"
        (image_root / "PanTS_00000001").mkdir(parents=True)
        _write_nifti_gz(image_root / "PanTS_00000001" / "ct.nii.gz")
        (image_root / "unrelated_folder").mkdir()
        ct_all = tmp_path / "ct_all"
        r = csv_mod.make_ct_all_links(dest_root=view, ct_all=ct_all)
        assert r["linked"] == 1
        assert not (ct_all / "unrelated_folder").exists()


# ---------------------------------------------------------------------------
# 4. write_inventory
# ---------------------------------------------------------------------------
class TestWriteInventory:
    def test_csv_structure_and_counts(self, tmp_path, monkeypatch):
        """inventory.csv is written with correct columns and accurate counts."""
        view = tmp_path / "view"
        labels = tmp_path / "labels"
        # Only two cases out of EXPECTED_CASES
        for n in (1, 2):
            cid = f"PanTS_{n:08d}"
            (view / "image_only" / cid).mkdir(parents=True)
            _write_nifti_gz(view / "image_only" / cid / "ct.nii.gz")
            (labels / cid).mkdir(parents=True)
            _write_nifti_gz(labels / cid / "combined_labels.nii.gz")
        monkeypatch.setattr(csv_mod, "EXPECTED_CASES", 2)
        result = csv_mod.write_inventory(dest_root=view, labels_root=labels)
        inv = view / "inventory.csv"
        assert inv.is_file()
        with inv.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 2
        assert set(rows[0].keys()) == {"case_id", "ct_present", "labels_present",
                                        "bytes", "archive"}
        assert all(r["ct_present"] == "true" for r in rows)
        assert all(r["labels_present"] == "true" for r in rows)
        assert result["ct_present"] == 2
        assert result["missing"] == []

    def test_missing_ct_reported(self, tmp_path, monkeypatch):
        view = tmp_path / "view"
        labels = tmp_path / "labels"
        cid = "PanTS_00000001"
        (view / "image_only" / cid).mkdir(parents=True)
        # no ct.nii.gz
        (labels / cid).mkdir(parents=True)
        _write_nifti_gz(labels / cid / "combined_labels.nii.gz")
        monkeypatch.setattr(csv_mod, "EXPECTED_CASES", 1)
        result = csv_mod.write_inventory(dest_root=view, labels_root=labels)
        assert result["ct_present"] == 0
        assert cid in result["missing"]


# ---------------------------------------------------------------------------
# 5. write_header_check
# ---------------------------------------------------------------------------
class TestWriteHeaderCheck:
    def test_match_reported_correctly(self, tmp_path, monkeypatch):
        view = tmp_path / "view"
        labels = tmp_path / "labels"
        aff = np.diag([1.5, 1.5, 3.0, 1.0])
        for n in (1,):
            cid = f"PanTS_{n:08d}"
            (view / "image_only" / cid).mkdir(parents=True)
            _write_nifti_gz(view / "image_only" / cid / "ct.nii.gz", affine=aff)
            (labels / cid).mkdir(parents=True)
            _write_nifti_gz(labels / cid / "combined_labels.nii.gz", affine=aff)
        monkeypatch.setattr(csv_mod, "EXPECTED_CASES", 1)
        result = csv_mod.write_header_check(dest_root=view, labels_root=labels)
        hc = view / "header_check.csv"
        assert hc.is_file()
        with hc.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["status"] == "match"
        assert result["mismatch"] == 0

    def test_mismatch_reported_correctly(self, tmp_path, monkeypatch):
        view = tmp_path / "view"
        labels = tmp_path / "labels"
        aff_ct = np.diag([1.5, 1.5, 3.0, 1.0])
        aff_lab = np.diag([0.75, 0.75, 1.5, 1.0])
        cid = "PanTS_00000001"
        (view / "image_only" / cid).mkdir(parents=True)
        _write_nifti_gz(view / "image_only" / cid / "ct.nii.gz", affine=aff_ct)
        (labels / cid).mkdir(parents=True)
        _write_nifti_gz(labels / cid / "combined_labels.nii.gz", affine=aff_lab)
        monkeypatch.setattr(csv_mod, "EXPECTED_CASES", 1)
        result = csv_mod.write_header_check(dest_root=view, labels_root=labels)
        with (view / "header_check.csv").open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["status"] == "mismatch"
        assert result["mismatch"] == 1

    def test_missing_ct_marked_missing(self, tmp_path, monkeypatch):
        view = tmp_path / "view"
        labels = tmp_path / "labels"
        cid = "PanTS_00000001"
        (labels / cid).mkdir(parents=True)
        _write_nifti_gz(labels / cid / "combined_labels.nii.gz")
        monkeypatch.setattr(csv_mod, "EXPECTED_CASES", 1)
        csv_mod.write_header_check(dest_root=view, labels_root=labels)
        with (view / "header_check.csv").open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert rows[0]["status"] == "missing"


# ---------------------------------------------------------------------------
# 6. env helpers
# ---------------------------------------------------------------------------
class TestEnvHelpers:
    def test_env_ignored_when_listed(self, tmp_path):
        """When .gitignore (beside .env) contains '.env', env_is_ignored returns True."""
        gi = tmp_path / ".gitignore"
        gi.write_text(".env\n*.pyc\n", encoding="utf-8")
        env = tmp_path / ".env"
        env.write_text("FOO=bar\n", encoding="utf-8")
        # .gitignore is a sibling of .env, so env_is_ignored should return True
        assert csv_mod.env_is_ignored(env_file=env) is True

    def test_env_ignored_reads_sibling_gitignore(self, tmp_path):
        gi = tmp_path / ".gitignore"
        gi.write_text(".env\n*.log\n", encoding="utf-8")
        env = tmp_path / ".env"
        env.write_text("A=1\n", encoding="utf-8")
        assert csv_mod.env_is_ignored(env_file=env) is True

    def test_env_not_ignored_if_absent_from_gitignore(self, tmp_path):
        gi = tmp_path / ".gitignore"
        gi.write_text("*.pyc\n", encoding="utf-8")
        env = tmp_path / ".env"
        env.write_text("A=1\n", encoding="utf-8")
        assert csv_mod.env_is_ignored(env_file=env) is False

    def test_set_env_changes_only_pants_path(self, tmp_path):
        env = tmp_path / ".env"
        env.write_text("PANTS_PATH=D:\\old\nOTHER=x\n", encoding="utf-8")
        csv_mod.set_env_pants_path(env_file=env, value=r"D:\PanTS_view")
        lines = env.read_text(encoding="utf-8").splitlines()
        pants = [l for l in lines if l.startswith("PANTS_PATH=")]
        others = [l for l in lines if l.startswith("OTHER=")]
        assert pants == [r"PANTS_PATH=D:\PanTS_view"]
        assert others == ["OTHER=x"]

    def test_set_env_adds_line_if_missing(self, tmp_path):
        env = tmp_path / ".env"
        env.write_text("OTHER=x\n", encoding="utf-8")
        csv_mod.set_env_pants_path(env_file=env, value=r"D:\PanTS_view")
        text = env.read_text(encoding="utf-8")
        assert r"PANTS_PATH=D:\PanTS_view" in text
        assert "OTHER=x" in text

    def test_print_env_var_names_no_secrets(self, tmp_path, capsys):
        env = tmp_path / ".env"
        env.write_text("PANTS_PATH=D:\\some\\path\nSECRET_TOKEN=REALVALUE\n",
                        encoding="utf-8")
        csv_mod.print_env_var_names(env_file=env)
        out = capsys.readouterr().out
        # Must print the variable names
        assert "PANTS_PATH" in out
        assert "SECRET_TOKEN" in out
        # Must not print the values
        assert "REALVALUE" not in out
        assert r"D:\some\path" not in out
