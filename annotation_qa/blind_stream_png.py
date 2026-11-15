"""Stream CT volumes for the blinded sample and render review PNGs.

This module reads ``sample_KEY.csv`` (the group column is never printed or
otherwise exposed), streams the Hugging Face CT archive, extracts
``<case>/ct.nii.gz`` for the 50 sampled cases into ``ct/<blind_id>.nii.gz``,
then renders one PNG per blind case using the local separate label files.

No group or case id ever appears in a reviewer-facing image or file name;
only the blind id and slice index are shown.

Functions ``apply_window`` and ``outline_mask`` are pure helpers covered by
the test suite; the streaming / rendering entry points are exercised by hand.
"""
import csv
import os
import tarfile
import time
import urllib.request
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage

# --- fixed configuration -----------------------------------------------------
KEY_CSV = Path(r"D:\PanTS_data\blind_block1001_2000\sample_KEY.csv")
OUT_DIR = Path(r"D:\PanTS_data\blind_block1001_2000")
LABELS_ROOT = Path(r"D:\PanTS_data\labels")
ARCHIVE_URL = ("https://huggingface.co/datasets/BodyMaps/PanTSMini/resolve/main/"
               "PanTSMini_ImageTr_00001001_00002000.tar.gz")
SOFT_LEVEL, SOFT_WIDTH = 40, 400      # soft-tissue window
LUNG_LEVEL, LUNG_WIDTH = -600, 1500  # lung window
# organs drawn as thin outlines and their colours
ORGAN_COLORS = {
    "colon": (1.0, 1.0, 0.0),        # yellow
    "stomach": (1.0, 0.45, 0.0),     # orange
    "lung_left": (0.0, 1.0, 1.0),    # cyan
    "lung_right": (1.0, 0.0, 1.0),   # magenta
}
SLICE_ORGANS = ("colon", "stomach", "lung_left", "lung_right")
# kidneys locate a slice but are never outlined
KIDNEYS = ("kidney_left", "kidney_right")
AXIS_LABEL = {"axial": "z", "coronal": "y"}


# --- pure helpers (unit tested) ---------------------------------------------
def apply_window(arr, level, width):
    """Map CT intensities into [0, 1] under a (level, width) window."""
    lo = level - width / 2.0
    hi = level + width / 2.0
    out = np.clip(np.asarray(arr, dtype=float), lo, hi)
    return (out - lo) / (hi - lo)


def outline_mask(mask2d):
    """Return a one-pixel-thin boundary of a 2D boolean mask (empty if no mask).

    A voxel is part of the outline when it belongs to the mask but at least one
    of its 4-neighbours does not, so the result is strictly thinner than the
    filled mask and never spills outside it.
    """
    mask2d = np.asarray(mask2d, dtype=bool)
    if not mask2d.any():
        return np.zeros_like(mask2d)
    eroded = ndimage.binary_erosion(mask2d, border_value=0)
    return mask2d & ~eroded


# --- key loading (group never printed) --------------------------------------
def load_key(path=KEY_CSV):
    """Return list of {blind_id, case_id, organ} dicts; the group is dropped."""
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append({"blind_id": r["blind_id"],
                          "case_id": r["case_id"],
                          "organ": r.get("organ", "")})
    return rows


# --- IO: RAS reorientation + shared-grid check ------------------------------
def load_ras(path):
    """Load a NIfTI volume reoriented to RAS (same convention as io_utils)."""
    img = nib.as_closest_canonical(nib.load(str(path)))
    return np.asanyarray(img.dataobj), np.array(img.affine), img.header.get_zooms()[:3]


def same_grid(shape_a, affine_a, shape_b, affine_b, atol=1e-4):
    return (tuple(shape_a) == tuple(shape_b)
            and np.allclose(affine_a, affine_b, rtol=0, atol=atol))


# --- slice selection (voxel space on the shared RAS grid) --------------------
def _centroid_index(mask):
    coords = np.argwhere(mask)
    if not len(coords):
        return None
    return np.round(coords.mean(axis=0)).astype(int)


def slice_indices(label_masks):
    """Return the four slice indices from RAS label masks.

    label_masks: dict organ -> 3D bool array on the CT grid.
    Returns list of (orientation, index) for: coronal@colon-centroid,
    axial@lowest-lung-voxel, axial@kidney-midpoint, axial@stomach-midpoint;
    entries whose organ is absent are omitted.
    """
    slices = []
    colon = label_masks.get("colon")
    if colon is not None and colon.any():
        slices.append(("coronal", int(_centroid_index(colon)[1])))  # y
    lung = None
    for k in ("lung_left", "lung_right"):
        m = label_masks.get(k)
        if m is not None and m.any():
            lung = m.copy() if lung is None else (lung | m)
    if lung is not None:
        occupied_z = np.flatnonzero(lung.any(axis=(0, 1)))
        if occupied_z.size:
            slices.append(("axial", int(occupied_z[0])))  # most inferior
    kidney = None
    for k in KIDNEYS:
        m = label_masks.get(k)
        if m is not None and m.any():
            kidney = m.copy() if kidney is None else (kidney | m)
    if kidney is not None:
        slices.append(("axial", int(_centroid_index(kidney)[2])))  # z
    stomach = label_masks.get("stomach")
    if stomach is not None and stomach.any():
        slices.append(("axial", int(_centroid_index(stomach)[2])))  # z
    return slices


# --- 2D display helpers (CT and outlines share the same transform) ----------
def display_slice(volume, orientation, index):
    """Return a 2D display array for an axial/coronal slice.

    axial   -> rows = y (anterior up), cols = x
    coronal -> rows = z (superior up), cols = x
    """
    if orientation == "axial":
        return np.flipud(volume[:, :, index].T)
    if orientation == "coronal":
        return np.flipud(volume[:, index, :].T)
    raise ValueError(f"unknown orientation: {orientation}")


def display_outline(organ_mask, orientation, index):
    """Thin outline of one organ in the same display space as display_slice."""
    return outline_mask(display_slice(organ_mask, orientation, index))


def render_panel(windowed_gray, outlines_colors):
    """Grayscale windowed CT with coloured thin outlines drawn on top.

    windowed_gray: (H, W) float in [0, 1]
    outlines_colors: list of (outline_bool_2d, rgb_tuple)
    """
    rgb = np.repeat(windowed_gray[..., None], 3, axis=2)
    for outline, color in outlines_colors:
        rgb[outline] = color
    return rgb


# --- PNG rendering -----------------------------------------------------------
def make_png(blind_id, ct_path, case_id, out_path,
             level_s=SOFT_LEVEL, width_s=SOFT_WIDTH,
             level_l=LUNG_LEVEL, width_l=LUNG_WIDTH):
    """Render one review PNG for a blind case.

    Top row = soft-tissue window, bottom row = lung window; columns are the
    coronal slice through the colon centroid and the three axial slices.
    Raises RuntimeError if a label does not share the CT grid.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ct, ct_affine, _ = load_ras(ct_path)
    seg_dir = LABELS_ROOT / case_id / "segmentations"
    label_masks = {}
    for organ in (*SLICE_ORGANS, *KIDNEYS):
        p = seg_dir / f"{organ}.nii.gz"
        if not p.is_file():
            continue
        arr, aff, _ = load_ras(p)
        mask = arr != 0
        if not same_grid(ct.shape, ct_affine, mask.shape, aff):
            raise RuntimeError(
                f"grid mismatch for {case_id}/{organ}: "
                f"ct {ct.shape} vs label {mask.shape}")
        label_masks[organ] = mask

    slices = slice_indices(label_masks)
    if not slices:
        raise RuntimeError(f"no usable label slices for {case_id}")

    n_cols = len(slices)
    fig, axes = plt.subplots(2, n_cols, figsize=(4 * n_cols, 8), squeeze=False)
    for col, (orientation, index) in enumerate(slices):
        axis_lbl = AXIS_LABEL[orientation]
        title = f"{blind_id} {axis_lbl}={index}"
        outlines_colors = [
            (display_outline(label_masks[o], orientation, index), ORGAN_COLORS[o])
            for o in SLICE_ORGANS if o in label_masks
        ]
        soft = render_panel(
            apply_window(display_slice(ct, orientation, index), level_s, width_s),
            outlines_colors)
        lung = render_panel(
            apply_window(display_slice(ct, orientation, index), level_l, width_l),
            outlines_colors)
        for row, img in ((0, soft), (1, lung)):
            axes[row, col].imshow(img, aspect="equal")
            axes[row, col].set_title(title)
            axes[row, col].axis("off")
    fig.tight_layout()
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out_path), dpi=110, bbox_inches="tight")
    plt.close(fig)


# --- streaming ---------------------------------------------------------------
class _CountingReader:
    """Wrap a file object and count how many bytes have been read."""

    def __init__(self, fileobj):
        self._f = fileobj
        self.n = 0

    def read(self, size=-1):
        data = self._f.read(size)
        self.n += len(data)
        return data

    def readable(self):
        return True

    def close(self):
        return self._f.close()


def _open_url(url, timeout=60):
    headers = {}
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout)


def stream_ct(key_rows, out_dir=OUT_DIR, url=ARCHIVE_URL, timeout=60):
    """Stream the CT archive and extract ct.nii.gz for the sampled cases.

    Extracts <case>/ct.nii.gz into ct/<blind_id>.nii.gz, stops as soon as every
    case is found, and prints GB read, minutes taken and any missing case.
    On failure prints the reason and returns.
    """
    wanted = {r["case_id"]: r["blind_id"] for r in key_rows}
    remaining = dict(wanted)
    out_dir = Path(out_dir)
    (out_dir / "ct").mkdir(parents=True, exist_ok=True)
    start = time.time()
    try:
        response = _open_url(url, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - report and stop
        print(f"Streaming failed: could not open archive: {type(exc).__name__}: {exc}")
        return
    counter = _CountingReader(response)
    try:
        with tarfile.open(fileobj=counter, mode="r|gz") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                parts = member.name.split("/")
                if len(parts) != 2 or parts[1] != "ct.nii.gz":
                    continue
                case_id = parts[0]
                if case_id not in remaining:
                    continue
                extracted = tar.extractfile(member)
                if extracted is None:
                    continue
                data = extracted.read()
                (out_dir / "ct" / f"{remaining[case_id]}.nii.gz").write_bytes(data)
                del remaining[case_id]
                if not remaining:
                    break
    except Exception as exc:  # noqa: BLE001 - report and stop
        print(f"Streaming failed: {type(exc).__name__}: {exc}")
        return
    finally:
        try:
            counter.close()
        except Exception:  # noqa: BLE001
            pass
    minutes = (time.time() - start) / 60.0
    gb = counter.n / 1e9
    print(f"Streamed {gb:.2f} GB in {minutes:.1f} minutes")
    if remaining:
        print("Missing cases: " + ", ".join(sorted(remaining)))
    else:
        print(f"All {len(wanted)} CT volumes extracted")


# --- entry point ------------------------------------------------------------
def main():
    key = load_key()
    stream_ct(key, OUT_DIR)
    (OUT_DIR / "png").mkdir(parents=True, exist_ok=True)
    for r in key:
        ct_path = OUT_DIR / "ct" / f"{r['blind_id']}.nii.gz"
        if not ct_path.is_file():
            continue
        out_path = OUT_DIR / "png" / f"{r['blind_id']}.png"
        try:
            make_png(r["blind_id"], ct_path, r["case_id"], out_path)
        except Exception as exc:  # noqa: BLE001 - report and continue
            print(f"PNG failed for {r['blind_id']}: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
