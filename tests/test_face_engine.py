"""
Unit tests for Commercial FaceEngine (OpenCV YuNet + SFace Apache 2.0).
"""

import pytest
import numpy as np
from backend.vision.face_engine import FaceEngine


@pytest.fixture
def engine():
    eng = FaceEngine(
        engine_type="sface",
        provider="cpu",
        recognition_threshold=0.38,
    )
    eng.initialize()
    return eng


def test_embedding_dimension_property(engine):
    """SFace engine must report 128-d embedding dimension, InsightFace must report 512-d."""
    assert engine.embedding_dimension == 128

    insight_engine = FaceEngine(engine_type="insightface")
    assert insight_engine.embedding_dimension == 512


def test_compare_identical_embeddings(engine):
    """Identical 128-d embeddings must yield cosine similarity ~ 1.0."""
    emb = np.random.randn(128).astype(np.float32)
    score = engine.compare(emb, emb)
    assert score == pytest.approx(1.0, rel=1e-4)


def test_compare_orthogonal_embeddings(engine):
    """Orthogonal embeddings must yield cosine similarity ~ 0.0."""
    emb1 = np.zeros(128, dtype=np.float32)
    emb2 = np.zeros(128, dtype=np.float32)
    emb1[0] = 1.0
    emb2[1] = 1.0
    score = engine.compare(emb1, emb2)
    assert score == pytest.approx(0.0, abs=1e-5)


def test_dimension_mismatch_returns_zero(engine):
    """Mismatching embedding shapes (e.g. 128 vs 512) return 0.0 without crashing."""
    emb128 = np.random.randn(128).astype(np.float32)
    emb512 = np.random.randn(512).astype(np.float32)
    assert engine.compare(emb128, emb512) == 0.0


def test_vectorized_recognize_finds_best_match(engine):
    """Test that vectorized recognize finds the correct user in 128-d SFace space."""
    target_emb = np.random.randn(128).astype(np.float32)
    target_emb /= np.linalg.norm(target_emb)

    # Perturb target slightly
    noise = np.random.randn(128).astype(np.float32)
    noise /= np.linalg.norm(noise)
    query_emb = target_emb * 0.95 + noise * 0.05
    query_emb /= np.linalg.norm(query_emb)

    # Decoys
    db = {}
    for i in range(25):
        decoy = np.random.randn(128).astype(np.float32)
        db[f"user_{i}"] = decoy / np.linalg.norm(decoy)

    db["correct_user_id"] = target_emb

    matched_user, score = engine.recognize(query_emb, db)

    assert matched_user == "correct_user_id"
    assert score > 0.8


def test_recognize_below_threshold_returns_none(engine):
    """Recognize should return None if best match is below recognition_threshold."""
    query_emb = np.random.randn(128).astype(np.float32)
    query_emb /= np.linalg.norm(query_emb)

    db = {
        "user_1": -query_emb
    }

    matched_user, score = engine.recognize(query_emb, db)
    assert matched_user is None


def test_detect_blank_frame_returns_empty(engine):
    """Blank/black frame detection should return an empty list gracefully."""
    blank = np.zeros((480, 640, 3), dtype=np.uint8)
    results = engine.detect(blank)
    assert isinstance(results, list)
    assert len(results) == 0
