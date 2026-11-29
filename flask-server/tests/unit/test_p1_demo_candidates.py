import nibabel as nib
import numpy as np
import pytest

from services.p1_demo_candidates import (
    ALLOWED_PAIRS,
    DemoAssets,
    DemoCandidateError,
    _validate_grid,
    candidate_info,
    display_nifti_bytes,
    reference_display_nifti_bytes,
    resolve_assets,
)


def _write_nifti(path, data, affine=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    nib.save(nib.Nifti1Image(np.asarray(data), affine if affine is not None else np.eye(4)), str(path))
    return path


def _synthetic_assets(tmp_path, *, candidate_data=None, combined_data=None, reference_data=None, affine=None):
    shape = (5, 6, 7)
    affine = np.eye(4) if affine is None else affine
    candidate_data = np.zeros(shape, np.uint8) if candidate_data is None else candidate_data
    combined_data = np.zeros(shape, np.uint8) if combined_data is None else combined_data
    ct = _write_nifti(tmp_path / "ct.nii.gz", np.zeros(shape, np.int16), affine)
    reference_data = np.zeros(shape, np.uint8) if reference_data is None else reference_data
    reference = _write_nifti(tmp_path / "reference.nii.gz", reference_data, affine)
    combined = _write_nifti(tmp_path / "combined.nii.gz", combined_data, affine)
    candidate = _write_nifti(tmp_path / "candidate.nii.gz", candidate_data, affine)
    findings = tmp_path / "case_findings.json"
    findings.write_text('{"reference_voxels": 0, "clean_voxels": 0, "technical_status_v13": "TECHNICAL_PASS", "anatomical_status": "ANATOMICAL_UNREVIEWED"}', encoding="utf-8")
    return DemoAssets("PanTS_00000950", "stomach", ct, reference, combined, candidate, findings, "test", {})


def test_fixed_four_pair_and_explicit_published_vs_viewer_ids():
    assert ALLOWED_PAIRS == {
        ("PanTS_00000950", "stomach"), ("PanTS_00001802", "stomach"),
        ("PanTS_00003049", "colon"), ("PanTS_00001026", "colon"),
    }
    assets = resolve_assets("PanTS_00000950", "stomach", r"D:\PanTS_view")
    assert assets.candidate_path.name == "stomach.nii.gz"
    assert _validate_grid(assets)[2].dtype == np.bool_


def test_rejects_unapproved_case_or_organ():
    with pytest.raises(DemoCandidateError, match="four approved"):
        resolve_assets("PanTS_00000951", "stomach", r"D:\PanTS_view")
    with pytest.raises(DemoCandidateError, match="four approved"):
        resolve_assets("PanTS_00000950", "colon", r"D:\PanTS_view")


def test_grid_validation_rejects_affine_mismatch(tmp_path):
    candidate = np.zeros((5, 6, 7), np.uint8)
    assets = _synthetic_assets(tmp_path, candidate_data=candidate)
    bad_affine = np.eye(4)
    bad_affine[0, 3] = 2
    _write_nifti(assets.candidate_path, candidate, bad_affine)
    with pytest.raises(DemoCandidateError, match="same physical grid"):
        _validate_grid(assets)


def test_candidate_must_be_binary(tmp_path):
    assets = _synthetic_assets(tmp_path, candidate_data=np.full((5, 6, 7), 3, np.uint8))
    with pytest.raises(DemoCandidateError, match="binary 0/1"):
        _validate_grid(assets)


def test_display_keeps_candidate_voxels_and_marks_conflicts(tmp_path):
    candidate = np.zeros((5, 6, 7), np.uint8)
    candidate[1, 1, 1] = 1
    candidate[2, 2, 2] = 1
    combined = np.zeros_like(candidate)
    combined[1, 1, 1] = 14  # liver overlap is a conflict for the stomach candidate
    assets = _synthetic_assets(tmp_path, candidate_data=candidate, combined_data=combined)
    rendered = nib.Nifti1Image.from_bytes(display_nifti_bytes(assets))
    values = np.asanyarray(rendered.dataobj)
    assert set(np.unique(values).tolist()) == {0, 1, 2}
    assert int(np.count_nonzero(values)) == 2
    info = candidate_info(assets, display_url="/display.nii", mesh_base_url="/mesh")
    assert info["conflict_voxels"] == 1
    assert info["conflict_label_counts"] == {"14": 1}
    assert info["qc_status"] == "TECHNICAL_PASS · ANATOMICAL_UNREVIEWED"
    assert info["reference_display_url"].endswith("/reference.nii")
    assert info["reference_mesh_url"].endswith("/reference.glb")


def test_reference_display_is_separate_binary_layer_with_geometry_preserved(tmp_path):
    reference = np.zeros((5, 6, 7), np.uint8)
    reference[1:3, 2:4, 3] = 1
    affine = np.diag([1.5, 2.0, 3.0, 1.0])
    affine[:3, 3] = [-20, 11, -8]
    assets = _synthetic_assets(tmp_path, reference_data=reference, affine=affine)
    rendered = nib.Nifti1Image.from_bytes(reference_display_nifti_bytes(assets))
    values = np.asanyarray(rendered.dataobj)
    assert set(np.unique(values).tolist()) == {0, 1}
    assert int(np.count_nonzero(values)) == 4
    ct = nib.load(str(assets.ct_path))
    assert rendered.shape == ct.shape
    assert np.allclose(rendered.affine, ct.affine)


def test_local_api_exposes_only_approved_pairs(monkeypatch):
    from flask import Flask
    from api.api_blueprint import api_blueprint
    from constants import Constants

    monkeypatch.setattr(Constants, "PANTS_PATH", r"D:\PanTS_view")
    app = Flask(__name__)
    app.register_blueprint(api_blueprint, url_prefix="/api")
    client = app.test_client()
    remote = client.get("/api/p1-demo/PanTS_00000950/stomach/info", environ_base={"REMOTE_ADDR": "192.168.1.5"})
    assert remote.status_code == 403
    local = client.get("/api/p1-demo/PanTS_00000950/stomach/info", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert local.status_code == 200
    assert local.json["viewer_segment_id"] == 26
    assert local.json["published_label_id"] == 25
    assert local.json["reference_display_url"].endswith("/reference.nii")
    assert local.json["qc_status"].endswith("ANATOMICAL_UNREVIEWED")
    reference = client.get("/api/p1-demo/PanTS_00000950/stomach/reference.nii", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert reference.status_code == 200
    displayed = nib.Nifti1Image.from_bytes(reference.data)
    assert displayed.shape == nib.load(str(resolve_assets("PanTS_00000950", "stomach", r"D:\PanTS_view").ct_path)).shape
