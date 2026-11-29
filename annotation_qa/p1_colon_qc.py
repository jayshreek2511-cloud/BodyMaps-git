"""Colon-specific descriptive QC; no rule assumes fewer/larger components are correct."""
from __future__ import annotations
import numpy as np
from scipy import ndimage
from p1_qc_common import CONNECTIVITY_26, describe_mask, overlap_by_label

COLON_NEIGHBORS = {
    4: "bladder", 8: "duodenum", 12: "kidney_left", 13: "kidney_right",
    14: "liver", 15: "lung_left", 16: "lung_right",
    17: "pancreas", 25: "stomach",
}


def evaluate_colon(mask, spacing, affine, combined):
    binary = np.asarray(mask) > 0
    stats = describe_mask(binary, spacing, affine)
    labels = np.asarray(combined)
    if labels.shape != binary.shape:
        raise ValueError("colon mask and combined labels must share a grid")
    overlaps = overlap_by_label(binary, labels, 6)
    stats["neighbor_overlap_by_label"] = overlaps
    stats["neighbor_overlap_named"] = {
        COLON_NEIGHBORS[k]: overlaps[k] for k in COLON_NEIGHBORS if k in overlaps
    }

    axial_counts = binary.sum(axis=(0, 1)).astype(np.int64)
    occupied = np.flatnonzero(axial_counts)
    if len(occupied) > 1:
        consecutive = int(np.count_nonzero(np.diff(occupied) == 1))
        possible = int(len(occupied) - 1)
        adjacency = float(consecutive / possible)
    else:
        consecutive, possible, adjacency = 0, 0, 0.0

    component_labels, n = ndimage.label(binary, structure=CONNECTIVITY_26)
    components = []
    for component_id in range(1, n + 1):
        coords = np.where(component_labels == component_id)
        center_ijk = np.array([float(c.mean()) for c in coords])
        center_ras = (np.r_[center_ijk, 1.0] @ np.asarray(affine, dtype=float).T)[:3]
        components.append({
            "component_id": int(component_id), "voxels": int(len(coords[0])),
            "centroid_ijk": center_ijk.tolist(), "centroid_ras_mm": center_ras.tolist(),
            "z_min_index": int(coords[2].min()), "z_max_index": int(coords[2].max()),
        })
    stats["occupied_axial_indices"] = occupied.astype(int).tolist()
    stats["adjacent_occupied_axial_pairs"] = consecutive
    stats["possible_adjacent_occupied_axial_pairs"] = possible
    stats["occupied_slice_adjacency_fraction"] = adjacency
    stats["component_descriptors"] = components
    stats["interpretation"] = "descriptive continuity only; no assumption that fewer/larger components are better"
    return stats
