import numpy as np
import nibabel as nib

from p1_nninteractive_refinement import (
    apply_refinement_prompts,
    component_count,
    dice,
    generate_prompts,
    grids_match,
    supports_baseline_refinement,
)


def test_automatic_prompts_are_bounded_and_inside_expected_regions():
    candidate = np.zeros((40, 40, 40), dtype=bool)
    candidate[10:20, 10:20, 10:20] = True
    combined = np.zeros(candidate.shape, dtype=np.uint8)
    prompts = generate_prompts(candidate, combined, 25, (1.0, 1.0, 1.0))

    positive = tuple(prompts["positive"]["ijk_ras_array"])
    negative = tuple(prompts["negative"]["ijk_ras_array"])
    assert candidate[positive]
    assert not candidate[negative]
    assert prompts["positive"]["polarity"] == "positive"
    assert prompts["negative"]["polarity"] == "negative"
    assert 5 <= np.linalg.norm((np.asarray(negative) - positive).astype(float)) <= 10


def test_conflict_negative_prompt_uses_non_target_combined_label():
    candidate = np.zeros((30, 30, 30), dtype=bool)
    candidate[8:22, 8:22, 8:22] = True
    combined = np.zeros(candidate.shape, dtype=np.uint8)
    combined[13:17, 13:17, 13:17] = 14
    prompt = generate_prompts(candidate, combined, 6, (1.0, 1.0, 1.0))
    negative = tuple(prompt["negative"]["ijk_ras_array"])
    assert candidate[negative]
    assert combined[negative] == 14
    assert "non-target label" in prompt["negative"]["basis"]


class MockSession:
    def __init__(self, target):
        self.target = target
        self.calls = []

    def add_initial_seg_interaction(self, initial_seg, run_prediction=False):
        self.calls.append(("initial", run_prediction))
        self.target[:] = initial_seg

    def add_point_interaction(self, coordinates, include_interaction, run_prediction=True):
        self.calls.append(("point", tuple(coordinates), include_interaction, run_prediction))
        self.target[tuple(coordinates)] = int(include_interaction)


def test_baseline_is_injected_before_bounded_positive_negative_prompts():
    target = np.zeros((8, 8, 8), dtype=np.uint8)
    baseline = np.zeros_like(target, dtype=bool)
    baseline[2:5, 2:5, 2:5] = True
    prompts = {
        "positive": {"ijk_ras_array": [3, 3, 3]},
        "negative": {"ijk_ras_array": [1, 1, 1]},
    }
    client = MockSession(target)
    positive_prediction, final = apply_refinement_prompts(client, target, baseline, prompts)
    assert client.calls == [
        ("initial", False),
        ("point", (3, 3, 3), True, True),
        ("point", (1, 1, 1), False, True),
    ]
    assert positive_prediction[3, 3, 3]
    assert not final[1, 1, 1]
    assert positive_prediction.sum() == final.sum()


def test_geometry_dice_and_component_helpers():
    affine = np.eye(4)
    reference = nib.Nifti1Image(np.zeros((5, 6, 7), dtype=np.uint8), affine)
    aligned = nib.Nifti1Image(np.zeros((5, 6, 7), dtype=np.uint8), affine)
    shifted = affine.copy()
    shifted[0, 3] = 0.01
    mismatch = nib.Nifti1Image(np.zeros((5, 6, 7), dtype=np.uint8), shifted)
    assert grids_match(aligned, reference)
    assert not grids_match(mismatch, reference)

    a = np.zeros((8, 8, 8), dtype=bool)
    b = a.copy()
    a[2:5, 2:5, 2:5] = True
    b[2:5, 2:5, 2:5] = True
    assert dice(a, b) == 1.0
    assert component_count(a) == 1
    assert dice(np.zeros_like(a), b) is None
    assert component_count(np.zeros_like(a)) == 0



def test_baseline_refinement_requires_advertised_initial_label_support():
    assert supports_baseline_refinement({"supports_initial_label": True})
    assert not supports_baseline_refinement({"supports_initial_label": False})
    assert not supports_baseline_refinement({})
