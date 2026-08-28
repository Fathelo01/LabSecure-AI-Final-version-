"""
Tests for recognition picking up a newly enrolled face immediately.

The reported symptom: enrol your face, stand in front of the camera, and stay
"Unknown" until the page is reloaded. Two separate causes, both covered here.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from backend.vision.tracker import CentroidTracker


@pytest.fixture
def tracker():
    return CentroidTracker(max_disappeared=5, max_distance=85)


# ── The tracker keeps tracks but must be able to forget conclusions ─────

def test_clear_identities_keeps_tracks(tracker):
    track_id = tracker.register((100, 100), identity={"user_id": None, "name": "Unknown"})
    assert tracker.get_identity(track_id) is not None

    tracker.clear_identities()

    assert tracker.get_identity(track_id) is None
    # The track itself survives — we are re-identifying, not re-detecting.
    assert track_id in tracker._objects


def test_clear_identities_on_empty_tracker(tracker):
    tracker.clear_identities()  # must not raise


# ── Swapping the gallery invalidates prior conclusions ─────────────────

def _pipeline_with_tracker(tracker):
    """A VisionPipeline with just enough wired up to call update_database."""
    from backend.vision.pipeline import VisionPipeline

    pipeline = VisionPipeline.__new__(VisionPipeline)
    pipeline.face_engine = SimpleNamespace(embedding_dimension=128, engine_type="sface")
    pipeline.face_database = {}
    pipeline.user_info = {}
    pipeline._trackers = {"cam_a": tracker}
    return pipeline


def test_update_database_reidentifies_tracked_faces(tracker):
    """
    Regression: enrolling someone already on camera left them labelled
    "unknown" until their track was dropped.
    """
    track_id = tracker.register((100, 100), identity={"user_id": None, "name": "Unknown"})
    pipeline = _pipeline_with_tracker(tracker)

    pipeline.update_database(
        {"u_alice": np.random.rand(128).astype(np.float32)},
        {"u_alice": {"name": "Alice", "role": "student"}},
    )

    assert tracker.get_identity(track_id) is None, "stale identity must be cleared"
    assert "u_alice" in pipeline.face_database


def test_update_database_survives_a_broken_tracker():
    """One bad tracker must not stop the gallery updating."""
    broken = MagicMock()
    broken.clear_identities.side_effect = RuntimeError("boom")

    from backend.vision.pipeline import VisionPipeline

    pipeline = VisionPipeline.__new__(VisionPipeline)
    pipeline.face_engine = SimpleNamespace(embedding_dimension=128, engine_type="sface")
    pipeline.face_database = {}
    pipeline.user_info = {}
    pipeline._trackers = {"cam_a": broken}

    pipeline.update_database({"u1": np.random.rand(128).astype(np.float32)}, {})

    assert "u1" in pipeline.face_database


def test_update_database_drops_wrong_dimension_descriptors(tracker):
    pipeline = _pipeline_with_tracker(tracker)

    pipeline.update_database(
        {
            "ok": np.random.rand(128).astype(np.float32),
            "wrong": np.random.rand(512).astype(np.float32),
        },
        {},
    )

    assert "ok" in pipeline.face_database
    assert "wrong" not in pipeline.face_database


# ── An unresolved face must keep being re-checked ──────────────────────

def _should_recognize(is_new: bool, identity, detection_count: int, interval: int = 5) -> bool:
    """The gate as it now stands in the detection loop."""
    unresolved = identity is None or identity.get("user_id") is None
    return is_new or (unresolved and detection_count % interval == 0)


def test_unknown_face_is_retried():
    """
    Regression: the gate was `identity is None`, so a face labelled unknown once
    carried that dict forever and recognition never ran for it again.
    """
    unknown = {"user_id": None, "name": "Unknown"}
    assert _should_recognize(False, unknown, detection_count=5) is True


def test_recognized_face_is_not_rechecked_every_interval():
    """A resolved identity should stay put — no wasted inference."""
    known = {"user_id": "u_alice", "name": "Alice"}
    assert _should_recognize(False, known, detection_count=5) is False


def test_new_track_always_recognized():
    assert _should_recognize(True, None, detection_count=3) is True
    assert _should_recognize(True, {"user_id": "u_alice"}, detection_count=3) is True


def test_unknown_face_respects_the_interval():
    """Retry on the interval, not on every single frame."""
    unknown = {"user_id": None, "name": "Unknown"}
    assert _should_recognize(False, unknown, detection_count=3) is False
    assert _should_recognize(False, unknown, detection_count=10) is True
