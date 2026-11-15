"""Post-processing status taxonomy for existing Stage 0 CSVs.

Coverage proxy is provisional, descriptive label-only evidence. It cannot establish
that the organ is present in the CT. It only records whether selected neighbour
label IDs occur in label_ids_present; it is not a missing-annotation diagnosis.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

SCORED_CSV = Path(r"D:\PanTS_data\scored_all.csv")
FEATURES_CSV = Path(r"D:\PanTS_data\features_all.csv")
OUTPUT_CSV = Path(r"D:\PanTS_data\status_v2\status_taxonomy.csv")

# Provisional and descriptive only; these IDs do not establish CT coverage.
COVERAGE_NEIGHBOURS = {
    "colon": {"liver": 14, "kidney_left": 12, "kidney_right": 13, "bladder": 4},
    "stomach": {"liver": 14, "spleen": 24, "pancreas": 17},
}
PROCESSING_FAILURE_TERMS = (
    "file_unreadable",
    "missing_organ_file",
    "separate_mask_geometry_mismatch",
)
RANGE_WARNING_TERMS = (
    "volume_below_5ml",
    "volume_above_",
    "too_many_components",
)
OUTPUT_COLUMNS = [
    "case_id", "organ", "old_stage0_status", "old_technical_error",
    "empty_mask", "status_v2", "status_reason", "coverage_proxy",
    "n_label_ids_present",
]


def _error_text(value: Any) -> str:
    return "" if pd.isna(value) else str(value)


def parse_label_ids(value: Any) -> set[int]:
    """Parse the comma-separated label_ids_present field into a set of IDs."""
    if pd.isna(value):
        return set()
    result: set[int] = set()
    for token in str(value).split(","):
        token = token.strip()
        if token:
            result.add(int(token))
    return result


def coverage_proxy(organ: str, present_ids: set[int]) -> str:
    """Return provisional neighbour-label evidence: strong, partial, or none."""
    neighbours = COVERAGE_NEIGHBOURS.get(str(organ).lower())
    if not neighbours:
        return "none"
    neighbour_ids = set(neighbours.values())
    count = len(neighbour_ids & present_ids)
    if count == len(neighbour_ids):
        return "strong"
    if count == 0:
        return "none"
    return "partial"


def classify_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Apply the ordered post-processing taxonomy to one joined input row."""
    error = _error_text(row.get("technical_error"))
    volume = row.get("volume_ml")
    empty = False if pd.isna(volume) else float(volume) == 0.0
    old_status = row.get("stage0_status")

    # Processing failures take precedence over empty volume, by design.
    if any(term in error for term in PROCESSING_FAILURE_TERMS):
        status, reason = "processing_failure", error
    elif empty:
        status, reason = "not_assessable", "volume_ml == 0"
    elif any(term in error for term in RANGE_WARNING_TERMS):
        status, reason = "range_warning", error
    else:
        status, reason = old_status, "carried_over_original_stage0_status"

    ids = parse_label_ids(row.get("label_ids_present"))
    proxy = coverage_proxy(str(row.get("organ", "")), ids) if empty else ""
    return {
        "case_id": row.get("case_id"),
        "organ": row.get("organ"),
        "old_stage0_status": old_status,
        "old_technical_error": row.get("technical_error"),
        "empty_mask": bool(empty),
        "status_v2": status,
        "status_reason": reason,
        "coverage_proxy": proxy,
        "n_label_ids_present": len(ids),
    }


def build_status_table(scored: pd.DataFrame, features: pd.DataFrame) -> pd.DataFrame:
    """Join read-only source tables and return one taxonomy row per unique key."""
    keys = ["case_id", "organ"]
    for name, frame in (("scored", scored), ("features", features)):
        missing = set(keys) - set(frame.columns)
        if missing:
            raise ValueError(f"{name} input missing key columns: {sorted(missing)}")
        if frame.duplicated(keys).any():
            raise ValueError(f"{name} input has duplicate (case_id, organ) rows")
    for col in ("stage0_status", "technical_error"):
        if col not in scored.columns:
            raise ValueError(f"scored input missing {col}")
    for col in ("volume_ml", "technical_error", "label_ids_present"):
        if col not in features.columns:
            raise ValueError(f"features input missing {col}")

    left = scored[keys + ["stage0_status", "technical_error"]]
    right = features[keys + ["volume_ml", "technical_error", "label_ids_present"]]
    joined = left.merge(right, on=keys, how="outer", suffixes=("_scored", "_features"),
                        indicator=True, validate="one_to_one", sort=False)
    if not joined["_merge"].eq("both").all():
        counts = joined["_merge"].value_counts().to_dict()
        raise ValueError(f"scored/features key mismatch: {counts}")
    errors_match = joined["technical_error_scored"].fillna("").astype(str).eq(
        joined["technical_error_features"].fillna("").astype(str)
    )
    if not errors_match.all():
        raise ValueError(f"technical_error differs between inputs on {(~errors_match).sum()} rows")

    joined = joined.rename(columns={
        "technical_error_scored": "technical_error",
    })
    rows = [classify_row(row) for row in joined.to_dict(orient="records")]
    result = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    if result.duplicated(keys).any() or len(result) != len(scored):
        raise AssertionError("Output must preserve one row per scored (case_id, organ)")
    return result


def _organ_counts(frame: pd.DataFrame, mask: pd.Series) -> dict[str, int]:
    return frame.loc[mask, "organ"].value_counts().reindex(["colon", "stomach"], fill_value=0).astype(int).to_dict()


def assert_real_data_regressions(result: pd.DataFrame) -> None:
    """Print and assert the pinned expected counts on the real project inputs."""
    empty = result["empty_mask"]
    processing = result["status_v2"].eq("processing_failure")
    range_warning = result["status_v2"].eq("range_warning")
    not_assessable = result["status_v2"].eq("not_assessable")
    suspected = result["status_v2"].eq("suspected_missing_annotation")
    carried = ~(processing | not_assessable | range_warning)
    print(f"rows={len(result)}")
    print(f"empty_mask={int(empty.sum())}; by organ={_organ_counts(result, empty)}")
    print(f"not_assessable empty rows={int((empty & not_assessable).sum())}")
    print(f"processing_failure={int(processing.sum())}")
    print(f"suspected_missing_annotation={int(suspected.sum())}")
    print(f"range_warning={int(range_warning.sum())}; by organ={_organ_counts(result, range_warning)}")
    print(f"carried_over={int(carried.sum())}; by organ={_organ_counts(result, carried)}")
    for organ in ("colon", "stomach"):
        empty_org = empty & result["organ"].eq(organ)
        counts = result.loc[empty_org, "coverage_proxy"].value_counts()
        coverage = {name: int(counts.get(name, 0)) for name in ("strong", "partial", "none")}
        print(f"{organ} empty coverage_proxy={coverage}")
    expected = {
        "rows": (len(result), 19802),
        "empty": (int(empty.sum()), 749),
        "empty_colon": (int((empty & result.organ.eq("colon")).sum()), 394),
        "empty_stomach": (int((empty & result.organ.eq("stomach")).sum()), 355),
        "all_empty_not_assessable": (bool((result.loc[empty, "status_v2"] == "not_assessable").all()), True),
        "processing_failure": (int(processing.sum()), 0),
        "suspected_missing_annotation": (int(suspected.sum()), 0),
        "range_warning": (int(range_warning.sum()), 1408),
        "range_colon": (int((range_warning & result.organ.eq("colon")).sum()), 1144),
        "range_stomach": (int((range_warning & result.organ.eq("stomach")).sum()), 264),
        "carried": (int(carried.sum()), 17645),
        "carried_colon": (int((carried & result.organ.eq("colon")).sum()), 8363),
        "carried_stomach": (int((carried & result.organ.eq("stomach")).sum()), 9282),
        "carry_status_unchanged": (bool((result.loc[carried, "status_v2"] == result.loc[carried, "old_stage0_status"]).all()), True),
    }
    for organ, expected_coverage in (("colon", {"strong": 22, "partial": 197, "none": 175}),
                                     ("stomach", {"strong": 8, "partial": 100, "none": 247})):
        mask = empty & result.organ.eq(organ)
        actual = result.loc[mask, "coverage_proxy"].value_counts()
        for label, count in expected_coverage.items():
            expected[f"{organ}_coverage_{label}"] = (int(actual.get(label, 0)), count)
    failures = {name: (actual, want) for name, (actual, want) in expected.items() if actual != want}
    for name, (actual, want) in expected.items():
        assert actual == want, f"{name}: expected {want!r}, got {actual!r}"
    assert not result["status_v2"].eq("suspected_missing_annotation").any()
    print("real-data regression assertions: PASS")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(scored_path: Path = SCORED_CSV, features_path: Path = FEATURES_CSV,
        output_path: Path = OUTPUT_CSV) -> pd.DataFrame:
    """Validate real inputs and write the output once; existing output is refused."""
    output_path = Path(output_path)
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing output: {output_path}")
    before = {Path(p): sha256(Path(p)) for p in (scored_path, features_path)}
    scored = pd.read_csv(scored_path)
    features = pd.read_csv(features_path)
    result = build_status_table(scored, features)
    assert_real_data_regressions(result)
    after = {Path(p): sha256(Path(p)) for p in (scored_path, features_path)}
    assert before == after, "Input CSV SHA-256 changed during processing"
    for path in (scored_path, features_path):
        print(f"input_sha256 {path}: {before[Path(path)]} (unchanged)")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing output: {output_path}")
    result.to_csv(output_path, index=False)
    print(f"Wrote {len(result)} rows to {output_path}")
    return result


if __name__ == "__main__":
    run()
