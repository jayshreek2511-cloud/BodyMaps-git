from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import score_sensitivity as sensitivity


def test_robust_z_fallback_and_constant_drop():
    x = np.array([[0.0, 5.0, 1.0], [0.0, 5.0, 1.0], [1.0, 5.0, 1.0]])
    z, names, sparse = sensitivity.robust_z_matrix(x, ["variable", "constant_a", "constant_b"], fallback=True)
    assert names == ["variable"]
    assert sparse == {"variable", "constant_a", "constant_b"}
    expected_scale = 1.2533 * (1.0 / 3.0)
    assert z[2, 0] == pytest.approx(0.6745 / expected_scale)


def test_original_scale_keeps_zero_mad_columns():
    x = np.array([[2.0, 7.0], [2.0, 8.0], [2.0, 9.0]])
    z, names, sparse = sensitivity.robust_z_matrix(x, ["constant", "varying"], fallback=False)
    assert names == ["constant", "varying"]
    assert sparse == {"constant"}
    assert np.all(z[:, 0] == 0)


def test_top_five_selection_is_stable_and_returns_raw_values():
    z = np.array([[1.0, -5.0, 3.0, 0.0, 2.0, 4.0]])
    x = np.array([[10, 20, 30, 40, 50, 60]], dtype=float)
    raw, selected = sensitivity.top_five(z, ["a", "b", "c", "d", "e", "f"], x)
    assert [item[0] for item in selected[0]] == ["b", "f", "c", "e", "a"]
    assert [item[1] for item in selected[0]] == [20, 60, 30, 50, 10]
    assert raw[0] == pytest.approx((5+4+3+2+1)/5)


def test_overwrite_guard_rejects_existing_output_without_writing():
    existing = SimpleNamespace(exists=lambda: True, __str__=lambda self: "already-there.csv")
    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        sensitivity.refuse_existing_outputs([existing])


def test_real_nonempty_ablation_and_outputs_once():
    targets = [sensitivity.OUT_DIR / name for name in sensitivity.OUTPUT_NAMES]
    if any(path.exists() for path in targets):
        with pytest.raises(FileExistsError, match="Refusing to overwrite"):
            sensitivity.run_analysis()
        return
    result = sensitivity.run_analysis()
    assert len(result["metrics"]) == 6
    assert len(result["z_bins"]) == 24
    assert set(result["metrics"].organ) == {"colon", "stomach"}
    assert set(result["metrics"].variant) == set(sensitivity.VARIANTS)
    assert all(path.exists() for path in result["outputs"])
