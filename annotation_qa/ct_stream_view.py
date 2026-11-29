"""Build a local PanTS dataset root for the website and a QA CT copy.

Streams every PanTSMini CT archive (reusing the streaming helpers in
``ct_stream_all``) into ``D:\\PanTS_view\\image_only\\<case>\\ct.nii.gz``,
hard-links labels from ``D:\\PanTS_data\\labels`` into
``D:\\PanTS_view\\mask_only\\<case>\\...``, hard-links the same CT files into
``D:\\PanTS_data\\ct_all\\<case>\\ct.nii.gz`` for the QA pipeline, and writes
``inventory.csv`` and ``header_check.csv``.

Design rules (this script never edits or moves source data):
  * Archives are streamed with tarfile ``r|gz`` over an HTTP read and never saved.
  * A CT is written to a ``.part`` name and renamed only once its byte size
    equals the tar member size; already-complete files are skipped.
  * If a verified CT already exists under a configured CT root with the same
    size as the archive member, it is hard-linked (reused) instead of extracted.
  * Only NTFS hard links are used for labels and the QA copy (same drive D:);
    ``D:\\PanTS_data\\labels`` is never written into.
  * The run stops if free space on D: drops below a threshold.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import sys
import tarfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

import nibabel as nib
import numpy as np

# Reuse the documented archive list and low-level streaming helpers. We import
# (not copy) so this module stays in sync with ct_stream_all.py.
from ct_stream_all import (
    SHARDS, archive_url, member_case_id, case_num, CountingReader,
    iter_tar_files, safe_error,
)

VIEW_ROOT = Path(r"D:\PanTS_view")
IMAGE_ONLY = VIEW_ROOT / "image_only"
MASK_ONLY = VIEW_ROOT / "mask_only"
LABELS_ROOT = Path(r"D:\PanTS_data\labels")
CT_ALL = Path(r"D:\PanTS_data\ct_all")
# CT roots searched for a reusable verified CT (size compared to the member).
CT_REUSE_ROOTS = [
    Path(r"D:\PanTS_data\dart_candidate_full_2068_v1\ct"),
    Path(r"D:\PanTS_data\ct_review"),
]
ENV_FILE = Path(r"C:\Users\PC-019\Desktop\BodyMaps-git\flask-server\.env")
EXPECTED_CASES = 9901
MIN_FREE_GB = 450
CHUNK = 1024 * 1024
CASE_RE = re.compile(r"^PanTS_(\d{8})$")
COMBINED = "combined_labels.nii.gz"
SEG_DIR = "segmentations"
# marker/log files live at the view root
MARKER_PREFIX = ".archive_done_"
LOG_PREFIX = "archive_log_"


# --------------------------------------------------------------------------- IO
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def free_gb(path: Path) -> float:
    return shutil.disk_usage(str(path)).free / 1e9


def _ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _part_path(target: Path) -> Path:
    return target.with_name(f".{target.stem}.part.{os.getpid()}.{time.time_ns()}")


def _hardlink(src: Path, dst: Path) -> bool:
    """Create dst as a hard link to src (same volume). Return True on success."""
    if dst.exists():
        try:
            if os.path.samefile(src, dst):
                return True
        except OSError:
            pass
        return False
    _ensure_dir(dst.parent)
    try:
        os.link(src, dst)
        return True
    except OSError:
        return False


def _existing_ct_size(case_id: str) -> int | None:
    """Bytes of an already-present CT for the case across reuse roots, else None."""
    for root in CT_REUSE_ROOTS:
        p = root / case_id / "ct.nii.gz"
        try:
            if p.is_file():
                return p.stat().st_size
        except OSError:
            continue
    return None


def _reuse_source(case_id: str, member_size: int) -> Path | None:
    """A verified CT in a reuse root whose size matches the archive member."""
    for root in CT_REUSE_ROOTS:
        p = root / case_id / "ct.nii.gz"
        try:
            if p.is_file() and p.stat().st_size == member_size:
                return p
        except OSError:
            continue
    return None


# --------------------------------------------------------------------- streaming
def _open_stream(shard_name: str, timeout: int):
    url = archive_url(_shard_obj(shard_name), "main")
    req = urllib.request.Request(
        url, headers={"User-Agent": "PanTS-view/1.0", "Accept-Encoding": "identity"})
    return urllib.request.urlopen(req, timeout=timeout)


def _shard_obj(shard_name: str):
    for s in SHARDS:
        if s.name == shard_name:
            return s
    raise ValueError(f"unknown archive {shard_name!r}")


def _log_line(log_path: Path, message: str) -> None:
    with log_path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(f"[{_now()}] {message}\n")


def stream_archive(shard_name: str, dest_root: Path = VIEW_ROOT,
                   timeout: int = 120, retries: int = 3, resume: bool = True,
                   progress_gb: float = 1.0, dry_run_bytes: int | None = None,
                   log_dir: Path | None = None) -> dict:
    """Stream one archive and extract every <case>/ct.nii.gz into image_only/.

    A CT is written to a .part file and renamed only when its size equals the
    tar member size; already-complete files are skipped. If a verified CT with
    the same size already exists in a reuse root, it is hard-linked instead.

    ``dry_run_bytes``: if set, stop after that many bytes are read and extract
    nothing (used for the 200 MB smoke test).

    Returns a summary dict (found, extracted, reused, skipped, failed, bytes_read,
    stopped, missing).
    """
    image_root = Path(dest_root) / "image_only"
    _ensure_dir(image_root)
    log_dir = log_dir or Path(dest_root)
    _ensure_dir(log_dir)
    log_path = log_dir / f"{LOG_PREFIX}{shard_name}.log"
    shard = _shard_obj(shard_name)
    wanted = {f"PanTS_{n:08d}" for n in range(shard.first, shard.last + 1)}
    result = {"archive": shard_name, "found": 0, "extracted": 0, "reused": 0,
              "skipped": 0, "failed": [], "bytes_read": 0, "minutes": 0.0,
              "stopped": None, "missing": []}
    start = time.monotonic()

    for attempt in range(1, retries + 1):
        response = counter = None
        try:
            response = _open_stream(shard_name, timeout)
            counter = CountingReader(response)
            next_progress = progress_gb * 1e9
            seen: set[str] = set()
            with tarfile.open(fileobj=counter, mode="r|gz") as tar:
                for member in tar:
                    if not member.isfile():
                        continue
                    cid = member_case_id(member.name)
                    if cid is None or cid not in wanted:
                        continue
                    result["found"] += 1
                    seen.add(cid)
                    target = image_root / cid / "ct.nii.gz"

                    # dry run: read the stream but extract nothing
                    if dry_run_bytes is not None:
                        if counter.bytes_read >= dry_run_bytes:
                            result["stopped"] = "dry_run_limit"
                            break
                        # drain this member without writing
                        ext = tar.extractfile(member)
                        if ext is not None:
                            while ext.read(CHUNK):
                                if counter.bytes_read >= dry_run_bytes:
                                    break
                        if counter.bytes_read >= dry_run_bytes:
                            result["stopped"] = "dry_run_limit"
                            break
                        continue

                    # free-space guard
                    if free_gb(Path(dest_root).anchor or "D:\\") < MIN_FREE_GB:
                        result["stopped"] = "low_disk_space"
                        _log_line(log_path, f"STOP low disk space < {MIN_FREE_GB} GB")
                        return _finalize(result, start, log_path)

                    # already complete (size matches member) -> skip
                    if target.is_file() and target.stat().st_size == member.size:
                        result["skipped"] += 1
                        continue

                    # reuse a verified CT of the same size from a reuse root
                    reuse = _reuse_source(cid, member.size)
                    if reuse is not None:
                        if _hardlink(reuse, target):
                            result["reused"] += 1
                            _log_line(log_path, f"reused {cid} <- {reuse}")
                            continue
                        # fall through to streaming if the link failed

                    # stream the member into a .part, rename on size match
                    ext = tar.extractfile(member)
                    if ext is None:
                        result["failed"].append(cid)
                        continue
                    part = _part_path(target)
                    _ensure_dir(target.parent)
                    try:
                        written = 0
                        with part.open("xb") as out:
                            while True:
                                b = ext.read(CHUNK)
                                if not b:
                                    break
                                out.write(b)
                                written += len(b)
                        if written != member.size:
                            raise ValueError(
                                f"short member {cid}: {written} != {member.size}")
                        os.replace(part, target)
                        result["extracted"] += 1
                    except Exception as exc:
                        try:
                            part.unlink(missing_ok=True)
                        except OSError:
                            pass
                        result["failed"].append(cid)
                        _log_line(log_path, f"failed {cid}: {safe_error(exc)}")
                    finally:
                        ext.close()

                    # progress line every `progress_gb` GB
                    if counter.bytes_read >= next_progress:
                        next_progress += progress_gb * 1e9
                        gb = counter.bytes_read / 1e9
                        mins = (time.monotonic() - start) / 60.0
                        print(f"  {shard_name}: {gb:.1f} GB read, {mins:.1f} min, "
                              f"{result['extracted'] + result['reused']} files",
                              flush=True)
                if dry_run_bytes is not None and result["stopped"] is None:
                    result["stopped"] = "dry_run_limit"
            result["bytes_read"] += counter.bytes_read if counter else 0
            if dry_run_bytes is None:
                missing = sorted(wanted - seen)
                result["missing"] = missing
                if missing:
                    _log_line(log_path, f"missing {len(missing)} members: {missing[:10]}")
                # marker file per completed archive
                if not result["failed"] and not missing:
                    (Path(dest_root) / f"{MARKER_PREFIX}{shard_name}").write_text(
                        _now() + "\n", encoding="utf-8")
            _log_line(log_path,
                      f"DONE found={result['found']} extracted={result['extracted']} "
                      f"reused={result['reused']} skipped={result['skipped']} "
                      f"failed={len(result['failed'])} bytes={result['bytes_read']}")
            result["minutes"] = (time.monotonic() - start) / 60.0
            return result
        except KeyboardInterrupt:
            if counter:
                result["bytes_read"] += counter.bytes_read
            result["stopped"] = "interrupted"
            _log_line(log_path, "interrupted")
            result["minutes"] = (time.monotonic() - start) / 60.0
            return result
        except Exception as exc:
            if counter:
                result["bytes_read"] += counter.bytes_read
            msg = safe_error(exc)
            _log_line(log_path, f"attempt {attempt}/{retries} failed: {msg}")
            if attempt < retries:
                time.sleep(min(30, 2 ** attempt))
            else:
                for cid in sorted(wanted - seen) if 'seen' in dir() else []:
                    if cid not in result["failed"]:
                        result["failed"].append(cid)
                result["stopped"] = "stream_failed"
                result["minutes"] = (time.monotonic() - start) / 60.0
                return result
        finally:
            if response:
                try:
                    response.close()
                except OSError:
                    pass
    result["minutes"] = (time.monotonic() - start) / 60.0
    return result


def _finalize(result: dict, start: float, log_path: Path) -> dict:
    result["minutes"] = (time.monotonic() - start) / 60.0
    _log_line(log_path, f"STOPPED reason={result['stopped']}")
    return result


# --------------------------------------------------------------------- mask_only
def make_mask_links(dest_root: Path = VIEW_ROOT,
                     labels_root: Path = LABELS_ROOT) -> dict:
    """Hard-link combined_labels.nii.gz and per-organ segmentations into
    mask_only/. Never writes into labels_root."""
    mask_root = Path(dest_root) / "mask_only"
    _ensure_dir(mask_root)
    linked = 0
    skipped = 0
    for case_dir in sorted(labels_root.iterdir()):
        if not case_dir.is_dir() or not CASE_RE.fullmatch(case_dir.name):
            continue
        combined_src = case_dir / COMBINED
        if not combined_src.is_file():
            skipped += 1
            continue
        combined_dst = mask_root / case_dir.name / COMBINED
        if _hardlink(combined_src, combined_dst):
            linked += 1
        else:
            skipped += 1
        seg_src = case_dir / SEG_DIR
        if seg_src.is_dir():
            seg_dst = mask_root / case_dir.name / SEG_DIR
            for organ_file in sorted(seg_src.glob("*.nii.gz")):
                _hardlink(organ_file, seg_dst / organ_file.name)
    return {"linked_cases": linked, "skipped": skipped}


# --------------------------------------------------------------------- ct_all
def make_ct_all_links(dest_root: Path = VIEW_ROOT,
                      ct_all: Path = CT_ALL) -> dict:
    """Hard-link D:\\PanTS_data\\ct_all\\<case>\\ct.nii.gz to the extracted CT,
    reusing a verified CT from a reuse root when the extracted one is missing."""
    image_root = Path(dest_root) / "image_only"
    _ensure_dir(ct_all)
    linked = 0
    reused = 0
    missing = []
    for case_dir in sorted(image_root.iterdir()):
        if not case_dir.is_dir() or not CASE_RE.fullmatch(case_dir.name):
            continue
        cid = case_dir.name
        src = case_dir / "ct.nii.gz"
        if not src.is_file():
            # fall back to a verified CT in a reuse root
            size = _existing_ct_size(cid)
            if size is not None:
                for root in CT_REUSE_ROOTS:
                    cand = root / cid / "ct.nii.gz"
                    if cand.is_file():
                        src = cand
                        break
            else:
                missing.append(cid)
                continue
        dst = ct_all / cid / "ct.nii.gz"
        if _hardlink(src, dst):
            if str(src).startswith(str(image_root)):
                linked += 1
            else:
                reused += 1
        else:
            missing.append(cid)
    return {"linked": linked, "reused": reused, "missing": missing}


# --------------------------------------------------------------------- inventory
def write_inventory(dest_root: Path = VIEW_ROOT,
                     labels_root: Path = LABELS_ROOT) -> dict:
    image_root = Path(dest_root) / "image_only"
    rows = []
    ct_present = labels_present = 0
    for n in range(1, EXPECTED_CASES + 1):
        cid = f"PanTS_{n:08d}"
        ct = image_root / cid / "ct.nii.gz"
        lab = labels_root / cid / COMBINED
        has_ct = ct.is_file()
        has_lab = lab.is_file()
        if has_ct:
            ct_present += 1
        if has_lab:
            labels_present += 1
        archive = _archive_for_case(n)
        rows.append({"case_id": cid, "ct_present": str(has_ct).lower(),
                      "labels_present": str(has_lab).lower(),
                      "bytes": ct.stat().st_size if has_ct else 0,
                      "archive": archive})
    out = Path(dest_root) / "inventory.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case_id", "ct_present", "labels_present",
                                          "bytes", "archive"])
        w.writeheader()
        w.writerows(rows)
    missing = [r["case_id"] for r in rows if r["ct_present"] != "true"]
    print(f"cases expected {EXPECTED_CASES}; CT present {ct_present}; "
          f"labels present {labels_present}; missing {len(missing)}")
    if missing:
        print("missing ids: " + ", ".join(missing[:20]) + (" ..." if len(missing) > 20 else ""))
    return {"expected": EXPECTED_CASES, "ct_present": ct_present,
            "labels_present": labels_present, "missing": missing}


def _archive_for_case(n: int) -> str:
    for s in SHARDS:
        if s.first <= n <= s.last:
            return s.name
    return ""


# ----------------------------------------------------------------- header check
def _ras_header(path: Path):
    img = nib.as_closest_canonical(nib.load(str(path)))
    return tuple(int(v) for v in img.shape[:3]), np.asarray(img.affine, dtype=float)


def write_header_check(dest_root: Path = VIEW_ROOT,
                        labels_root: Path = LABELS_ROOT,
                        atol: float = 1e-4) -> dict:
    image_root = Path(dest_root) / "image_only"
    rows = []
    mismatch = 0
    checked = 0
    for n in range(1, EXPECTED_CASES + 1):
        cid = f"PanTS_{n:08d}"
        ct = image_root / cid / "ct.nii.gz"
        lab = labels_root / cid / COMBINED
        if not ct.is_file() or not lab.is_file():
            rows.append({"case_id": cid, "ct_present": "false",
                         "labels_present": str(lab.is_file()).lower(),
                         "shape_match": "", "affine_match": "", "status": "missing"})
            continue
        checked += 1
        try:
            cs, ca = _ras_header(ct)
            ls, la = _ras_header(lab)
            shape_ok = cs == ls
            affine_ok = bool(np.allclose(ca, la, rtol=0, atol=atol))
            status = "match" if (shape_ok and affine_ok) else "mismatch"
            if status == "mismatch":
                mismatch += 1
            rows.append({"case_id": cid, "ct_present": "true",
                         "labels_present": "true",
                         "shape_match": str(shape_ok).lower(),
                         "affine_match": str(affine_ok).lower(),
                         "status": status})
        except Exception as exc:
            mismatch += 1
            rows.append({"case_id": cid, "ct_present": "true",
                         "labels_present": "true", "shape_match": "",
                         "affine_match": "", "status": f"error:{type(exc).__name__}"})
    out = Path(dest_root) / "header_check.csv"
    _ensure_dir(out.parent)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case_id", "ct_present", "labels_present",
                                          "shape_match", "affine_match", "status"])
        w.writeheader()
        w.writerows(rows)
    print(f"header_check: checked {checked}; mismatch {mismatch}")
    return {"checked": checked, "mismatch": mismatch}


# --------------------------------------------------------------------- .env
def env_is_ignored(env_file: Path = ENV_FILE) -> bool:
    """Read flask-server/.gitignore (no `git check-ignore`); report whether .env
    is listed as ignored."""
    gi = env_file.parent / ".gitignore"
    if not gi.is_file():
        return False
    for line in gi.read_text(encoding="utf-8", errors="ignore").splitlines():
        tok = line.strip()
        if tok in (".env", "/.env") or tok.endswith(".env") and tok.startswith(".env"):
            return True
        if tok == ".env":
            return True
    # simpler: any line equal to ".env"
    return any(line.strip() == ".env" for line in
               gi.read_text(encoding="utf-8", errors="ignore").splitlines())


def set_env_pants_path(env_file: Path = ENV_FILE,
                       value: str = str(VIEW_ROOT)) -> bool:
    """Set PANTS_PATH=<value> in flask-server/.env, changing only that line
    (added if missing). Returns True if the file was changed."""
    if not env_file.is_file():
        return False
    lines = env_file.read_text(encoding="utf-8").splitlines()
    out = []
    found = False
    for line in lines:
        if line.strip().startswith("PANTS_PATH="):
            out.append(f"PANTS_PATH={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"PANTS_PATH={value}")
    env_file.write_text("\n".join(out) + "\n", encoding="utf-8")
    return True


def print_env_var_names(env_file: Path = ENV_FILE) -> None:
    names = []
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if "=" in s and not s.startswith("#"):
                names.append(s.split("=", 1)[0])
    print("flask-server/.env variable names: " + ", ".join(names))


# --------------------------------------------------------------------- main
def build_parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--view-root", type=Path, default=VIEW_ROOT)
    p.add_argument("--archive", help="process only this archive name")
    p.add_argument("--resume", action="store_true",
                   help="skip archives whose marker file already exists")
    p.add_argument("--stream", action="store_true", help="run the CT streaming")
    p.add_argument("--masks", action="store_true", help="build mask_only hard links")
    p.add_argument("--ct-all", action="store_true", help="build ct_all hard links")
    p.add_argument("--inventory", action="store_true", help="write inventory.csv")
    p.add_argument("--header-check", action="store_true", help="write header_check.csv")
    p.add_argument("--set-env", action="store_true",
                   help="set PANTS_PATH in flask-server/.env if git-ignored")
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--retries", type=int, default=3)
    p.add_argument("--progress-gb", type=float, default=1.0)
    p.add_argument("--dry-run-bytes", type=int, default=None,
                   help="read this many bytes from one archive and extract nothing")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not any([args.stream, args.masks, args.ct_all, args.inventory,
                args.header_check, args.set_env, args.dry_run_bytes]):
        print("Nothing to do. Use --stream / --masks / --ct-all / --inventory "
              "/ --header-check / --set-env / --dry-run-bytes.")
        return 1

    if args.dry_run_bytes is not None:
        shard = args.archive or SHARDS[0].name
        r = stream_archive(shard, dest_root=args.view_root, timeout=args.timeout,
                           retries=args.retries, progress_gb=args.progress_gb,
                           dry_run_bytes=args.dry_run_bytes)
        print(f"DRY RUN {shard}: bytes_read={r['bytes_read']} "
              f"({r['bytes_read']/1e6:.1f} MB) minutes={r['minutes']:.2f} "
              f"stopped={r['stopped']} found={r['found']}")
        return 0

    if args.stream:
        targets = [args.archive] if args.archive else [s.name for s in SHARDS]
        for name in targets:
            if args.resume and (args.view_root / f"{MARKER_PREFIX}{name}").exists():
                print(f"SKIP {name}: marker present (--resume)")
                continue
            print(f"=== {name} ===")
            r = stream_archive(name, dest_root=args.view_root, timeout=args.timeout,
                                retries=args.retries, resume=args.resume,
                                progress_gb=args.progress_gb)
            print(f"{name}: found={r['found']} extracted={r['extracted']} "
                  f"reused={r['reused']} skipped={r['skipped']} failed={len(r['failed'])} "
                  f"missing={len(r['missing'])} bytes={r['bytes_read']} "
                  f"({r['bytes_read']/1e9:.2f} GB) minutes={r['minutes']:.1f} "
                  f"stopped={r['stopped']}")
            if r["stopped"] in ("low_disk_space", "interrupted"):
                print(f"STOPPING run: {r['stopped']}")
                break

    if args.masks:
        print("mask_only: " + json.dumps(make_mask_links(args.view_root)))
    if args.ct_all:
        print("ct_all: " + json.dumps(make_ct_all_links(args.view_root)))
    if args.inventory:
        write_inventory(args.view_root)
    if args.header_check:
        write_header_check(args.view_root)
    if args.set_env:
        if env_is_ignored():
            set_env_pants_path()
            print("Set PANTS_PATH in flask-server/.env")
            print_env_var_names()
        else:
            print("flask-server/.env is NOT git-ignored; leaving it untouched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
