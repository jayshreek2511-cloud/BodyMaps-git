import unittest
import numpy as np
import SimpleITK as sitk
from nninteractive_agent.core.io import LoadedImage
from nninteractive_agent.core.workspace import AgentWorkspace

from initial_mask_mcp_extension import inject_mask, reorient_to_reference


def _image(array, spacing=(1.0, 1.0, 1.0), origin=(0.0, 0.0, 0.0), direction=None):
    im = sitk.GetImageFromArray(np.asarray(array, dtype=np.uint8))
    im.SetSpacing(spacing)
    im.SetOrigin(origin)
    if direction is not None:
        im.SetDirection(direction)
    return im


class InitialMaskExtensionTests(unittest.TestCase):
    def test_lossless_exact_grid_round_trip(self):
        a = np.zeros((9, 8, 7), np.uint8); a[2:6, 3:6, 1:5] = 1
        img = _image(a, spacing=(0.7, 0.8, 2.0), origin=(-4, 12, 31))
        out, geom = reorient_to_reference(img, img)
        np.testing.assert_array_equal(out > 0, a > 0)
        self.assertTrue(geom["transform"].startswith("lossless DICOMOrient"))

    def test_lossless_axis_flip_matches_reference_voxel_for_voxel(self):
        a = np.zeros((9, 8, 7), np.uint8); a[2:6, 3:6, 1:5] = 1
        ref = _image(a, spacing=(0.7, 0.8, 2.0), origin=(-4, 12, 31))
        flipped = _image(a[:, ::-1, ::-1], spacing=(0.7, 0.8, 2.0),
                         origin=(-4 + 6*0.7, 12 + 7*0.8, 31),
                         direction=(-1,0,0,0,-1,0,0,0,1))
        out, _ = reorient_to_reference(flipped, ref)
        np.testing.assert_array_equal(out > 0, a > 0)

    def test_rejects_origin_difference_after_lossless_reorientation(self):
        a = np.zeros((6, 7, 8), np.uint8); a[2:4, 2:5, 2:6] = 1
        src = _image(a); ref = _image(a, origin=(2.0, 0, 0))
        with self.assertRaisesRegex(ValueError, "grid mismatch"):
            reorient_to_reference(src, ref)

    def test_injection_sets_seed_without_prediction(self):
        a = np.zeros((10, 11, 12), np.uint8); a[3:7, 4:8, 5:9] = 1
        path = self.enterContext(__import__('tempfile').TemporaryDirectory())
        path = __import__('pathlib').Path(path) / "seed.nii.gz"
        sitk.WriteImage(_image(a), str(path))

        class FakeSession:
            def reset_interactions(self): pass
            def add_initial_seg_interaction(self, mask, run_prediction=False):
                self.seed = mask.copy(); self.run_prediction = run_prediction

        ref = _image(np.zeros_like(a))
        session = FakeSession()
        ws = AgentWorkspace(session=session, workdir=path.parent / "agent_work", python_mode="off")
        ws.image = LoadedImage(np.zeros_like(a, dtype=np.float32), (1.0, 1.0, 1.0), "synthetic", sitk_reference=ref)
        ws.buffer = np.zeros_like(a); ws._prev = np.zeros_like(a); ws.instances = np.zeros_like(a, dtype=np.uint16)
        result = inject_mask(ws, {"name": "synthetic_seed", "mask_path": str(path)})
        self.assertEqual(int(ws.buffer.sum()), int(a.sum()))
        self.assertEqual(result.data["voxel_count"], int(a.sum()))
        self.assertEqual(int(session.seed.sum()), int(a.sum()))
        self.assertFalse(session.run_prediction)


if __name__ == "__main__":
    unittest.main()
