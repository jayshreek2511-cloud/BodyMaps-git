"""
flask-server/services/nninteractive_predictor.py

Talks to a nnInteractive server (local or remote Colab tunnel) via
nnInteractiveRemoteInferenceSession.

Server URL is read from NNINTERACTIVE_SERVER_URL (default: http://127.0.0.1:1527).
API key is read from NN_INTERACTIVE_API_KEY — the client picks it up automatically
from the env, or it can be passed explicitly; both paths are handled below.

CONFIRMED end-to-end on bdmap1 against PanTS_00000001 (2026-08-15):
  - add_point_interaction(coords, include_interaction=True)
      coords = [i, j, k]  -> works, produced 142284 voxels on a test seed.
  - add_bbox_interaction(bbox, include_interaction=True)
      bbox = [[x_lo, x_hi], [y_lo, y_hi], [z_lo, z_hi]]  (per-axis pairs,
      NOT two corner points). Exactly one axis must have size == 1 (a 2D
      box on a single slice) -- size == 0 raises ValueError, and all three
      axes > 1 raises "3D bounding box... not supported by the loaded
      model checkpoint" (this checkpoint is 2D-box-only). Produced 16227
      voxels on a 30x30 test box.

Every box prompt is flattened to zero thickness on whichever axis has the
smallest extent -- see _corners_to_axis_pairs(). This matches a box drawn
on one 2D viewport pane, but has NOT yet been verified against a real
frontend box-drag; verify this once wired up.

Since api_blueprint.py's `_ANALYSIS_SLOTS` semaphore already serializes all
calls into `interactive_segment()`, one shared session with no extra locking
here is safe. Gunicorn is `--workers 1 --threads 8` (single process), so this
module-level cache is correctly shared across every request thread.
"""
from __future__ import annotations

import os

import numpy as np

# Read at import time so the value is stable for the process lifetime.
# flask-server/app.py calls load_dotenv() before any blueprint is imported,
# so NNINTERACTIVE_SERVER_URL is already in os.environ by the time this
# module is first imported.
SERVER_URL: str = os.environ.get("NNINTERACTIVE_SERVER_URL", "http://127.0.0.1:1527")

_session = None
_cached_case_key: str | None = None
_cached_ct_shape: tuple | None = None
_target_buffer: np.ndarray | None = None


def _new_session():
    """Create a fresh nnInteractiveRemoteInferenceSession.

    The client reads NN_INTERACTIVE_API_KEY from os.environ automatically
    (api_key=None triggers the env-var lookup inside the constructor).
    Passing it explicitly here too makes the path unambiguous and allows
    override without restarting the server.

    write_timeout governs how long the HTTP client waits while uploading the
    CT array to the server. A full-res float32 volume (~200 MB) over a Colab
    tunnel can easily take 2–3 minutes, so the default 120 s is too tight.
    set_image_read_timeout governs how long it waits for the server-side
    preprocessing response after the upload completes; 600 s (the client
    default) is already generous but is kept explicit here for clarity.
    """
    from nnInteractive.inference.remote.remote_session import nnInteractiveRemoteInferenceSession
    api_key = os.environ.get("NN_INTERACTIVE_API_KEY")
    write_timeout = float(os.environ.get("NNINTERACTIVE_WRITE_TIMEOUT_SECONDS", "300"))
    set_image_timeout = float(os.environ.get("NNINTERACTIVE_SET_IMAGE_TIMEOUT_SECONDS", "600"))
    return nnInteractiveRemoteInferenceSession(
        server_url=SERVER_URL,
        api_key=api_key or None,  # None → client falls back to its own env lookup
        write_timeout=write_timeout,
        set_image_read_timeout=set_image_timeout,
    )


def _get_session():
    global _session
    if _session is None:
        _session = _new_session()
        if not _session.ping():
            _session = None
            raise RuntimeError(
                f"nninteractive-server not reachable at {SERVER_URL} — "
                "check it's running and that NNINTERACTIVE_SERVER_URL / "
                "NN_INTERACTIVE_API_KEY are set correctly."
            )
    return _session


def _reset_session() -> None:
    """Discard the cached session so the next call creates a fresh one.

    Called when SessionExpiredError is caught (Colab restart / 10 min idle).
    """
    global _session, _cached_case_key, _cached_ct_shape, _target_buffer
    if "_active_prompt_state" in globals():
        globals()["_active_prompt_state"] = None
    try:
        if _session is not None:
            _session.close()
    except Exception:
        pass
    _session = None
    _cached_case_key = None
    _cached_ct_shape = None
    _target_buffer = None


def _ensure_volume_loaded(ct: np.ndarray, case_key: str) -> None:
    global _cached_case_key, _cached_ct_shape, _target_buffer
    session = _get_session()
    if _cached_case_key == case_key and _cached_ct_shape == ct.shape:
        return
    session.set_image(ct[None])
    _target_buffer = np.zeros(ct.shape, dtype=np.uint8)
    session.set_target_buffer(_target_buffer)
    _cached_case_key = case_key
    _cached_ct_shape = ct.shape


def _corners_to_axis_pairs(lo, hi) -> list[list[int]]:
    lo, hi = list(lo), list(hi)
    extents = [hi[d] - lo[d] for d in range(3)]
    flatten_axis = min(range(3), key=lambda d: extents[d])
    pairs = []
    for d in range(3):
        if d == flatten_axis:
            start = lo[d]
            pairs.append([start, start + 1])
        else:
            end = hi[d] if hi[d] > lo[d] else lo[d] + 1
            pairs.append([lo[d], end])
    return pairs


def _predict_legacy(
    ct: np.ndarray,
    case_key: str,
    point_ijk=None,
    box_ijk=None,
    scribble_image=None,
    lasso_image=None,
    interaction_bbox=None,
) -> np.ndarray:
    from nnInteractive.inference.remote.remote_session import SessionExpiredError

    def _run_prompt():
        session = _get_session()
        _ensure_volume_loaded(ct, case_key)
        session.reset_interactions()
        if point_ijk is not None:
            session.add_point_interaction(list(point_ijk), include_interaction=True)
        elif box_ijk is not None:
            lo, hi = box_ijk
            axis_pairs = _corners_to_axis_pairs(lo, hi)
            session.add_bbox_interaction(axis_pairs, include_interaction=True)
        elif scribble_image is not None:
            session.add_scribble_interaction(scribble_image.astype(np.uint8, copy=False), include_interaction=True, interaction_bbox=interaction_bbox)
        elif lasso_image is not None:
            session.add_lasso_interaction(lasso_image.astype(np.uint8, copy=False), include_interaction=True, interaction_bbox=interaction_bbox)
        else:
            raise ValueError("predict() needs a point, box, scribble, or lasso prompt")
        return _target_buffer.copy()

    try:
        return _run_prompt()
    except SessionExpiredError:
        # Colab restarted or the session was idle for longer than
        # idle_timeout_seconds (typically 10 min). Drop the cached session
        # and retry once with a fresh lease.
        print("[nninteractive_predictor] SessionExpiredError — resetting session and retrying once.")
        _reset_session()
        return _run_prompt()  # raises on second failure, caught in advanced_analysis.py


# Browser-token session compatibility. The legacy function above remains the
# exact reset-per-request path for existing clients.
class PromptSessionLost(RuntimeError):
    """The browser expected an accumulated model session that is no longer active."""


_active_prompt_state = None
_session_lock = __import__("threading").RLock()


def _session_expired(exc):
    try:
        from nnInteractive.inference.remote.remote_session import SessionExpiredError
        return isinstance(exc, SessionExpiredError)
    except Exception:
        return False


def _token_matches(token, case_key, segment_label):
    state = _active_prompt_state
    return bool(state and state["token"] == token and state["case_key"] == case_key
                and state["segment_label"] == segment_label)


def session_is_active(token):
    with _session_lock:
        return bool(_active_prompt_state and _active_prompt_state["token"] == token)


def _start_prompt_session(ct, case_key, token, segment_label, baseline=None):
    global _active_prompt_state, _target_buffer, _cached_case_key, _cached_ct_shape
    if _active_prompt_state is not None:
        _reset_session()
    session = _get_session()
    session.set_image(ct[None])
    session.reset_interactions()
    _target_buffer = np.zeros(ct.shape, dtype=np.uint8)
    session.set_target_buffer(_target_buffer)
    _cached_case_key, _cached_ct_shape = case_key, ct.shape
    if baseline is not None:
        session.add_initial_seg_interaction(np.asarray(baseline, dtype=np.uint8), run_prediction=False)
    _active_prompt_state = {"token": token, "case_key": case_key,
                            "segment_label": segment_label, "shape": tuple(ct.shape)}
    return session


def _add_interaction(session, point_ijk=None, box_ijk=None, scribble_image=None,
                     lasso_image=None, interaction_bbox=None, is_positive=True,
                     run_prediction=True):
    if point_ijk is not None:
        session.add_point_interaction(list(point_ijk), include_interaction=bool(is_positive), run_prediction=run_prediction)
    elif box_ijk is not None:
        lo, hi = box_ijk
        session.add_bbox_interaction(_corners_to_axis_pairs(lo, hi), include_interaction=bool(is_positive), run_prediction=run_prediction)
    elif scribble_image is not None:
        session.add_scribble_interaction(np.asarray(scribble_image, dtype=np.uint8),
            include_interaction=bool(is_positive), run_prediction=run_prediction,
            interaction_bbox=interaction_bbox)
    elif lasso_image is not None:
        session.add_lasso_interaction(np.asarray(lasso_image, dtype=np.uint8),
            include_interaction=bool(is_positive), run_prediction=run_prediction,
            interaction_bbox=interaction_bbox)
    else:
        raise ValueError("predict() needs a point, box, scribble, or lasso prompt")


def predict(ct, case_key, point_ijk=None, box_ijk=None, scribble_image=None,
            lasso_image=None, interaction_bbox=None, is_positive=True,
            session_token=None, segment_label=None, expect_session=False,
            inject_baseline=False, initial_seg=None, action="interact"):
    """Run an existing nnInteractive prompt; browser tokens retain state.

    Calls without a token retain the original reset-per-request behavior.
    Baseline injection uses nnInteractiveRemoteInferenceSession's supported API.
    """
    global _active_prompt_state
    if not session_token:
        with _session_lock:
            if _active_prompt_state is not None:
                _reset_session()
            return _predict_legacy(ct, case_key, point_ijk, box_ijk, scribble_image,
                                   lasso_image, interaction_bbox)
    persistent = action != "refine"
    with _session_lock:
        matching = _token_matches(session_token, case_key, segment_label)
        if expect_session and not matching:
            raise PromptSessionLost("The interactive prompt session expired or was replaced.")
        try:
            if matching and persistent:
                session = _get_session()
                if _active_prompt_state["shape"] != tuple(ct.shape):
                    _reset_session()
                    raise PromptSessionLost("The prompt session volume changed.")
            else:
                actual_token = session_token if persistent else "refine:" + session_token
                session = _start_prompt_session(ct, case_key, actual_token,
                    segment_label, initial_seg if inject_baseline else None)
            if matching and persistent and inject_baseline:
                session.reset_interactions()
                session.add_initial_seg_interaction(np.asarray(initial_seg, dtype=np.uint8), run_prediction=False)
            _add_interaction(session, point_ijk, box_ijk, scribble_image,
                lasso_image, interaction_bbox, is_positive=is_positive)
            result = _target_buffer.copy()
            if not persistent:
                _reset_session()
            else:
                _active_prompt_state["updated"] = __import__("time").monotonic()
            return result
        except PromptSessionLost:
            raise
        except Exception as exc:
            _reset_session()
            if _session_expired(exc):
                raise PromptSessionLost("The interactive prompt session expired.") from exc
            raise


def sync_prompt_session(ct, case_key, session_token, segment_label, baseline, interactions):
    """Rebuild a model session after viewer undo/redo prompt-ledger changes."""
    if not session_token:
        raise ValueError("session_token is required")
    with _session_lock:
        try:
            session = _start_prompt_session(ct, case_key, session_token, segment_label, baseline)
            for item in interactions:
                _add_interaction(session, point_ijk=item.get("point_ijk"),
                    box_ijk=item.get("box_ijk"), scribble_image=item.get("scribble_image"),
                    lasso_image=item.get("lasso_image"), interaction_bbox=item.get("interaction_bbox"),
                    is_positive=item.get("is_positive", True), run_prediction=False)
            if interactions:
                session._predict(force_full_refine=True)
            return _target_buffer.copy()
        except Exception as exc:
            _reset_session()
            if _session_expired(exc):
                raise PromptSessionLost("The interactive prompt session expired during sync.") from exc
            raise


def release_prompt_session(session_token, case_key=None, segment_label=None):
    with _session_lock:
        state = _active_prompt_state
        if not state or state["token"] != session_token:
            return False
        if case_key is not None and state["case_key"] != case_key:
            return False
        if segment_label is not None and state["segment_label"] != segment_label:
            return False
        _reset_session()
        return True
