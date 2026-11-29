import json

import nibabel as nib
import numpy as np
import pytest

from services.p1_nninteractive_demo import (
    RefinementDemoError,
    mask_nifti_bytes,
    refinement_info,
    resolve_refinement_assets,
)


def _write(path, data, affine=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    nib.save(nib.Nifti1Image(np.asarray(data), np.eye(4) if affine is None else affine), str(path))


def _fixture(tmp_path, *, mismatch=False, nonbinary=False):
    case_id, organ = "PanTS_00000950", "stomach"
    site_root = tmp_path / "site"
    output_root = tmp_path / "pilot"
    case_root = output_root / "cases" / f"{case_id}_{organ}"
    shape = (10, 11, 12)
    affine = np.diag([1.5, 1.5, 1.5, 1.0])
    ct = np.zeros(shape, np.int16)
    _write(site_root / "image_only" / case_id / "ct.nii.gz", ct, affine)
    original = np.zeros(shape, np.uint8); original[2:6, 2:6, 2:6] = 1
    candidate = original.copy(); candidate[6:8, 6:8, 6:8] = 1
    refined = candidate.copy(); refined[2, 2, 2] = 0
    _write(case_root / "masks" / "original_panTS.nii.gz", original, affine)
    _write(case_root / "masks" / "dartseg_candidate.nii.gz", candidate, affine)
    refined_affine = affine.copy()
    if mismatch:
        refined_affine[0, 3] += 1.0
    if nonbinary:
        refined = refined.astype(np.float32); refined[0, 0, 0] = 0.5
    _write(case_root / "masks" / "nninteractive_refined.nii.gz", refined, refined_affine)
    provenance = {
        "package": "nnInteractive",
        "package_version": "2.7.0",
        "grid": {"shape_ras": list(shape), "affine_ras": affine.tolist()},
    }
    case_root.mkdir(parents=True, exist_ok=True)
    (case_root / "provenance_and_prompts.json").write_text(json.dumps(provenance), encoding="utf-8")
    return case_id, organ, site_root, output_root


def test_resolves_four_case_pilot_grid_and_marks_review_required(tmp_path):
    case_id, organ, site_root, output_root = _fixture(tmp_path)
    assets = resolve_refinement_assets(case_id, organ, site_root=site_root, output_root=output_root)
    info = refinement_info(assets, base_url="/api/p1-refinement/PanTS_00000950/stomach")
    assert assets.images["ct"].shape == assets.images["nninteractive"].shape
    assert info["qc_status"].startswith("REVIEW_REQUIRED")
    assert info["nninteractive_voxels"] > 0
    loaded = nib.Nifti1Image.from_bytes(mask_nifti_bytes(assets, "nninteractive"))
    assert loaded.shape == assets.images["ct"].shape
    assert set(np.unique(np.asanyarray(loaded.dataobj))).issubset({0, 1})


def test_rejects_case_outside_allowlist(tmp_path):
    _case_id, _organ, site_root, output_root = _fixture(tmp_path)
    with pytest.raises(RefinementDemoError, match="four completed pilot"):
        resolve_refinement_assets("PanTS_00000951", "stomach", site_root=site_root, output_root=output_root)


def test_rejects_refined_mask_affine_mismatch(tmp_path):
    case_id, organ, site_root, output_root = _fixture(tmp_path, mismatch=True)
    with pytest.raises(RefinementDemoError, match="nninteractive mask does not match"):
        resolve_refinement_assets(case_id, organ, site_root=site_root, output_root=output_root)


def test_rejects_nonbinary_refined_mask(tmp_path):
    case_id, organ, site_root, output_root = _fixture(tmp_path, nonbinary=True)
    with pytest.raises(RefinementDemoError, match="finite binary"):
        resolve_refinement_assets(case_id, organ, site_root=site_root, output_root=output_root)
