"""Shared descriptive QC for P1 candidate masks; no new anatomical cutoffs."""
from __future__ import annotations
import numpy as np
from scipy import ndimage

CONNECTIVITY_26 = ndimage.generate_binary_structure(3, 3)
CONNECTIVITY_6 = ndimage.generate_binary_structure(3, 1)


def validate_inputs(mask, spacing, affine, combined=None):
    source = np.asarray(mask)
    if source.ndim != 3:
        raise ValueError(f"mask must be 3D, got {source.shape}")
    if not np.isfinite(source).all():
        raise ValueError("mask contains non-finite values")
    spacing = tuple(float(x) for x in spacing)
    affine = np.asarray(affine, dtype=float)
    if len(spacing) != 3 or any(not np.isfinite(x) or x <= 0 for x in spacing):
        raise ValueError("spacing must contain three positive finite values")
    if affine.shape != (4, 4) or not np.isfinite(affine).all():
        raise ValueError("affine must be a finite 4x4 matrix")
    if combined is not None:
        combined = np.asarray(combined)
        if combined.ndim != 3 or combined.shape != source.shape:
            raise ValueError("combined labels and mask must share a 3D grid")
        if not np.isfinite(combined).all() or not np.equal(combined, np.rint(combined)).all():
            raise ValueError("combined labelmap must contain finite integer labels")
    return source > 0, spacing, affine, combined


def _world(affine, ijk):
    points = np.asarray(ijk, dtype=float)
    return (np.c_[points, np.ones(len(points))] @ affine.T)[:, :3]


def describe_mask(mask, spacing, affine):
    """Summarize a mask on an already validated RAS voxel grid."""
    binary, spacing, affine, _ = validate_inputs(mask, spacing, affine)
    voxels = int(binary.sum())
    result = {
        "voxels": voxels, "volume_ml": voxels * float(np.prod(spacing)) / 1000.0,
        "voxel_volume_ml": float(np.prod(spacing)) / 1000.0,
        "spacing_mm": list(spacing), "shape_xyz": list(binary.shape), "empty": voxels == 0,
        "n_components_26": 0, "component_sizes_vox": [],
        "centroid_ijk": [], "centroid_ras_mm": [],
        "bbox_min_ijk": [], "bbox_max_ijk": [], "bbox_size_mm": [],
        "bbox_min_ras_mm": [], "bbox_max_ras_mm": [],
        "occupied_axial_slices": 0, "axial_slice_count": int(binary.shape[2]),
        "axial_occupancy_fraction": 0.0, "longest_empty_axial_run": int(binary.shape[2]),
        "surface_voxels_6_boundary": 0, "surface_voxel_fraction": 0.0,
        "touches_x_min": False, "touches_x_max": False,
        "touches_y_min": False, "touches_y_max": False,
        "touches_z_min": False, "touches_z_max": False,
    }
    if not voxels:
        return result

    coords = np.where(binary)
    lo = np.array([int(c.min()) for c in coords])
    hi = np.array([int(c.max()) for c in coords])
    center = np.array([float(c.mean()) for c in coords])
    labels, n_components = ndimage.label(binary, structure=CONNECTIVITY_26)
    sizes = np.bincount(labels.ravel())[1:]
    world_corners = _world(affine, np.array([
        [x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])
    ]))
    world_center = _world(affine, center.reshape(1, 3))[0]
    boundary = binary & ~ndimage.binary_erosion(binary, structure=CONNECTIVITY_6, border_value=0)
    axial_counts = binary.sum(axis=(0, 1))
    occupied = np.flatnonzero(axial_counts)
    longest_gap = int(np.max(np.diff(occupied) - 1)) if len(occupied) > 1 else 0
    result.update({
        "n_components_26": int(n_components),
        "component_sizes_vox": sorted((int(x) for x in sizes), reverse=True),
        "centroid_ijk": center.tolist(), "centroid_ras_mm": world_center.tolist(),
        "bbox_min_ijk": lo.tolist(), "bbox_max_ijk": hi.tolist(),
        "bbox_size_mm": ((hi - lo + 1) * np.asarray(spacing)).tolist(),
        "bbox_min_ras_mm": world_corners.min(axis=0).tolist(),
        "bbox_max_ras_mm": world_corners.max(axis=0).tolist(),
        "occupied_axial_slices": int(len(occupied)),
        "axial_occupancy_fraction": float(len(occupied) / binary.shape[2]),
        "longest_empty_axial_run": longest_gap,
        "surface_voxels_6_boundary": int(boundary.sum()),
        "surface_voxel_fraction": float(boundary.sum() / voxels),
        "touches_x_min": bool(lo[0] == 0), "touches_x_max": bool(hi[0] == binary.shape[0] - 1),
        "touches_y_min": bool(lo[1] == 0), "touches_y_max": bool(hi[1] == binary.shape[1] - 1),
        "touches_z_min": bool(lo[2] == 0), "touches_z_max": bool(hi[2] == binary.shape[2] - 1),
    })
    return result


def overlap_by_label(mask, combined, own_label_id):
    binary = np.asarray(mask, dtype=bool)
    labels = np.asarray(combined)
    if binary.ndim != 3 or labels.shape != binary.shape:
        raise ValueError("mask and combined labels must share a 3D grid")
    values, counts = np.unique(labels[binary & (labels != 0) & (labels != int(own_label_id))], return_counts=True)
    result = {}
    total = int(binary.sum())
    for label_id, count in zip(values, counts):
        result[int(label_id)] = {
            "voxels": int(count),
            "fraction_of_mask": float(count / total) if total else 0.0,
        }
    return result


def overlap_spatial(mask, combined, own_label_id, affine):
    """Return voxel and physical extents for each nonzero non-target label overlap."""
    binary = np.asarray(mask, dtype=bool)
    labels = np.asarray(combined)
    if binary.ndim != 3 or labels.shape != binary.shape:
        raise ValueError("mask and combined labels must share a 3D grid")
    affine = np.asarray(affine, dtype=float)
    result = []
    ids = np.unique(labels[binary & (labels != 0) & (labels != int(own_label_id))])
    for label_id in ids:
        region = binary & (labels == label_id)
        coords = np.where(region)
        lo = np.array([int(c.min()) for c in coords])
        hi = np.array([int(c.max()) for c in coords])
        center = np.array([float(c.mean()) for c in coords])
        ras = _world(affine, center.reshape(1, 3))[0]
        result.append({
            "label_id": int(label_id), "voxels": int(region.sum()),
            "fraction_of_candidate": float(region.sum() / binary.sum()) if binary.any() else 0.0,
            "bbox_min_ijk": lo.tolist(), "bbox_max_ijk": hi.tolist(),
            "centroid_ras_mm": ras.tolist(),
        })
    return result


def body_bbox_center_ras(combined):
    labels = np.asarray(combined)
    if labels.ndim != 3:
        raise ValueError("combined labels must be 3D")
    occupied = labels != 0
    if not occupied.any():
        return None
    bounds = []
    for axis in range(3):
        projection = np.any(occupied, axis=tuple(j for j in range(3) if j != axis))
        positions = np.flatnonzero(projection)
        bounds.append((int(positions[0]), int(positions[-1])))
    return np.array([b[0] for b in bounds], dtype=float), np.array([b[1] for b in bounds], dtype=float)
