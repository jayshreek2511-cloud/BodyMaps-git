import base64
import gzip
from io import BytesIO

import nibabel as nib
import numpy as np
import pytest

from services import nninteractive_predictor as predictor
from services.p1_corrections import (
    CorrectionValidationError,
    decode_baseline_b64,
    decode_gzip_bytes,
    merge_stomach_only,
    nifti_gzip_bytes,
    save_correction_copy,
    validate_label_geometry,
)
from services.advanced_analysis import _browser_interaction


def _image(shape=(4, 5, 3)):
    affine = np.array([[2, 0, 0, 10], [0, 3, 0, 20], [0, 0, 4, 30], [0, 0, 0, 1]], dtype=float)
    data = np.zeros(shape, dtype=np.uint8)
    return nib.Nifti1Image(data, affine)


def _geometry(img):
    lps = np.diag([-1.0, -1.0, 1.0, 1.0]) @ img.affine
    spacing = np.linalg.norm(lps[:3, :3], axis=0)
    direction = lps[:3, :3] / spacing[np.newaxis, :]
    return {
        "dimensions": list(img.shape),
        "spacing": spacing.tolist(),
        "origin": lps[:3, 3].tolist(),
        "direction": direction.T.reshape(-1).tolist(),
    }


def test_geometry_matches_ras_nifti_when_frontend_sends_lps():
    img = _image()
    validate_label_geometry(img, list(img.shape), _geometry(img))
    wrong = _geometry(img)
    wrong["origin"][0] += 1
    with pytest.raises(CorrectionValidationError, match="origin"):
        validate_label_geometry(img, list(img.shape), wrong)


def test_baseline_gzip_decode_checks_size_binary_values_and_fortran_order():
    raw = bytes([1, 0, 0, 1, 1, 0])
    encoded = base64.b64encode(gzip.compress(raw)).decode("ascii")
    mask = decode_baseline_b64(encoded, (2, 3, 1))
    assert mask.shape == (2, 3, 1)
    assert mask[0, 0, 0] == 1 and mask[1, 0, 0] == 0
    assert mask[1, 1, 0] == 1
    with pytest.raises(CorrectionValidationError):
        decode_baseline_b64(base64.b64encode(gzip.compress(b"\x02" * 6)).decode(), (2, 3, 1))
    with pytest.raises(CorrectionValidationError):
        decode_gzip_bytes(gzip.compress(b"abc"), 4)


def test_cropped_scribble_payload_decodes_in_voxel_axis_order():
    raw = bytes([1, 0, 0, 1, 1, 0])
    record = {
        "type": "lasso",
        "is_positive": False,
        "lasso_mask": base64.b64encode(raw).decode("ascii"),
        "lasso_bbox": [[1, 3], [1, 4], [2, 3]],
    }
    interaction = _browser_interaction(np.zeros((4, 5, 3)), np.eye(4), record)
    assert interaction["is_positive"] is False
    assert interaction["lasso_image"].shape == (2, 3, 1)
    assert interaction["lasso_image"][1, 1, 0] == 1
    with pytest.raises(ValueError, match="size"):
        _browser_interaction(np.zeros((4, 5, 3)), np.eye(4), {**record, "lasso_mask": "AQ=="})


def test_stomach_merge_preserves_neighbor_labels_and_rejects_changes():
    original = np.array([[[0], [25], [14], [6]]], dtype=np.uint8)
    submitted = np.array([[[25], [0], [14], [6]]], dtype=np.uint8)
    merged = merge_stomach_only(original, submitted)
    assert merged.tolist() == submitted.tolist()
    assert original.tolist() == [[[0], [25], [14], [6]]]
    submitted[0, 0, 0] = 14
    with pytest.raises(CorrectionValidationError, match="unexpected"):
        merge_stomach_only(original, submitted)
    submitted[0, 0, 0] = 25
    submitted[0, 2, 0] = 25
    with pytest.raises(CorrectionValidationError, match="neighboring"):
        merge_stomach_only(original, submitted)


def test_gzip_nifti_response_retains_shape_and_affine():
    reference = _image()
    mask = np.zeros(reference.shape, dtype=np.uint8)
    mask[1, 2, 1] = 1
    payload = nifti_gzip_bytes(mask, reference)
    reopened = nib.Nifti1Image.from_bytes(gzip.decompress(payload))
    assert reopened.shape == reference.shape
    np.testing.assert_allclose(reopened.affine, reference.affine)
    assert np.asarray(reopened.dataobj).sum() == 1


def test_save_creates_independent_unique_copy_and_rejects_traversal(tmp_path):
    reference = _image((2, 2, 2))
    original = np.zeros(reference.shape, dtype=np.uint8)
    data = original.copy()
    data[0, 0, 0] = 25
    root = tmp_path / "corrections"
    first = save_correction_copy("5444", data, reference, root)
    second = save_correction_copy("5444", data, reference, root)
    assert first != second and first.exists() and second.exists()
    reopened = nib.load(str(first))
    np.testing.assert_allclose(reopened.affine, reference.affine)
    assert np.asarray(reopened.dataobj).sum() == 25
    with pytest.raises(CorrectionValidationError, match="numeric"):
        save_correction_copy("../5444", data, reference, root)
    with pytest.raises(CorrectionValidationError, match="protected"):
        save_correction_copy("5444", data, reference, root, protected_roots=(tmp_path,))


class _FakeSession:
    def __init__(self):
        self.calls = []
        self.target = None

    def set_image(self, image):
        self.calls.append(("image", tuple(image.shape)))

    def set_target_buffer(self, target):
        self.target = target
        self.calls.append(("target", tuple(target.shape)))

    def add_initial_seg_interaction(self, mask, run_prediction=True):
        self.target[:] = mask
        self.calls.append(("baseline", run_prediction))

    def reset_interactions(self):
        self.calls.append(("reset",))
        if self.target is not None:
            self.target.fill(0)

    def add_point_interaction(self, coords, include_interaction, run_prediction=True, **kwargs):
        self.calls.append(("point", tuple(coords), include_interaction, run_prediction))
        if run_prediction:
            self.target[0, 0, 0] = int(include_interaction)

    def add_bbox_interaction(self, box, include_interaction, run_prediction=True, **kwargs):
        self.calls.append(("box", include_interaction, run_prediction))
        if run_prediction and not include_interaction:
            self.target[0, 0, 0] = 0

    def add_scribble_interaction(self, mask, include_interaction, run_prediction=True, **kwargs):
        self.calls.append(("scribble", include_interaction, run_prediction))

    def add_lasso_interaction(self, mask, include_interaction, run_prediction=True, **kwargs):
        self.calls.append(("lasso", include_interaction, run_prediction))

    def _predict(self, force_full_refine=False):
        self.calls.append(("predict", force_full_refine))
        self.target[1, 1, 1] = 1

    def close(self):
        self.calls.append(("close",))


def _clean_predictor(monkeypatch):
    predictor._reset_session()
    fake = _FakeSession()
    monkeypatch.setattr(predictor, "_new_session", lambda: fake)
    monkeypatch.setattr(predictor, "_session", fake)
    monkeypatch.setattr(predictor, "_active_prompt_state", None)
    return fake


def test_token_session_accumulates_positive_negative_prompts_and_releases(monkeypatch):
    fake = _clean_predictor(monkeypatch)
    ct = np.zeros((3, 3, 3), dtype=np.float32)
    baseline = np.zeros(ct.shape, dtype=np.uint8)
    baseline[2, 2, 2] = 1
    first = predictor.predict(ct, "5444:full", point_ijk=(0, 0, 0),
        session_token="token-a", segment_label=25, initial_seg=baseline, inject_baseline=True)
    second = predictor.predict(ct, "5444:full", box_ijk=((0, 0, 0), (1, 1, 1)),
        session_token="token-a", segment_label=25, expect_session=True, is_positive=False)
    assert first[2, 2, 2] == 1
    assert second[0, 0, 0] == 0
    assert [c for c in fake.calls if c[0] == "point"][0][2] is True
    assert [c for c in fake.calls if c[0] == "box"][0][1] is False
    assert sum(c[0] == "reset" for c in fake.calls) == 1  # new session only; no reset between prompts
    assert predictor.session_is_active("token-a")
    assert predictor.release_prompt_session("token-a", "5444:full", 25)
    assert not predictor.session_is_active("token-a")


def test_expected_missing_session_raises_lost_and_sync_replays_once(monkeypatch):
    fake = _clean_predictor(monkeypatch)
    ct = np.zeros((3, 3, 3), dtype=np.float32)
    with pytest.raises(predictor.PromptSessionLost):
        predictor.predict(ct, "5444:full", point_ijk=(0, 0, 0), session_token="missing",
                          segment_label=25, expect_session=True)
    result = predictor.sync_prompt_session(ct, "5444:full", "token-b", 25,
        np.zeros(ct.shape, dtype=np.uint8), [
            {"point_ijk": (1, 1, 1), "is_positive": False},
        ])
    assert result[1, 1, 1] == 1
    assert ("point", (1, 1, 1), False, False) in fake.calls
    assert fake.calls.count(("predict", True)) == 1


def test_token_case_switch_marks_old_session_lost(monkeypatch):
    _clean_predictor(monkeypatch)
    ct = np.zeros((2, 2, 2), dtype=np.float32)
    predictor.predict(ct, "5444:full", point_ijk=(0, 0, 0), session_token="token-a", segment_label=25)
    with pytest.raises(predictor.PromptSessionLost):
        predictor.predict(ct, "5445:full", point_ijk=(0, 0, 0), session_token="token-a",
                          segment_label=25, expect_session=True)
    predictor._reset_session()

@pytest.fixture
def api_test_client(monkeypatch, tmp_path):
    import importlib
    from flask import Flask
    routes = importlib.import_module("api.api_blueprint")
    app = Flask("p1-api-test")
    app.register_blueprint(routes.api_blueprint, url_prefix="/api")
    fake_ct_path = tmp_path / "ct.nii.gz"
    fake_ct_path.write_bytes(b"test-placeholder")
    ct_img = _image((2, 3, 4))
    ct = np.zeros(ct_img.shape, dtype=np.float32)
    monkeypatch.setattr(routes, "_case_ct_path", lambda case_id, low=False: str(fake_ct_path))
    monkeypatch.setattr(routes, "_load_ct_cached", lambda path, key: (ct_img, ct))
    return app.test_client(), routes, ct_img, ct


def test_interactive_route_emits_valid_gzip_nifti_and_active_header(api_test_client, monkeypatch):
    client, routes, ct_img, ct = api_test_client
    predicted = np.zeros(ct.shape, dtype=np.uint8)
    predicted[1, 2, 3] = 1
    from services import advanced_analysis, nninteractive_predictor
    monkeypatch.setattr(advanced_analysis, "segment_from_browser_prompt", lambda *args, **kwargs: (predicted, "nninteractive"))
    monkeypatch.setattr(nninteractive_predictor, "session_is_active", lambda token: True)
    response = client.post("/api/interactive-segment/5444", json={
        "session_token": "token-test", "segment_label": 25,
        "point_lps": [0, 0, 0], "action": "interact",
    })
    assert response.status_code == 200
    assert response.headers["X-Prompt-Session"] == "active"
    reopened = nib.Nifti1Image.from_bytes(gzip.decompress(response.data))
    assert reopened.shape == ct_img.shape
    np.testing.assert_allclose(reopened.affine, ct_img.affine)
    assert np.asarray(reopened.dataobj)[1, 2, 3] == 1


def test_interactive_route_returns_frontend_session_lost_contract(api_test_client, monkeypatch):
    client, routes, ct_img, ct = api_test_client
    from services import advanced_analysis
    def lost(*args, **kwargs):
        from services.advanced_analysis import SegmentError
        raise SegmentError("session_expired", "expired")
    monkeypatch.setattr(advanced_analysis, "segment_from_browser_prompt", lost)
    response = client.post("/api/interactive-segment/5444", json={
        "session_token": "token-expired", "segment_label": 25,
        "point_lps": [0, 0, 0], "expect_session": True,
    })
    assert response.status_code == 409
    assert response.get_json()["code"] == "session_lost"
    assert response.headers["X-Prompt-Session"] == "none"
