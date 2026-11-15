"""Blinded review sample builder for PanTS cases 1001-2000.

Reads ``lung_audit_all.csv`` and ``scored_all.csv`` (read-only), partitions
cases into groups P (pile-up), C (control) and S (small-organ), draws a
reproducible random sample, and writes a reviewer-facing ``sample_blind.csv``
(blind ids only) plus an internal ``sample_KEY.csv`` mapping blind ids back to
cases. No download or image generation happens here.

Group definitions (cases 1001-2000 only):
    gap_mm          = min(lung_left_z_min_mm, lung_right_z_min_mm)
                      - min(kidney_left_z_min_mm, kidney_right_z_min_mm)
                      (missing z-values ignored; undefined if a side is empty)
    kidney_extent_mm= max over both kidneys of (z_max - z_min)
    P (pile-up)     : gap_mm <= 20 and kidney_extent_mm >= 60
    C (control)     : gap_mm > 100
    S (small)       : scored rows with 0 < volume_ml < 50,
                      stage0_status == provisional_ok, and
                      touches_scan_edge_z_min / touches_scan_edge_z_max both
                      false (one row per case and organ)
"""
import csv
import random
from collections import Counter
from pathlib import Path

# --- fixed configuration -----------------------------------------------------
LUNG_AUDIT_CSV = r"D:\PanTS_data\lung_audit_all.csv"
SCORED_CSV = r"D:\PanTS_data\scored_all.csv"
OUT_DIR = Path(r"D:\PanTS_data\blind_block1001_2000")
ID_LO, ID_HI = 1001, 2000
SEED = 42
N_P, N_C, N_S = 20, 20, 10
REVIEW_COLUMNS = ["stomach_ok", "colon_ok", "lung_ok",
                  "error_type", "confidence", "notes"]
KEY_COLUMNS = ["blind_id", "case_id", "organ", "group"]
# Approximate expectations from the data; used only for a printed sanity note.
EXPECTED = {"P": 152, "C": 360, "S": 71}


# --- small parsing helpers ---------------------------------------------------
def case_number(case_id):
    """Return the integer tail of a ``PanTS_00001001`` style id."""
    return int(str(case_id).split("_")[-1])


def in_range(case_id, lo=ID_LO, hi=ID_HI):
    try:
        return lo <= case_number(case_id) <= hi
    except (ValueError, IndexError, TypeError):
        return False


def parse_float(value):
    """Float or None for a CSV cell (blank / unparseable -> None)."""
    if value is None:
        return None
    s = str(value).strip()
    if s == "":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_bool(value):
    """True/False/None. Handles real bools and any-case 'TRUE'/'FALSE' strings."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s == "":
        return None
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no"):
        return False
    return None


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# --- group construction ------------------------------------------------------
def compute_gap_and_extent(audit_row):
    """Return (gap_mm, kidney_extent_mm); either may be None when undefined."""
    lung_z_mins = [parse_float(audit_row.get(f"{k}_z_min_mm"))
                   for k in ("lung_left", "lung_right")]
    lung_z_mins = [v for v in lung_z_mins if v is not None]
    kidney_z_mins = [parse_float(audit_row.get(f"{k}_z_min_mm"))
                     for k in ("kidney_left", "kidney_right")]
    kidney_z_mins = [v for v in kidney_z_mins if v is not None]
    gap_mm = (min(lung_z_mins) - min(kidney_z_mins)
              if lung_z_mins and kidney_z_mins else None)
    extents = []
    for k in ("kidney_left", "kidney_right"):
        zmin = parse_float(audit_row.get(f"{k}_z_min_mm"))
        zmax = parse_float(audit_row.get(f"{k}_z_max_mm"))
        if zmin is not None and zmax is not None:
            extents.append(zmax - zmin)
    kidney_extent_mm = max(extents) if extents else None
    return gap_mm, kidney_extent_mm


def build_groups(audit_rows, scored_rows, id_lo=ID_LO, id_hi=ID_HI):
    """Return (p set, c set, s list of (case_id, organ)).

    ``p`` and ``c`` are sets of case ids (mutually exclusive by the gap
    threshold). ``s`` is one entry per qualifying (case, organ) row.
    """
    p, c = set(), set()
    for row in audit_rows:
        cid = row.get("case_id")
        if cid is None or not in_range(cid, id_lo, id_hi):
            continue
        gap_mm, kidney_extent_mm = compute_gap_and_extent(row)
        if (gap_mm is not None and gap_mm <= 20
                and kidney_extent_mm is not None and kidney_extent_mm >= 60):
            p.add(cid)
        elif gap_mm is not None and gap_mm > 100:
            c.add(cid)
    s = []
    seen = set()
    for row in scored_rows:
        cid = row.get("case_id")
        organ = row.get("organ")
        if cid is None or organ is None or not in_range(cid, id_lo, id_hi):
            continue
        vol = parse_float(row.get("volume_ml"))
        if vol is None or not (0 < vol < 50):
            continue
        if (row.get("stage0_status") or "").strip() != "provisional_ok":
            continue
        # both z-edge flags must be false; missing/unparseable does not qualify.
        if parse_bool(row.get("touches_scan_edge_z_min")) is not False:
            continue
        if parse_bool(row.get("touches_scan_edge_z_max")) is not False:
            continue
        key = (cid, organ)
        if key in seen:
            continue
        seen.add(key)
        s.append(key)
    return p, c, s


# --- sampling ----------------------------------------------------------------
def draw_sample(p, c, s, seed=SEED, n_p=N_P, n_c=N_C, n_s=N_S):
    """Draw a reproducible blinded sample.

    Returns a list of entry dicts (blind_id, case_id, organ, group) sorted by
    blind_id. No case id is chosen twice: P and C are disjoint by definition,
    and S rows whose case was already picked for P or C are excluded, with at
    most one organ kept per S case.
    """
    rng = random.Random(seed)
    chosen_p = rng.sample(sorted(p), min(n_p, len(p)))
    chosen_c = rng.sample(sorted(c), min(n_c, len(c)))
    chosen_cases = set(chosen_p) | set(chosen_c)
    # one organ per case, exclude cases already chosen for P or C
    s_by_case = {}
    for cid, organ in sorted(s):
        if cid in chosen_cases:
            continue
        s_by_case.setdefault(cid, organ)
    s_pool = sorted(s_by_case.items())
    chosen_s = rng.sample(s_pool, min(n_s, len(s_pool)))

    entries = ([{"blind_id": None, "case_id": cid, "organ": "", "group": "P"}
                for cid in chosen_p]
               + [{"blind_id": None, "case_id": cid, "organ": "", "group": "C"}
                  for cid in chosen_c]
               + [{"blind_id": None, "case_id": cid, "organ": organ, "group": "S"}
                  for cid, organ in chosen_s])
    blind_ids = [f"B{i:03d}" for i in range(1, len(entries) + 1)]
    rng.shuffle(blind_ids)
    for entry, bid in zip(entries, blind_ids):
        entry["blind_id"] = bid
    entries.sort(key=lambda e: e["blind_id"])
    return entries


# --- writers -----------------------------------------------------------------
def write_key(entries, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=KEY_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for e in sorted(entries, key=lambda x: x["blind_id"]):
            writer.writerow(e)


def write_blind(entries, path):
    """Write the reviewer-facing file: blind id + blank review columns only."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["blind_id"] + REVIEW_COLUMNS
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for e in sorted(entries, key=lambda x: x["blind_id"]):
            row = {"blind_id": e["blind_id"]}
            row.update({col: "" for col in REVIEW_COLUMNS})
            writer.writerow(row)


# --- entry point -------------------------------------------------------------
def main():
    audit = read_rows(LUNG_AUDIT_CSV)
    scored = read_rows(SCORED_CSV)
    p, c, s = build_groups(audit, scored)
    s_organs = Counter(organ for _, organ in s)

    print(f"Group sizes for cases {ID_LO}-{ID_HI}:")
    print(f"  P (pile-up): {len(p)}  (expected ~{EXPECTED['P']})")
    print(f"  C (control): {len(c)}  (expected ~{EXPECTED['C']})")
    print(f"  S (small):   {len(s)} rows across "
          f"{len(set(cid for cid, _ in s))} cases  "
          f"(expected ~{EXPECTED['S']} all stomach)")
    print(f"  S organ breakdown: {dict(s_organs)}")
    for label, expected, got in (("P", EXPECTED["P"], len(p)),
                                ("C", EXPECTED["C"], len(c)),
                                ("S", EXPECTED["S"], len(s))):
        if got != expected:
            print(f"  NOTE: {label} differs from expected ({got} vs {expected})")

    entries = draw_sample(p, c, s)
    write_key(entries, OUT_DIR / "sample_KEY.csv")
    write_blind(entries, OUT_DIR / "sample_blind.csv")

    sel_organs = Counter(e["organ"] for e in entries if e["group"] == "S")
    print(f"Wrote {len(entries)} blinded entries to {OUT_DIR}")
    print(f"  Selected: P={sum(e['group']=='P' for e in entries)}, "
          f"C={sum(e['group']=='C' for e in entries)}, "
          f"S={sum(e['group']=='S' for e in entries)}")
    print(f"  Selected S organs: {dict(sel_organs)}")


if __name__ == "__main__":
    main()
