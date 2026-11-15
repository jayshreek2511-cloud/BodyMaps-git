"""Tests for the blinded review sampler (blind_sample.py)."""
import csv
from pathlib import Path

import pytest

from blind_sample import (
    SEED, N_P, N_C, N_S, ID_LO, ID_HI,
    LUNG_AUDIT_CSV, SCORED_CSV,
    build_groups, draw_sample, read_rows, write_blind, write_key,
    REVIEW_COLUMNS,
)


def _synthetic_groups():
    """P, C and S that fully overlap so case-disjointness is actively exercised.

    S spans exactly the union of P and C, so a broken exclusion of already
    chosen cases would very likely leak a duplicate case into the S draw.
    """
    p = {f"PanTS_{1001 + i:08d}" for i in range(30)}   # 1001..1030
    c = {f"PanTS_{1031 + i:08d}" for i in range(30)}   # 1031..1060
    s = [(f"PanTS_{1001 + i:08d}", "stomach") for i in range(60)]  # == P | C
    return p, c, s


def test_same_seed_gives_same_sample():
    p, c, s = _synthetic_groups()
    first = draw_sample(p, c, s, SEED, N_P, N_C, N_S)
    second = draw_sample(p, c, s, SEED, N_P, N_C, N_S)
    assert first == second                      # reproducible
    assert len(first) == 50
    assert len({e["blind_id"] for e in first}) == 50
    assert {e["blind_id"] for e in first} == {f"B{i:03d}" for i in range(1, 51)}


def test_groups_disjoint():
    p, c, s = _synthetic_groups()
    entries = draw_sample(p, c, s, SEED, N_P, N_C, N_S)
    by_group = {"P": set(), "C": set(), "S": set()}
    for e in entries:
        by_group[e["group"]].add(e["case_id"])
    assert by_group["P"] & by_group["C"] == set()
    assert by_group["P"] & by_group["S"] == set()
    assert by_group["C"] & by_group["S"] == set()
    assert len(by_group["P"]) == N_P
    assert len(by_group["C"]) == N_C
    assert len(by_group["S"]) == N_S


def test_blind_csv_has_no_group_or_case_id(tmp_path):
    p, c, s = _synthetic_groups()
    entries = draw_sample(p, c, s, SEED, N_P, N_C, N_S)
    blind_path = tmp_path / "sample_blind.csv"
    write_blind(entries, blind_path)

    with blind_path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    # exact reviewer-facing columns; nothing that reveals identity or group
    assert list(rows[0].keys()) == ["blind_id"] + REVIEW_COLUMNS
    for forbidden in ("group", "case_id", "organ"):
        assert forbidden not in rows[0]
    # every review column is blank
    for r in rows:
        for col in REVIEW_COLUMNS:
            assert r[col] == ""
    # the raw file must not contain any case id or the PanTS marker
    text = blind_path.read_text(encoding="utf-8")
    assert "PanTS_" not in text
    for e in entries:
        assert e["case_id"] not in text


def test_key_csv_round_trips_blind_ids(tmp_path):
    p, c, s = _synthetic_groups()
    entries = draw_sample(p, c, s, SEED, N_P, N_C, N_S)
    key_path = tmp_path / "sample_KEY.csv"
    blind_path = tmp_path / "sample_blind.csv"
    write_key(entries, key_path)
    write_blind(entries, blind_path)
    with key_path.open(newline="", encoding="utf-8") as f:
        key_ids = {r["blind_id"] for r in csv.DictReader(f)}
    with blind_path.open(newline="", encoding="utf-8") as f:
        blind_ids = {r["blind_id"] for r in csv.DictReader(f)}
    assert key_ids == blind_ids == {f"B{i:03d}" for i in range(1, 51)}


def test_real_pipeline_reproducible(tmp_path):
    """If the source CSVs are present, the real draw is reproducible & disjoint."""
    if not (Path(LUNG_AUDIT_CSV).exists() and Path(SCORED_CSV).exists()):
        pytest.skip("source CSVs not available on this machine")
    audit = read_rows(LUNG_AUDIT_CSV)
    scored = read_rows(SCORED_CSV)
    p, c, s = build_groups(audit, scored, ID_LO, ID_HI)
    first = draw_sample(p, c, s, SEED, N_P, N_C, N_S)
    second = draw_sample(p, c, s, SEED, N_P, N_C, N_S)
    assert first == second
    assert len(first) == 50
    by_group = {"P": set(), "C": set(), "S": set()}
    for e in first:
        by_group[e["group"]].add(e["case_id"])
    assert by_group["P"] & by_group["C"] == set()
    assert by_group["P"] & by_group["S"] == set()
    assert by_group["C"] & by_group["S"] == set()
    assert len(by_group["P"]) == N_P
    assert len(by_group["C"]) == N_C
    assert len(by_group["S"]) == N_S
