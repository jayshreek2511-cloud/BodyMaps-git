"""Local, read-only visualization of the v18 and v21 experiment exports."""
import hashlib
import ipaddress
import json
import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import nibabel as nib
import numpy as np
from flask import Blueprint, abort, jsonify, request, send_file, url_for

from api.utils import get_case_nifti_paths
from constants import Constants
from services import p1_demo_candidates as legacy
from services.mesh_generation import _build_organ_mesh, compute_global_center, mesh_to_glb_bytes

codex_agent = Blueprint("codex_agent", __name__)
CASES = {
    "05444": ("P1", "stomach", "nnInteractive correction"),
    "02532": ("P1", "colon", "Unchanged DartSeg"),
    "03091": ("P1", "colon", "Unchanged DartSeg"),
    "00950": ("P1", "stomach", "Unchanged DartSeg"),
    "01826": ("P2", "stomach", "Component cleanup"),
    "08534": ("P2", "colon", "nnInteractive correction"),
    "03360": ("P3", "stomach", "Component cleanup"),
    "07350": ("P3", "colon", "Unchanged DartSeg"),
    "02628": ("P4", "stomach", "Unchanged DartSeg"),
    "04170": ("P4", "colon", "Unchanged DartSeg"),
}
V21_CASES = {
    "04155": ("P1", "stomach", "Unchanged DartSeg"),
    "05279": ("P1", "colon", "Unchanged DartSeg"),
    "03911": ("P2", "stomach", "Retained ROI-constrained nnInteractive"),
    "02974": ("P2", "colon", "Unchanged DartSeg"),
    "01937": ("P3", "colon", "Unchanged DartSeg"),
}
V21_STAGES = {"original": "original", "candidate": "initial", "codex": "retained",
              "nninteractive": "unrestricted", "constrained": "constrained"}


@lru_cache(maxsize=96)
def fingerprint(key):
    with Path(key[0]).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def v21_masks(folder, case_id, organ):
    qc = json.loads((folder / "qc_metrics.json").read_text(encoding="utf-8"))
    if (qc["case_id"], qc["organ"], qc["status"]) != (case_id, organ, "REVIEW_REQUIRED"):
        raise ValueError("v21 QC identity does not match the requested case")
    masks = {}
    for kind, stage in V21_STAGES.items():
        if stage not in qc["sources"]:
            continue
        export = qc["sources"][stage]
        name = export["export"]
        if Path(name).name != name or not name.endswith(".nii.gz"):
            raise ValueError("Invalid v21 export name")
        path = folder / name
        if fingerprint(file_key(path)) != export["sha256"]:
            raise ValueError(f"v21 export checksum mismatch: {name}")
        masks[kind] = path
    if {"original", "candidate", "codex"} - masks.keys() or (("nninteractive" in masks) != ("constrained" in masks)):
        raise ValueError("Incomplete v21 export provenance")
    if "constrained" in masks:
        masks["roi"] = folder / "editable_roi.nii.gz"
        delta = qc["stages"]["constrained"]
        for kind in ("added", "removed"):
            if delta[kind]:
                masks[kind] = masks["constrained"]
    return masks, qc


@codex_agent.before_request
def require_local_request():
    try:
        local = ipaddress.ip_address(request.remote_addr or "").is_loopback
    except ValueError:
        local = False
    if not local or request.headers.get("X-Forwarded-For"):
        abort(403)


def assets(case_id, organ):
    short = case_id.removeprefix("PanTS_").lstrip("0").zfill(5)
    phase, expected, method = V21_CASES.get(short) or CASES.get(short, (None, None, None))
    if expected != organ:
        abort(404)
    case_id = "PanTS_" + short.zfill(8)
    viewer = get_case_nifti_paths(case_id)
    if short in V21_CASES:
        root = Path(os.environ.get("CODEX_AGENT_V21_RESULTS_ROOT", r"D:\PanTS_P1_AutoCorrections_v21_ExpandedFiveCasePilot"))
        folder = root / f"{case_id}_{organ}_REVIEW_REQUIRED"
        try:
            masks, _ = v21_masks(folder, case_id, organ)
        except (OSError, KeyError, ValueError) as error:
            abort(409, description=str(error))
        return case_id, phase, method, folder, viewer, masks
    root = Path(os.environ.get("CODEX_AGENT_RESULTS_ROOT", r"D:\PanTS_P1_AutoCorrections_v18_ControlValidation"))
    folder = root / f"{phase}_REVIEW_REQUIRED" / f"{case_id}_{organ}_REVIEW_REQUIRED"
    final = "final_v18_REVIEW_REQUIRED.nii.gz" if phase == "P1" else "final_REVIEW_REQUIRED.nii.gz"
    annotation = folder / "original_pants_annotation.nii.gz"
    if phase == "P4":
        annotation = Path(viewer["mask"]).parent / "segmentations" / f"{organ}.nii.gz"
    masks = {
        "original": annotation,
        "candidate": folder / "initial_dartseg.nii.gz",
        "codex": folder / final,
    }
    historical = folder / "v16_nninteractive_prediction.nii.gz"
    if historical.is_file():
        masks["nninteractive"] = historical
    return case_id, phase, method, folder, viewer, masks


def canonical(path):
    return nib.as_closest_canonical(nib.load(str(path)))


def aligned(path, anchor):
    image = canonical(path)
    if len(image.shape) != 3 or image.shape != anchor.shape or not np.allclose(image.affine, anchor.affine, atol=1e-4, rtol=0):
        raise ValueError(f"{path.name} does not match the viewer CT grid by lossless reorientation")
    return image


def file_key(path):
    path = Path(path)
    stat = path.stat()
    return str(path), stat.st_mtime_ns, stat.st_size


def display_array(key, anchor, difference=None, initial_key=None):
    image = aligned(Path(key[0]), anchor)
    binary = np.asarray(image.dataobj) > 0
    if difference:
        seed = np.asarray(aligned(Path(initial_key[0]), anchor).dataobj) > 0
        binary = binary & ~seed if difference == "added" else seed & ~binary
    return binary, image.affine


@lru_cache(maxsize=96)
def mask_metrics(key, reference_key, anchor_key, difference=None, initial_key=None):
    anchor = canonical(anchor_key[0])
    mask, _ = display_array(key, anchor, difference, initial_key)
    reference = np.asarray(aligned(Path(reference_key[0]), anchor).dataobj) > 0
    count = int(np.count_nonzero(mask))
    denominator = count + int(np.count_nonzero(reference))
    focus = None
    if count:
        z = int(np.count_nonzero(mask, axis=(0, 1)).argmax())
        plane = np.argwhere(mask[:, :, z])
        x, y = plane[np.argmin(np.square(plane - plane.mean(axis=0)).sum(axis=1))]
        ras = nib.affines.apply_affine(anchor.affine, [x, y, z])
        focus = (ras * [-1, -1, 1]).tolist()
    return {
        "voxels": count,
        "volume_ml": count * float(abs(np.linalg.det(anchor.affine[:3, :3]))) / 1000,
        "dice": 2 * int(np.count_nonzero(mask & reference)) / denominator if denominator else None,
        "axial_edge": [int(np.count_nonzero(mask[:, :, i])) for i in (0, -1)],
        "focus_lps_mm": focus,
    }


@codex_agent.get("/codex-agent/<case_id>/<organ>/info")
def info(case_id, organ):
    case_id, phase, method, folder, viewer, masks = assets(case_id, organ)
    v21 = case_id[-5:] in V21_CASES
    try:
        anchor_key = file_key(viewer["image"])
        reference_key = file_key(masks["original"])
        qc = json.loads((folder / "qc_metrics.json").read_text(encoding="utf-8"))
        metrics = {}
        for kind, path in masks.items():
            difference = kind if kind in {"added", "removed"} else None
            metrics[kind] = dict(mask_metrics(file_key(path), reference_key, anchor_key, difference,
                                             file_key(masks["candidate"]) if difference else None))
            if v21 and kind in V21_STAGES:
                saved = qc["stages"][V21_STAGES[kind]]
                if saved["voxels"] != metrics[kind]["voxels"]:
                    raise ValueError(f"v21 QC voxel count mismatch: {kind}")
                metrics[kind].update(components_6=saved["components_6"], components_26=saved["components_26"],
                                     outside_roi=saved["outside_roi"])
            elif v21:
                metrics[kind]["dice"] = None
        final_qc = qc["stages"]["retained"] if v21 else qc.get("stages", {}).get("final", qc.get("final", {}))
        if final_qc.get("voxels") != metrics["codex"]["voxels"] or qc.get("status") != "REVIEW_REQUIRED":
            raise ValueError("Final export does not match the review QC record")
        final_digest = fingerprint(file_key(masks["codex"]))
    except (OSError, KeyError, ValueError, nib.filebasedimages.ImageFileError) as error:
        return jsonify(error=str(error)), 409
    urls = {kind: url_for(".mask", case_id=case_id, organ=organ, kind=kind) for kind in masks}
    meshes = {kind: url_for(".mesh", case_id=case_id, organ=organ, kind=kind) for kind in masks}
    coverage = qc.get("coverage")
    if not coverage and any(metrics[k]["axial_edge"][i] for k in ("original", "codex") for i in (0, 1)):
        coverage = "Target reaches an axial acquisition boundary. Anatomy beyond the scan is unavailable."
    return jsonify(
        case_id=case_id, organ=organ, viewer_segment_id=26 if organ == "stomach" else 6,
        published_label_id=25 if organ == "stomach" else 6, phase=phase, correction_method=method,
        qc_status="REVIEW_REQUIRED", coverage_warning=coverage, metrics=metrics,
        display_url=urls["candidate"], reference_display_url=urls["original"],
        codex_display_url=urls["codex"], nninteractive_display_url=urls.get("nninteractive"),
        candidate_mesh_url=meshes["candidate"], reference_mesh_url=meshes["original"],
        codex_mesh_url=meshes["codex"], nninteractive_mesh_url=meshes.get("nninteractive"),
        original_voxels=metrics["original"]["voxels"], candidate_voxels=metrics["candidate"]["voxels"],
        original_volume_ml=metrics["original"]["volume_ml"], candidate_volume_ml=metrics["candidate"]["volume_ml"],
        dice_agreement=metrics["candidate"]["dice"], conflict_voxels=0, conflict_label_counts={},
        provenance_sha256=final_digest, final_filename=masks["codex"].name,
        experiment_version=21 if v21 else 18,
        experiment_outcome=qc.get("outcome") if v21 else None,
        experiment_decision=qc.get("decision") if v21 else None,
        extra_layers={kind: {"display_url": urls[kind], "mesh_url": meshes[kind]} for kind in
                      ("constrained", "roi", "added", "removed") if kind in masks},
        geometry_status="All available masks match the full-resolution viewer CT grid by lossless reorientation.",
    )


@codex_agent.get("/codex-agent/<case_id>/<organ>/<kind>.nii")
def mask(case_id, organ, kind):
    _, _, _, _, viewer, masks = assets(case_id, organ)
    if kind not in masks:
        abort(404)
    try:
        difference = kind if kind in {"added", "removed"} else None
        binary, affine = display_array(file_key(masks[kind]), canonical(viewer["image"]), difference,
                                       file_key(masks["candidate"]) if difference else None)
        payload = nib.Nifti1Image(binary.astype(np.uint8), affine).to_bytes()
    except (OSError, ValueError, nib.filebasedimages.ImageFileError) as error:
        return jsonify(error=str(error)), 409
    return send_file(BytesIO(payload), mimetype="application/octet-stream", download_name=f"{kind}.nii", max_age=0)


@lru_cache(maxsize=32)
def build_mesh(key, anchor_key, combined_key, difference=None, initial_key=None):
    anchor = canonical(anchor_key[0])
    binary, affine = display_array(key, anchor, difference, initial_key)
    combined = nib.load(combined_key[0])
    center = compute_global_center(np.asarray(combined.dataobj), combined.affine)
    surface = _build_organ_mesh(binary.astype(np.uint8), affine, 1, center)
    return mesh_to_glb_bytes(surface) if surface is not None else None


@codex_agent.get("/codex-agent/<case_id>/<organ>/mesh/<kind>.glb")
def mesh(case_id, organ, kind):
    _, _, _, _, viewer, masks = assets(case_id, organ)
    if kind not in masks:
        abort(404)
    try:
        difference = kind if kind in {"added", "removed"} else None
        payload = build_mesh(file_key(masks[kind]), file_key(viewer["image"]), file_key(viewer["mask"]), difference,
                             file_key(masks["candidate"]) if difference else None)
    except (OSError, ValueError, nib.filebasedimages.ImageFileError) as error:
        return jsonify(error=str(error)), 409
    if payload is None:
        abort(404)
    return send_file(BytesIO(payload), mimetype="model/gltf-binary", download_name=f"{kind}.glb", max_age=0)


@codex_agent.get("/p1-demo/<case_id>/<organ>/<asset>")
@codex_agent.get("/p1-demo/<case_id>/<organ>/mesh/<asset>")
def legacy_asset(case_id, organ, asset):
    try:
        item = legacy.resolve_assets(case_id, organ, Constants.PANTS_PATH)
        base = f"{request.path.split('/p1-demo/', 1)[0]}/p1-demo/{case_id}/{organ}"
        if asset == "info":
            return jsonify(legacy.candidate_info(item, display_url=f"{base}/display.nii", mesh_base_url=f"{base}/mesh"))
        if asset in {"display.nii", "reference.nii"}:
            reader = legacy.display_nifti_bytes if asset == "display.nii" else legacy.reference_display_nifti_bytes
            return send_file(BytesIO(reader(item)), mimetype="application/octet-stream", download_name=asset)
        if asset in {"candidate.glb", "conflicts.glb", "reference.glb"}:
            path = legacy.get_or_build_mesh(item, asset.removesuffix(".glb"))
            if path:
                return send_file(path, mimetype="model/gltf-binary")
    except legacy.DemoCandidateError as error:
        return jsonify(error=str(error)), 404
    abort(404)
