"""Stomach-specific descriptive QC; coordinates are RAS mm on the supplied grid."""
from __future__ import annotations
import numpy as np
from p1_qc_common import body_bbox_center_ras, describe_mask, overlap_by_label

STOMACH_NEIGHBORS = {
    6: "colon", 12: "kidney_left", 13: "kidney_right",
    14: "liver", 15: "lung_left", 16: "lung_right",
    17: "pancreas", 24: "spleen",
}


def evaluate_stomach(mask, spacing, affine, combined):
    stats = describe_mask(mask, spacing, affine)
    labels = np.asarray(combined)
    if labels.shape != np.asarray(mask).shape:
        raise ValueError("stomach mask and combined labels must share a grid")
    overlaps = overlap_by_label(mask, labels, 25)
    stats["neighbor_overlap_by_label"] = overlaps
    stats["neighbor_overlap_named"] = {
        STOMACH_NEIGHBORS[k]: overlaps[k] for k in STOMACH_NEIGHBORS if k in overlaps
    }
    bounds = body_bbox_center_ras(labels)
    if bounds is None or stats["empty"]:
        stats["body_bbox_center_ras_mm"] = []
        stats["centroid_offset_from_body_center_mm"] = []
        stats["body_relative_centroid_0_to_1"] = []
    else:
        lo, hi = bounds
        center_ijk = (lo + hi) / 2.0
        world_center = (np.r_[center_ijk, 1.0] @ np.asarray(affine, dtype=float).T)[:3]
        organ_center = np.asarray(stats["centroid_ras_mm"], dtype=float)
        stats["body_bbox_center_ras_mm"] = world_center.tolist()
        stats["centroid_offset_from_body_center_mm"] = (organ_center - world_center).tolist()
        stats["body_relative_centroid_0_to_1"] = (
            (np.asarray(stats["centroid_ijk"]) - lo) / np.maximum(hi - lo, 1.0)
        ).tolist()
    stats["interpretation"] = "descriptive position only; no rigid anatomical side/location rule"
    return stats
