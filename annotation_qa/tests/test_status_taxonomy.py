import pandas as pd
import pytest

import status_taxonomy as tax


def row(case_id, organ="colon", volume=10, error="", old="provisional_ok", ids="14,12,13,4"):
    return {"case_id": case_id, "organ": organ, "volume_ml": volume,
            "technical_error": error, "stage0_status": old,
            "label_ids_present": ids}


def test_taxonomy_precedence_and_carry_over():
    fixtures = [
        row("empty", volume=0, error="", ids="14,12,13,4"),
        row("unreadable", volume=0, error="file_unreadable: bad nifti"),
        row("missing", volume=0, error="missing_organ_file"),
        row("geometry", volume=0, error="separate_mask_geometry_mismatch"),
        row("small", volume=1, error="volume_below_5ml"),
        row("fragmented", volume=10, error="too_many_components: 25"),
        row("edge", volume=10, error="", old="provisional_ok"),
        row("normal", volume=20, error="", old="suspicious"),
    ]
    got = {r["case_id"]: tax.classify_row(r) for r in fixtures}
    assert got["empty"]["status_v2"] == "not_assessable"
    assert got["empty"]["coverage_proxy"] == "strong"
    assert got["empty"]["n_label_ids_present"] == 4
    for case_id in ("unreadable", "missing", "geometry"):
        assert got[case_id]["status_v2"] == "processing_failure"
        assert got[case_id]["status_v2"] != "not_assessable"
    assert got["small"]["status_v2"] == "range_warning"
    assert got["fragmented"]["status_v2"] == "range_warning"
    assert got["edge"]["status_v2"] == "provisional_ok"
    assert got["normal"]["status_v2"] == "suspicious"
    assert all(r["status_v2"] != "suspected_missing_annotation" for r in got.values())
    assert got["empty"]["status_reason"] == "volume_ml == 0"
    assert got["small"]["status_reason"] == "volume_below_5ml"
    assert got["normal"]["status_reason"] == "carried_over_original_stage0_status"


def test_coverage_proxy_partial_and_none():
    assert tax.coverage_proxy("colon", {14, 12}) == "partial"
    assert tax.coverage_proxy("colon", {1, 2}) == "none"
    assert tax.coverage_proxy("stomach", {14, 24, 17}) == "strong"
    assert tax.coverage_proxy("stomach", {14}) == "partial"


def test_output_refuses_overwrite(tmp_path):
    target = tmp_path / "status_taxonomy.csv"
    target.write_text("keep me", encoding="utf-8")
    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        tax.run(output_path=target)
    assert target.read_text(encoding="utf-8") == "keep me"


def test_real_input_regressions_and_hashes():
    scored_path = tax.SCORED_CSV
    features_path = tax.FEATURES_CSV
    before = {path: tax.sha256(path) for path in (scored_path, features_path)}
    scored = pd.read_csv(scored_path)
    features = pd.read_csv(features_path)
    result = tax.build_status_table(scored, features)
    tax.assert_real_data_regressions(result)
    after = {path: tax.sha256(path) for path in (scored_path, features_path)}
    assert before == after
    for path in (scored_path, features_path):
        print(f"input_sha256 {path}: {before[path]} (unchanged)")
    if tax.OUTPUT_CSV.exists():
        with pytest.raises(FileExistsError, match="Refusing to overwrite"):
            tax.run()
    else:
        written = tax.run()
        assert len(written) == 19802
        assert tax.OUTPUT_CSV.exists()
