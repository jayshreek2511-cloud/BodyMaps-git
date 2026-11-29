import ast
import sys
import types
import unittest
from pathlib import Path

import nibabel as nib
import numpy as np

# These tests exercise mapping logic only; optional app dependencies are not
# needed when the focused test is run with a lean development interpreter.
try:
    import dotenv  # noqa: F401
except ModuleNotFoundError:
    dotenv_stub = types.ModuleType("dotenv")
    dotenv_stub.load_dotenv = lambda *args, **kwargs: None
    sys.modules["dotenv"] = dotenv_stub
try:
    from werkzeug.datastructures import MultiDict  # noqa: F401
except ModuleNotFoundError:
    werkzeug_stub = types.ModuleType("werkzeug")
    datastructures_stub = types.ModuleType("werkzeug.datastructures")
    datastructures_stub.MultiDict = dict
    werkzeug_stub.datastructures = datastructures_stub
    sys.modules["werkzeug"] = werkzeug_stub
    sys.modules["werkzeug.datastructures"] = datastructures_stub

from constants import Constants
from label_ids import PUBLISHED_LABEL_IDS, PUBLISHED_PANTS_LABELS
from services.auto_segmentor import (
    _ATLASNET_TO_VIEWER,
    _EPAI_TO_VIEWER,
    _LESIONSEG_TO_VIEWER,
    _MEDIA_AGENTIC_ORGANS_TO_VIEWER,
    _MEDIA_AGENTIC_VERTEBRAE_TO_VIEWER,
    _SUPREM_TO_VIEWER,
    _VIEWER_LABELS,
)
from services.nifti_processor import NiftiProcessor
from services.user_dataset import _LABEL_NAMES


EXPECTED_PANTS_LABELS = {
    1: "adrenal_gland_left",
    2: "adrenal_gland_right",
    3: "aorta",
    4: "bladder",
    5: "celiac_artery",
    6: "colon",
    7: "common_bile_duct",
    8: "duodenum",
    9: "femur_left",
    10: "femur_right",
    11: "gall_bladder",
    12: "kidney_left",
    13: "kidney_right",
    14: "liver",
    15: "lung_left",
    16: "lung_right",
    17: "pancreas",
    18: "pancreas_body",
    19: "pancreas_head",
    20: "pancreas_tail",
    21: "pancreatic_duct",
    22: "postcava",
    23: "prostate",
    24: "spleen",
    25: "stomach",
    26: "superior_mesenteric_artery",
    27: "veins",
    28: "pancreatic_lesion",
}

EXTENSION_LABELS = {
    29: "intestine",
    30: "renal_vein_left",
    31: "renal_vein_right",
    32: "cbd_stent",
    33: "liver_lesion",
    34: "kidney_lesion",
    35: "colon_lesion",
}


def _read_assignment(relative_path, name, extra_globals=None):
    """Evaluate just a label-table assignment without importing heavy services."""
    source_path = Path(__file__).resolve().parents[2] / relative_path
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    assignment = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)
    )
    namespace = dict(extra_globals or {})
    exec(compile(ast.Module(body=[assignment], type_ignores=[]), str(source_path), "exec"), namespace)
    return namespace[name]


class TestPublishedLabelIds(unittest.TestCase):
    def test_canonical_mapping_and_background(self):
        self.assertEqual(PUBLISHED_PANTS_LABELS, EXPECTED_PANTS_LABELS)
        expected_reverse = {name: label_id for label_id, name in PUBLISHED_PANTS_LABELS.items()}
        self.assertEqual(PUBLISHED_LABEL_IDS, expected_reverse)
        names = list(PUBLISHED_PANTS_LABELS.values())
        self.assertEqual(len(names), len(set(names)), "published organ names must be unique")
        for label_id, name in PUBLISHED_PANTS_LABELS.items():
            self.assertEqual(PUBLISHED_LABEL_IDS[name], label_id)
        self.assertEqual(Constants.PREDEFINED_LABELS, EXPECTED_PANTS_LABELS)
        self.assertEqual(set(PUBLISHED_PANTS_LABELS), set(range(1, 29)))
        self.assertNotIn(0, PUBLISHED_PANTS_LABELS)
        self.assertNotIn(0, _VIEWER_LABELS.values())
        self.assertNotIn(0, _LABEL_NAMES)
        self.assertEqual(PUBLISHED_LABEL_IDS["colon"], 6)
        self.assertEqual(PUBLISHED_LABEL_IDS["stomach"], 25)
        self.assertEqual(PUBLISHED_LABEL_IDS["superior_mesenteric_artery"], 26)
        self.assertEqual(PUBLISHED_LABEL_IDS["veins"], 27)
        self.assertEqual(PUBLISHED_LABEL_IDS["pancreatic_lesion"], 28)

    def test_backend_viewer_maps_match_canonical_and_keep_extensions(self):
        expected_by_name = {name: label_id for label_id, name in EXPECTED_PANTS_LABELS.items()}
        self.assertEqual({k: _VIEWER_LABELS[k] for k in expected_by_name}, expected_by_name)
        mesh_labels = _read_assignment(
            "services/mesh_generation.py", "LABELS", {"PUBLISHED_LABEL_IDS": PUBLISHED_LABEL_IDS}
        )
        preprocess_labels = _read_assignment(
            "services/preprocess_meshes.py", "LABELS", {"PUBLISHED_LABEL_IDS": PUBLISHED_LABEL_IDS}
        )
        self.assertEqual(
            {label_id: meta["key"] for label_id, meta in mesh_labels.items() if label_id <= 28},
            EXPECTED_PANTS_LABELS,
        )
        self.assertEqual(
            {label_id: meta["key"] for label_id, meta in preprocess_labels.items() if label_id <= 28},
            EXPECTED_PANTS_LABELS,
        )
        self.assertEqual({k: _LABEL_NAMES[k] for k in range(1, 29)}, EXPECTED_PANTS_LABELS)
        self.assertEqual({k: _VIEWER_LABELS[k] for k in EXTENSION_LABELS.values()},
                         {name: label_id for label_id, name in EXTENSION_LABELS.items()})
        self.assertEqual({k: mesh_labels[k]["key"] for k in EXTENSION_LABELS}, EXTENSION_LABELS)
        self.assertEqual({k: _LABEL_NAMES[k] for k in EXTENSION_LABELS}, EXTENSION_LABELS)

    def test_model_specific_sources_target_the_intended_canonical_organs(self):
        self.assertEqual(_EPAI_TO_VIEWER[6], PUBLISHED_LABEL_IDS["colon"])
        self.assertEqual(_EPAI_TO_VIEWER[18], PUBLISHED_LABEL_IDS["stomach"])
        self.assertEqual(_ATLASNET_TO_VIEWER[6], PUBLISHED_LABEL_IDS["colon"])
        self.assertEqual(_ATLASNET_TO_VIEWER[18], PUBLISHED_LABEL_IDS["stomach"])
        self.assertEqual(_SUPREM_TO_VIEWER[18], PUBLISHED_LABEL_IDS["colon"])
        self.assertEqual(_SUPREM_TO_VIEWER[7], PUBLISHED_LABEL_IDS["stomach"])
        self.assertEqual(_MEDIA_AGENTIC_ORGANS_TO_VIEWER[6], PUBLISHED_LABEL_IDS["stomach"])
        self.assertEqual(_LESIONSEG_TO_VIEWER[16], PUBLISHED_LABEL_IDS["colon"])
        self.assertEqual(_LESIONSEG_TO_VIEWER[11], PUBLISHED_LABEL_IDS["stomach"])
        self.assertEqual(_MEDIA_AGENTIC_VERTEBRAE_TO_VIEWER, {
            label_id: label_id + 32 for label_id in range(1, 25)
        })

    def test_combined_upload_does_not_guess_a_pants_label_space(self):
        processor = NiftiProcessor(main_nifti_path=None, clabel_path=None)
        values = np.zeros((2, 2, 2), dtype=np.uint8)
        values[0, 0, 0] = 6
        values[1, 1, 1] = 25
        affine = np.eye(4)
        header = nib.Nifti1Header()
        processor.load_uploaded_nifti = lambda _file: (values.astype(float), affine, header.copy())

        combined, names = processor.combine_labels(
            ["combined_labels.nii.gz"],
            {"combined_labels.nii.gz": object()},
            save=False,
        )

        self.assertEqual(names, {"label_6": 1, "label_25": 2})
        self.assertEqual(set(np.unique(np.asarray(combined.dataobj))), {0, 1, 2})


if __name__ == "__main__":
    unittest.main()
