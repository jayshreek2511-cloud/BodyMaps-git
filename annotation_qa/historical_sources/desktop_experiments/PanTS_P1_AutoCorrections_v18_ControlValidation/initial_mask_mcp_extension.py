"""Experimental MCP extension: start nnInteractive from an existing label mask.

This file patches only the running official agent process. It does not modify the
installed package. Mask conversion is a lossless axis permutation/flip via
SimpleITK DICOMOrient; any remaining grid difference is rejected.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import SimpleITK as sitk

from nninteractive_agent import mcp_server
from nninteractive_agent.core.workspace import AgentError, Result
from nninteractive_agent.tools import ToolOutput, ToolSpec, _log

TOOL_NAME = "new_object_from_mask"
TOL = 1e-4


def _close(a, b, tol=TOL):
    return len(a) == len(b) and all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))


def reorient_to_reference(source: sitk.Image, reference: sitk.Image) -> tuple[np.ndarray, dict]:
    """Return a [z,y,x] mask on reference's exact grid using flips/permutation only."""
    if source.GetDimension() != 3 or reference.GetDimension() != 3:
        raise ValueError("initial-mask injection requires 3D source and reference images")
    if source.GetNumberOfComponentsPerPixel() != 1:
        raise ValueError("initial mask must be a scalar 3D label image")
    ref_orientation = sitk.DICOMOrientImageFilter.GetOrientationFromDirectionCosines(reference.GetDirection())
    aligned = sitk.DICOMOrient(source, ref_orientation)
    checks = {
        "size_match": tuple(aligned.GetSize()) == tuple(reference.GetSize()),
        "spacing_match": _close(aligned.GetSpacing(), reference.GetSpacing()),
        "origin_match": _close(aligned.GetOrigin(), reference.GetOrigin()),
        "direction_match": _close(aligned.GetDirection(), reference.GetDirection()),
    }
    if not all(checks.values()):
        raise ValueError(f"grid mismatch after lossless DICOMOrient to {ref_orientation}: {checks}")
    arr = sitk.GetArrayFromImage(aligned)
    geom = {
        "orientation": ref_orientation,
        "size_xyz": list(aligned.GetSize()),
        "shape_zyx": list(arr.shape),
        "spacing_xyz_mm": list(aligned.GetSpacing()),
        "origin_lps_mm": list(aligned.GetOrigin()),
        "direction": list(aligned.GetDirection()),
        "transform": "lossless DICOMOrient axis permutation/flip; no interpolation",
    }
    return arr, geom


def inject_mask(ws, args: dict) -> Result:
    if ws.image is None or ws.image.sitk_reference is None:
        raise AgentError("load a 3D NIfTI/NRRD/MHA image before injecting an initial mask")
    source_path = Path(args["mask_path"]).expanduser().resolve(strict=True)
    source = sitk.ReadImage(str(source_path))
    arr, geom = reorient_to_reference(source, ws.image.sitk_reference)
    label_value = args.get("label_value")
    mask = (arr == int(label_value)) if label_value is not None else (arr > 0)
    if not mask.any():
        raise AgentError("the selected initial mask is empty")
    if tuple(mask.shape) != tuple(ws.buffer.shape):
        raise AgentError(f"oriented mask shape {mask.shape} does not match workspace {ws.buffer.shape}")
    if ws.current is not None and ws.buffer.any():
        raise AgentError("commit or discard the current object before injecting another initial mask")
    extent = args.get("extent")
    if extent is None:
        coords = np.where(mask)
        extent = [int(v.max() - v.min() + 1) for v in coords]
    started = time.perf_counter()
    ws.new_object(str(args["name"]), extent)
    ws.buffer[:] = mask.astype(np.uint8, copy=False)
    # Official session API supports injecting an initial mask without inference.
    ws._send_mask()
    ws._record("initial_mask_injected", source=str(source_path), voxel_count=int(mask.sum()), geometry=geom)
    return Result(
        f"Initial mask injected into '{args['name']}': {int(mask.sum()):,} voxels; no prediction was run. "
        f"Grid exactly matches loaded image after {geom['transform']}. Injection took {time.perf_counter()-started:.2f}s.",
        data={"voxel_count": int(mask.sum()), "geometry": geom},
    )


INJECT_TOOL = ToolSpec(
    TOOL_NAME,
    "Start an object from an existing label mask. The mask is only losslessly reoriented to the loaded image; all size, spacing, origin and direction must then match exactly within 1e-4. No prediction is run during injection. Use only a mask that is already in the loaded image's physical field of view.",
    {
        "name": {"type": "string"},
        "mask_path": {"type": "string"},
        "label_value": {"type": "integer", "description": "Optional label value for a combined map; otherwise all nonzero values are foreground."},
        "extent": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
    },
    inject_mask,
    ["name", "mask_path"],
)


def install_extension() -> None:
    original_tools_for = mcp_server.tools_for
    original_call_tool = mcp_server.call_tool

    def tools_for(mode):
        return [*original_tools_for(mode), INJECT_TOOL]

    def call_tool(ws, name, args):
        if name != TOOL_NAME:
            return original_call_tool(ws, name, args)
        t0 = time.time()
        try:
            with ws.lock:
                result = INJECT_TOOL.handler(ws, args or {})
                notes = ws.take_notes()
            out = ToolOutput("\n".join([result.text, *notes]), is_error=False)
        except (AgentError, ValueError, KeyError, FileNotFoundError, RuntimeError) as exc:
            out = ToolOutput(f"{type(exc).__name__}: {exc}", is_error=True)
        except Exception as exc:  # keep MCP process alive; surface explicit error
            out = ToolOutput(f"internal error {type(exc).__name__}: {exc}", is_error=True)
        _log(ws, name, args or {}, out, time.time() - t0)
        return out

    mcp_server.tools_for = tools_for
    mcp_server.call_tool = call_tool


def main():
    # The official parser and server lifecycle remain in use; only one tool is added.
    install_extension()
    mcp_server.main()


if __name__ == "__main__":
    main()
