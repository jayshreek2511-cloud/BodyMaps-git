"""Advanced CT analysis used by the viewer's interactive tools.

Two capabilities, both pure NumPy/SciPy/scikit-image so they're unit-testable
on synthetic volumes without any real dataset present:

1. Interactive segmentation (`region_grow`) — a seed-driven 3D region grow that
   backs the viewer's click-to-segment tool. It is deliberately model-agnostic:
   `segment_from_prompt` is the single seam where a promptable model (MedSAM2 /
   nnInteractive) would replace the classical grower, returning the same mask
   contract, so the frontend never changes.

2. Vessel curved-planar analysis (`analyze_vessel`) — skeletonizes a vessel's
   existing segmentation into a centerline, builds a straightened (stretched)
   reformat of the CT along it, and — for pancreatic staging — measures tumour
   contact around the vessel (max circumferential angle + longitudinal length),
   the numbers that drive resectability calls.

Coordinate conventions: NIfTI affines from nibabel map voxel(i,j,k)->world in
RAS+. The viewer (Cornerstone) works in LPS, so `lps_to_ijk` negates x/y before
applying the inverse affine.
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage


# --------------------------------------------------------------------------- #
# Coordinate helpers
# --------------------------------------------------------------------------- #

def lps_to_ijk(affine: np.ndarray, point_lps) -> tuple[int, int, int]:
    """Cornerstone world (LPS mm) -> nearest voxel index."""
    ras = np.array([-point_lps[0], -point_lps[1], point_lps[2], 1.0])
    ijk = np.linalg.inv(affine) @ ras
    return tuple(int(round(v)) for v in ijk[:3])


def _voxel_spacing(affine: np.ndarray) -> np.ndarray:
    return np.sqrt((affine[:3, :3] ** 2).sum(axis=0))


# --------------------------------------------------------------------------- #
# 1. Interactive segmentation
# --------------------------------------------------------------------------- #

def region_grow(
    ct: np.ndarray,
    seed_ijk: tuple[int, int, int],
    tolerance: float = 80.0,
    box_ijk: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None,
    max_voxels: int = 4_000_000,
) -> np.ndarray:
    """Grow a connected region of similar HU from `seed_ijk`.

    Returns a uint8 mask the same shape as `ct`. A HU band around the seed's
    intensity is connected-component labelled; the component containing the
    seed is kept (optionally restricted to a bounding box, and capped so a
    click on a huge uniform region can't blow up memory).
    """
    ct = np.asarray(ct)
    i, j, k = seed_ijk
    if not (0 <= i < ct.shape[0] and 0 <= j < ct.shape[1] and 0 <= k < ct.shape[2]):
        raise ValueError("seed is outside the volume")

    seed_hu = float(ct[i, j, k])
    band = (ct >= seed_hu - tolerance) & (ct <= seed_hu + tolerance)

    if box_ijk is not None:
        (lo, hi) = box_ijk
        mask_box = np.zeros_like(band)
        lo = [max(0, v) for v in lo]
        hi = [min(ct.shape[d], hi[d]) for d in range(3)]
        mask_box[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]] = True
        band &= mask_box

    labeled, _ = ndimage.label(band)
    seed_label = labeled[i, j, k]
    if seed_label == 0:
        return np.zeros_like(ct, dtype=np.uint8)

    mask = labeled == seed_label
    if int(mask.sum()) > max_voxels:
        # Too permissive a grow — shrink the band and retry once.
        band = (ct >= seed_hu - tolerance / 2) & (ct <= seed_hu + tolerance / 2)
        if box_ijk is not None:
            band &= mask_box
        labeled, _ = ndimage.label(band)
        seed_label = labeled[i, j, k]
        mask = labeled == seed_label if seed_label else np.zeros_like(band)
        if int(mask.sum()) > max_voxels:
            # Still over the cap after tightening — refuse rather than return
            # (and hole-fill) an oversized mask.
            raise ValueError(
                "Selection too large — click a more specific region or restrict it with a box."
            )

    # Fill interior holes so the proposal is a solid object.
    mask = ndimage.binary_fill_holes(mask)
    return mask.astype(np.uint8)
USE_NNINTERACTIVE = True


class SegmentError(Exception):
    """Raised by segment_from_prompt when nnInteractive fails with a known reason.

    `reason` is one of: server_unreachable, auth_failed, session_expired, empty_mask.
    The caller (interactive_segment route) maps each reason to a distinct HTTP status
    and JSON field so the frontend can show a targeted message.
    """
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


def segment_from_prompt(
    ct: np.ndarray,
    affine: np.ndarray,
    prompt: dict,
    case_key: str | None = None,
) -> tuple[np.ndarray, str]:
    """Model-agnostic entry point for the click-to-segment tool.

    `case_key` (e.g. "17:full") lets the nnInteractive path cache the
    uploaded volume across requests for the same case+resolution.

    Returns (mask, engine) where engine is "nninteractive" on success.

    Raises SegmentError with .reason in:
        server_unreachable, auth_failed, session_expired, empty_mask.
    Raises ValueError for bad prompt input (no point/box specified).
    """
    prompt_mode = prompt.get("prompt_mode", "box" if prompt.get("box_lps") else "point")
    if "point_ijk" in prompt:
        seed = tuple(int(v) for v in prompt["point_ijk"])
    elif "point_lps" in prompt:
        seed = lps_to_ijk(affine, prompt["point_lps"])
    else:
        raise ValueError("prompt needs point_ijk or point_lps")

    box_ijk = None
    if prompt.get("box_lps"):
        c0 = lps_to_ijk(affine, prompt["box_lps"][0])
        c1 = lps_to_ijk(affine, prompt["box_lps"][1])
        box_ijk = (
            tuple(min(a, b) for a, b in zip(c0, c1)),
            tuple(max(a, b) + 1 for a, b in zip(c0, c1)),
        )

    path_ijk = [lps_to_ijk(affine, point) for point in prompt.get("path_lps", [])]
    scribble_image = lasso_image = interaction_bbox = None
    if prompt_mode in ("scribble", "lasso"):
        if len(path_ijk) < 2:
            raise ValueError(f"{prompt_mode} prompt needs at least two path points")
        axis = {"sagittal": 0, "coronal": 1, "axial": 2}.get(prompt.get("pane"))
        if axis is None:
            raise ValueError("path prompt needs a valid pane")
        # The prompt is a 2D stroke/contour on exactly one viewing plane.
        slice_index = int(round(sum(point[axis] for point in path_ijk) / len(path_ijk)))
        shape = ct.shape
        mask = np.zeros(shape, dtype=np.uint8)
        path = [tuple(max(0, min(shape[d] - 1, int(point[d]))) for d in range(3)) for point in path_ijk]
        path = [tuple(slice_index if d == axis else point[d] for d in range(3)) for point in path]
        segments = list(zip(path, path[1:]))
        if prompt_mode == "lasso":
            segments.append((path[-1], path[0]))
        for start, end in segments:
            steps = max(abs(end[d] - start[d]) for d in range(3))
            for t in np.linspace(0, 1, max(steps, 1) + 1):
                voxel = tuple(int(round(start[d] + t * (end[d] - start[d]))) for d in range(3))
                mask[voxel] = 1
        if prompt_mode == "lasso":
            in_plane_axes = [d for d in range(3) if d != axis]
            polygon = [(point[in_plane_axes[0]], point[in_plane_axes[1]]) for point in path]
            cross_sum = cx_sum = cy_sum = 0.0
            for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
                cross = x0 * y1 - x1 * y0
                cross_sum += cross
                cx_sum += (x0 + x1) * cross
                cy_sum += (y0 + y1) * cross
            polygon_area = abs(cross_sum) / 2
            min_x, max_x = min(point[0] for point in polygon), max(point[0] for point in polygon)
            min_y, max_y = min(point[1] for point in polygon), max(point[1] for point in polygon)
            if abs(cross_sum) > 1e-9:
                centroid_x = cx_sum / (3 * cross_sum)
                centroid_y = cy_sum / (3 * cross_sum)
            else:
                centroid_x = sum(point[0] for point in polygon) / len(polygon)
                centroid_y = sum(point[1] for point in polygon) / len(polygon)

            def mark_nearest_centroid():
                mask.fill(0)
                voxel = [0, 0, 0]
                voxel[axis] = slice_index
                voxel[in_plane_axes[0]] = max(0, min(shape[in_plane_axes[0]] - 1, int(round(centroid_x))))
                voxel[in_plane_axes[1]] = max(0, min(shape[in_plane_axes[1]] - 1, int(round(centroid_y))))
                mask[tuple(voxel)] = 1

            if polygon_area < 1 and max_x - min_x <= 1 and max_y - min_y <= 1:
                mark_nearest_centroid()
            else:
                x_values = np.arange(min_x, max_x + 1)
                interior_voxels = 0
                for y in range(min_y, max_y + 1):
                    inside = np.zeros(x_values.shape, dtype=bool)
                    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
                        if (y0 > y) != (y1 > y):
                            crossing_x = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                            inside ^= x_values < crossing_x
                    for x in x_values[inside]:
                        voxel = [0, 0, 0]
                        voxel[axis] = slice_index
                        voxel[in_plane_axes[0]] = int(x)
                        voxel[in_plane_axes[1]] = y
                        mask[tuple(voxel)] = 1
                        interior_voxels += 1
                if interior_voxels == 0:
                    mark_nearest_centroid()
        bounds = []
        for d, size in enumerate(shape):
            if d == axis:
                bounds.append([slice_index, slice_index + 1])
            else:
                values = [point[d] for point in path]
                bounds.append([min(values), max(values) + 1])
        interaction_bbox = bounds
        mask = mask[tuple(slice(start, end) for start, end in bounds)]
        if prompt_mode == "scribble":
            scribble_image = mask
        else:
            lasso_image = mask

    # ── nnInteractive path ─────────────────────────────────────────────────
    # Import lazily so the module loads even when nninteractive-client is absent.
    try:
        from nnInteractive.inference.remote.remote_session import (
            SessionExpiredError,
            ServerAtCapacityError,
        )
        import httpx
    except ImportError as e:
        raise SegmentError("server_unreachable", f"nninteractive-client not installed: {e}")

    try:
        from services.nninteractive_predictor import predict
        mask = predict(
            ct,
            case_key or "unkeyed",
            point_ijk=seed if box_ijk is None and not path_ijk else None,
            box_ijk=box_ijk,
            scribble_image=scribble_image,
            lasso_image=lasso_image,
            interaction_bbox=interaction_bbox,
        )
    except SessionExpiredError as e:
        # predict() already retried once; if we land here the session is gone.
        raise SegmentError("session_expired", str(e))
    except ServerAtCapacityError as e:
        raise SegmentError("server_unreachable", str(e))
    except httpx.HTTPStatusError as e:
        status = e.response.status_code if e.response is not None else 0
        if status in (401, 403):
            raise SegmentError("auth_failed", f"HTTP {status} from nnInteractive server")
        # 5xx, 530 (Cloudflare tunnel dead), and other HTTP errors
        raise SegmentError("server_unreachable", f"HTTP {status} from nnInteractive server")
    except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError) as e:
        raise SegmentError("server_unreachable", type(e).__name__)
    except RuntimeError as e:
        # _get_session() raises RuntimeError when ping() fails
        raise SegmentError("server_unreachable", str(e))
    except Exception as e:
        # Catch-all for unexpected predictor errors — log and re-raise as unreachable
        # so the frontend always gets a structured reason rather than a bare 500.
        print(f"[segment_from_prompt] unexpected error: {type(e).__name__}: {e}")
        raise SegmentError("server_unreachable", type(e).__name__)

    if mask.sum() == 0:
        raise SegmentError("empty_mask", "nnInteractive returned an empty mask")

    return mask, "nninteractive"

def _browser_interaction(ct, affine, record):
    """Validate and normalize one newer-UI prompt into nnInteractive arguments."""
    import base64
    shape = tuple(int(v) for v in ct.shape)
    if len(shape) != 3 or any(v <= 0 for v in shape):
        raise ValueError("CT must be a non-empty 3D volume")
    interaction = {"is_positive": record.get("is_positive", True) is not False}
    if "box_lps" in record:
        corners = record["box_lps"]
        if not isinstance(corners, (list, tuple)) or len(corners) != 2:
            raise ValueError("box_lps must contain two corners")
        a, b = (lps_to_ijk(affine, corner) for corner in corners)
        lo = tuple(max(0, min(a[d], b[d])) for d in range(3))
        hi = tuple(min(shape[d], max(a[d], b[d]) + 1) for d in range(3))
        if any(hi[d] <= lo[d] for d in range(3)):
            raise ValueError("box prompt is outside the CT volume")
        interaction["box_ijk"] = (lo, hi)
        return interaction
    if "point_lps" in record:
        point = record["point_lps"]
        if not isinstance(point, (list, tuple)) or len(point) != 3 or not np.isfinite(point).all():
            raise ValueError("point_lps must contain three finite coordinates")
        point_ijk = lps_to_ijk(affine, point)
        if any(i < 0 or i >= shape[d] for d, i in enumerate(point_ijk)):
            raise ValueError("point prompt lies outside the CT volume")
        interaction["point_ijk"] = point_ijk
        return interaction
    if "point_ijk" in record:
        point = record["point_ijk"]
        if not isinstance(point, (list, tuple)) or len(point) != 3:
            raise ValueError("point_ijk must contain three indices")
        point = tuple(int(v) for v in point)
        if any(i < 0 or i >= shape[d] for d, i in enumerate(point)):
            raise ValueError("point prompt lies outside the CT volume")
        interaction["point_ijk"] = point
        return interaction

    kind = record.get("type")
    if kind not in ("lasso", "scribble"):
        if record.get("lasso_mask") is not None:
            kind = "lasso"
        elif record.get("scribble_mask") is not None:
            kind = "scribble"
        else:
            raise ValueError("prompt needs a point, box, lasso or scribble")
    field = "lasso_mask" if kind == "lasso" else "scribble_mask"
    bbox = record.get("lasso_bbox" if kind == "lasso" else "scribble_bbox") or record.get("interaction_bbox")
    encoded = record.get(field)
    if not isinstance(encoded, str) or len(encoded) > 90_000_000:
        raise ValueError("cropped prompt mask is missing or too large")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 3:
        raise ValueError("cropped prompt mask requires a three-axis bounding box")
    normalized = []
    for axis, pair in enumerate(bbox):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("prompt bounding box is invalid")
        start, end = pair
        if type(start) is not int or type(end) is not int or start < 0 or end <= start or end > shape[axis]:
            raise ValueError("prompt bounding box is outside the CT volume")
        normalized.append((start, end))
    crop_shape = tuple(end - start for start, end in normalized)
    if sum(size == 1 for size in crop_shape) != 1:
        raise ValueError("lasso and scribble masks must lie on one 2D slice")
    expected = int(np.prod(crop_shape))
    if expected > 64 * 1024 * 1024:
        raise ValueError("cropped prompt mask is too large")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError("cropped prompt mask is not valid base64") from exc
    if len(raw) != expected:
        raise ValueError("cropped prompt mask size does not match its bounding box")
    mask = np.frombuffer(raw, dtype=np.uint8).reshape(crop_shape, order="F").copy()
    if np.any(mask > 1):
        raise ValueError("cropped prompt mask must be binary")
    interaction["interaction_bbox"] = [[a, b] for a, b in normalized]
    interaction["lasso_image" if kind == "lasso" else "scribble_image"] = mask
    return interaction


def segment_from_browser_prompt(ct, affine, prompt, case_key=None):
    """New UI contract; uses the same remote nnInteractive predictor as legacy calls."""
    from services.nninteractive_predictor import predict, PromptSessionLost
    normalized = _browser_interaction(ct, affine, prompt)
    try:
        result = predict(
            ct, case_key or "unkeyed", **normalized,
            session_token=prompt.get("session_token"),
            segment_label=prompt.get("segment_label"),
            expect_session=bool(prompt.get("expect_session")),
            inject_baseline=bool(prompt.get("inject_baseline")),
            initial_seg=prompt.get("initial_seg"),
            action=prompt.get("action", "interact"),
        )
    except PromptSessionLost as exc:
        raise SegmentError("session_expired", str(exc)) from exc
    except ValueError:
        raise
    except Exception as exc:
        try:
            import httpx
            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code if exc.response is not None else 0
                if status in (401, 403):
                    raise SegmentError("auth_failed", f"HTTP {status} from nnInteractive server") from exc
                raise SegmentError("server_unreachable", f"HTTP {status} from nnInteractive server") from exc
            if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError)):
                raise SegmentError("server_unreachable", type(exc).__name__) from exc
        except ImportError:
            pass
        raise SegmentError("server_unreachable", type(exc).__name__) from exc
    if not np.any(result):
        raise SegmentError("empty_mask", "nnInteractive returned an empty mask")
    return result, "nninteractive"


def sync_browser_prompt_session(ct, affine, case_key, session_token, segment_label,
                                baseline, active_prompts):
    """Replay the frontend's active prompt ledger without a prediction per item."""
    from services.nninteractive_predictor import sync_prompt_session, PromptSessionLost
    if not isinstance(active_prompts, list) or len(active_prompts) > 1000:
        raise ValueError("active_prompts must be a list of at most 1000 items")
    if any(not isinstance(prompt, dict) for prompt in active_prompts):
        raise ValueError("each active prompt must be an object")
    normalized = [_browser_interaction(ct, affine, prompt) for prompt in active_prompts]
    try:
        return sync_prompt_session(ct, case_key, session_token, segment_label,
                                   baseline, normalized)
    except PromptSessionLost as exc:
        raise SegmentError("session_expired", str(exc)) from exc


# --------------------------------------------------------------------------- #
# 2. Vessel curved-planar analysis
# --------------------------------------------------------------------------- #

def vessel_centerline(mask: np.ndarray, n_bins: int = 200) -> np.ndarray:
    """Ordered centerline (N,3 voxel coords) from a binary vessel mask.

    Robust principal-axis binning: take the mask's dominant direction (PCA of
    the voxel coordinates), project every voxel onto it, then take the centroid
    of the voxels in each bin along that axis. This always yields an ordered
    centerline for a tubular structure regardless of thickness (unlike medial-
    axis skeletonization, which can erode a clean thick tube to nothing). It
    trades some accuracy on sharply curved vessels — acceptable for a v1; a
    curvature-following refinement is the natural next step.
    """
    coords = np.argwhere(mask > 0).astype(float)
    if len(coords) < 2:
        return coords.astype(int)

    center = coords.mean(axis=0)
    centered = coords - center
    # Principal axis = eigenvector of the largest covariance eigenvalue.
    cov = np.cov(centered.T)
    eigvals, eigvecs = np.linalg.eigh(cov)
    axis = eigvecs[:, np.argmax(eigvals)]

    t = centered @ axis  # scalar position along the axis
    order = np.argsort(t)
    t_sorted = t[order]
    coords_sorted = coords[order]

    # Bin along the axis; each bin's centroid is a centerline point.
    edges = np.linspace(t_sorted[0], t_sorted[-1], n_bins + 1)
    bin_idx = np.clip(np.digitize(t_sorted, edges) - 1, 0, n_bins - 1)
    points = []
    for b in range(n_bins):
        sel = coords_sorted[bin_idx == b]
        if len(sel):
            points.append(sel.mean(axis=0))
    return np.array(points)


def _perp_frame(tangent: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Two unit vectors spanning the plane perpendicular to `tangent`."""
    t = tangent / (np.linalg.norm(tangent) + 1e-9)
    ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(t, ref)
    u /= np.linalg.norm(u) + 1e-9
    v = np.cross(t, u)
    return u, v


def analyze_vessel(
    ct: np.ndarray,
    affine: np.ndarray,
    vessel_mask: np.ndarray,
    lesion_mask: np.ndarray | None = None,
    slab_radius_mm: float = 20.0,
    contact_radius_mm: float = 3.0,
    max_centerline_points: int = 256,
) -> dict:
    """Straightened reformat + tumour-contact metrics along a vessel.

    Returns a dict with:
      - `reformat`: 2D float array (rows = across the vessel, cols = along it) —
        a stretched CPR of the CT, ready to window and display.
      - `length_mm`: centerline length.
      - `max_contact_deg`: largest circumferential tumour-contact angle (0–360),
        the primary resectability signal; `contact_length_mm`: extent of contact
        along the vessel. Both 0 when no lesion mask is given.
      - `contact_profile`: per-point contact angle (for a plot).
    """
    # slab_radius_mm arrives straight from a public endpoint and n_across scales
    # linearly with it — clamp so a huge value can't allocate an enormous reformat.
    slab_radius_mm = min(max(float(slab_radius_mm), 1.0), 100.0)

    spacing = _voxel_spacing(affine)
    centerline = vessel_centerline(vessel_mask)
    if len(centerline) < 2:
        raise ValueError("vessel segmentation too small to form a centerline")

    # Subsample long centerlines for a manageable, evenly-spaced reformat.
    if len(centerline) > max_centerline_points:
        idx = np.linspace(0, len(centerline) - 1, max_centerline_points).astype(int)
        centerline = centerline[idx]

    pts = centerline.astype(float)
    tangents = np.gradient(pts, axis=0)
    mean_sp = float(spacing.mean())

    # --- Straightened reformat: CT sampled across the vessel at each point ---
    n_across = int(2 * slab_radius_mm / mean_sp) + 1
    s_mm = np.linspace(-slab_radius_mm, slab_radius_mm, n_across)
    columns = []
    for p, t in zip(pts, tangents):
        u, _ = _perp_frame(t)
        line = p[:, None] + (u[:, None] * (s_mm / spacing[:, None]))
        columns.append(ndimage.map_coordinates(ct, line, order=1, mode="constant", cval=-1000.0))
    reformat = np.array(columns).T  # rows = across, cols = along

    # Centerline length (mm) and mean step between points.
    seg = np.diff(pts, axis=0) * spacing
    length_mm = float(np.sqrt((seg ** 2).sum(axis=1)).sum())
    step_mm = length_mm / max(len(pts) - 1, 1)

    # --- Tumour contact (robust): dilate the vessel by the contact margin,
    # intersect with the lesion to get the abutment shell, assign each shell
    # voxel to its nearest centerline point, and measure the angular coverage
    # of tumour around the vessel at each cross-section. The worst cross-section
    # gives the circumferential contact angle used for staging. ---
    contact_profile = np.zeros(len(pts))
    if lesion_mask is not None and lesion_mask.sum() > 0:
        from scipy.spatial import cKDTree

        rad_vox = max(1, int(round(contact_radius_mm / mean_sp)))
        shell = ndimage.binary_dilation(vessel_mask > 0, iterations=rad_vox) & ~(vessel_mask > 0)
        contact_vox = np.argwhere(shell & (lesion_mask > 0)).astype(float)
        if len(contact_vox):
            nearest = cKDTree(pts).query(contact_vox)[1]
            n_ang_bins = 72  # 5° resolution
            for k in range(len(pts)):
                sel = contact_vox[nearest == k]
                if not len(sel):
                    continue
                u, v = _perp_frame(tangents[k])
                d = sel - pts[k]
                ang = np.arctan2(d @ v, d @ u)  # -π..π
                occupied = np.unique(((ang + np.pi) / (2 * np.pi) * n_ang_bins).astype(int))
                contact_profile[k] = len(occupied) / n_ang_bins * 360.0

    max_contact_deg = float(contact_profile.max()) if contact_profile.size else 0.0
    contact_length_mm = float((contact_profile > 1.0).sum() * step_mm)

    return {
        "reformat": reformat,
        "length_mm": length_mm,
        "max_contact_deg": max_contact_deg,
        "contact_length_mm": contact_length_mm,
        "contact_profile": contact_profile.tolist(),
        "num_points": int(len(pts)),
    }
