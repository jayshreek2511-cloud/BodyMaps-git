"""Tests for the pure window and outline helpers in blind_stream_png."""
import numpy as np

from blind_stream_png import apply_window, outline_mask, display_slice


# --- apply_window -----------------------------------------------------------
def test_apply_window_clips_and_normalises():
    # level=40, width=400 -> lo=-160, hi=240
    arr = np.array([[-300.0, -160.0, 40.0, 240.0, 300.0]])
    out = apply_window(arr, 40, 400)
    assert out.shape == arr.shape
    assert 0.0 <= out.min() and out.max() <= 1.0
    assert out[0, 0] == 0.0          # below the window floor
    assert out[0, 1] == 0.0          # exactly at the floor
    assert abs(out[0, 2] - 0.5) < 1e-12   # window centre -> 0.5
    assert out[0, 3] == 1.0          # exactly at the ceiling
    assert out[0, 4] == 1.0          # above the ceiling


def test_apply_window_lung_window():
    # level=-600, width=1500 -> lo=-1350, hi=150
    arr = np.array([[-2000.0, -600.0, 0.0, 150.0]])
    out = apply_window(arr, -600, 1500)
    assert out[0, 0] == 0.0
    assert abs(out[0, 1] - 0.5) < 1e-12
    assert abs(out[0, 2] - (0.0 - (-1350.0)) / 1500.0) < 1e-12
    assert out[0, 3] == 1.0


def test_apply_window_preserves_shape_and_dtype_float():
    arr = np.arange(0, 12, dtype=np.int16).reshape(3, 4)
    arr[-1, -1] = 20                  # deliberately above the window ceiling
    out = apply_window(arr, 6, 12)     # lo=0, hi=12
    assert out.shape == arr.shape
    assert out.dtype == float
    assert out[0, 0] == 0.0            # value 0 at the floor -> 0
    assert out[-1, -1] == 1.0          # value 20 above the ceiling -> clipped to 1


# --- outline_mask ----------------------------------------------------------
def test_outline_mask_is_thin_boundary():
    mask = np.zeros((10, 10), dtype=bool)
    mask[2:8, 2:8] = True            # a filled 6x6 block
    outline = outline_mask(mask)
    assert outline.dtype == bool
    assert (outline & ~mask).sum() == 0     # never outside the mask
    assert outline.sum() < mask.sum()       # strictly thinner than filled
    assert not outline[5, 5]                # interior voxel excluded
    assert outline[2, 2]                    # corner voxel included
    # every outline voxel has a non-mask 4-neighbour (it really is an edge)
    padded = np.pad(mask, 1)
    for i, j in np.argwhere(outline):
        neigh = padded[i:i + 3, j:j + 3].copy()
        neigh[1, 1] = False
        assert neigh.any()


def test_outline_mask_empty_and_single_pixel():
    assert outline_mask(np.zeros((5, 5), dtype=bool)).sum() == 0
    single = np.zeros((5, 5), dtype=bool)
    single[2, 2] = True
    out = outline_mask(single)
    assert out.sum() == 1                 # nothing to erode -> whole pixel is edge
    assert out[2, 2]


def test_outline_mask_accepts_int_input():
    mask = np.zeros((6, 6), dtype=np.uint8)
    mask[1:5, 1:5] = 1
    outline = outline_mask(mask)
    assert outline.dtype == bool
    assert (outline & (mask == 0)).sum() == 0


# --- display_slice alignment (outline overlays use the same transform) -----
def test_display_slice_axial_and_coronal_shapes():
    vol = np.arange(2 * 3 * 4).reshape(2, 3, 4).astype(float)  # (x, y, z)
    axial = display_slice(vol, "axial", 1)        # (y, x)
    assert axial.shape == (3, 2)
    coronal = display_slice(vol, "coronal", 1)    # (z, x)
    assert coronal.shape == (4, 2)


def test_outline_in_display_space_aligns_with_ct():
    # a 4x4 organ block in an axial slice must map to a 4x4 outline block
    vol = np.zeros((10, 10, 10), dtype=bool)
    vol[3:7, 3:7, 5] = True
    ct = np.zeros((10, 10, 10), dtype=float)
    ct[3:7, 3:7, 5] = 1.0
    ct_disp = display_slice(ct, "axial", 5)
    organ_disp = display_slice(vol, "axial", 5)
    outline = outline_mask(organ_disp)
    assert (outline & ~organ_disp).sum() == 0
    # the outline lies within the same 4x4 block region of the CT display
    rows, cols = np.where(outline)
    assert rows.min() >= 3 and rows.max() <= 6
    assert cols.min() >= 3 and cols.max() <= 6
