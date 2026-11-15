import numpy as np
import pytest
import segae_wrapper as sw


def test_empty_mask_returns_nan_without_checkpoint_load():
    assert np.isnan(sw.predict_dice(np.zeros((4, 8, 8), np.float32), np.zeros((4, 8, 8), np.uint8), "colon"))


def test_wrong_shapes_raise_clear_error():
    with pytest.raises(ValueError, match="shape mismatch"):
        sw.predict_dice(np.zeros((4, 8, 8)), np.zeros((4, 8, 7)), "stomach")


def test_slice_sampler_returns_at_most_ten_and_only_occupied_slices():
    mask = np.zeros((32, 6, 6), dtype=np.uint8)
    mask[np.arange(0, 32, 2), 2, 2] = 1
    indices = sw.sample_mask_slices(mask)
    assert 0 < len(indices) <= 10
    assert np.all(mask[indices].any(axis=(1, 2)))
