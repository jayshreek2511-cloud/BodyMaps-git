import numpy as np
import segae_benchmark as sb


def test_tiny_corruption_to_score_pair_pipeline():
    clean = np.zeros((12, 12, 12), dtype=bool)
    clean[4:8, 4:8, 4:8] = True
    corrupt = sb._custom_corruption(clean, "dilate_1mm", (1.0, 1.0, 1.0), np.zeros_like(clean), None,
                                    "PanTS_00000001", "colon", 42)
    assert corrupt.shape == clean.shape
    assert corrupt.sum() > clean.sum()
    score_fn = lambda mask: float(mask.mean())
    clean_score, corrupt_score, drop = sb.score_corruption_pair(clean, corrupt, score_fn)
    assert clean_score == score_fn(clean)
    assert corrupt_score == score_fn(corrupt)
    assert drop == clean_score - corrupt_score
    assert drop < 0


def test_wrong_organ_variant_is_only_scheduled_for_its_target():
    stomach = sb.corruptions_for_organ("stomach")
    colon = sb.corruptions_for_organ("colon")
    assert "wrong_organ_liver_as_stomach" in stomach
    assert "wrong_organ_stomach_as_colon" not in stomach
    assert "wrong_organ_stomach_as_colon" in colon
    assert "wrong_organ_liver_as_stomach" not in colon
