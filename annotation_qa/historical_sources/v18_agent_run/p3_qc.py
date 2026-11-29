"""Measure foreground agreement and non-target overlap on the CT grid."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import SimpleITK as sitk
from scipy import ndimage


def aligned_mask(path, reference):
    orientation = sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(reference.GetDirection())
    image = sitk.DICOMOrient(sitk.ReadImage(str(path)), orientation)
    if image.GetSize() != reference.GetSize():
        raise ValueError(f"Grid size mismatch for {path}: {image.GetSize()} vs {reference.GetSize()}")
    for getter in ("GetSpacing", "GetOrigin", "GetDirection"):
        if not np.allclose(getattr(image, getter)(), getattr(reference, getter)(), atol=1e-4, rtol=0):
            raise ValueError(f"{getter} mismatch for {path}")
    return sitk.GetArrayFromImage(image) > 0


def count(mask):
    return int(np.count_nonzero(mask))


def dice(a, b):
    total = count(a) + count(b)
    return 2 * count(a & b) / total if total else 1.0


def describe(mask, voxel_ml):
    components, number = ndimage.label(mask)
    sizes = np.bincount(components.ravel())[1:]
    return dict(voxels=count(mask), volume_ml=count(mask) * voxel_ml,
                components_6=number, largest_component_voxels=int(sizes.max()) if number else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ct", type=Path)
    parser.add_argument("annotation", type=Path)
    parser.add_argument("initial", type=Path)
    parser.add_argument("final", type=Path)
    parser.add_argument("--intermediate", type=Path, action="append", default=[])
    args = parser.parse_args()
    reference = sitk.ReadImage(str(args.ct))
    voxel_ml = math.prod(reference.GetSpacing()) / 1000
    annotation = aligned_mask(args.annotation, reference)
    initial = aligned_mask(args.initial, reference)
    stages = {"initial": initial, **{p.stem: aligned_mask(p, reference) for p in args.intermediate},
              "final": aligned_mask(args.final, reference)}
    overlap = {stage: {} for stage in stages}
    for path in sorted(args.annotation.parent.glob("*.nii.gz")):
        if path == args.annotation:
            continue
        non_target = aligned_mask(path, reference)
        for stage, mask in stages.items():
            overlap[stage][path.name.removesuffix(".nii.gz")] = count(mask & non_target)

    result = dict(status="REVIEW_REQUIRED", annotation=describe(annotation, voxel_ml), stages={})
    for stage, mask in stages.items():
        result["stages"][stage] = dict(
            **describe(mask, voxel_ml), dice_vs_original_annotation=dice(mask, annotation),
            dice_vs_initial=dice(mask, initial), added_voxels=count(mask & ~initial),
            removed_voxels=count(initial & ~mask), non_target_overlap_voxels=overlap[stage])
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
