"""
Unit tests for InsightFace Engine and Vectorized Cosine Recognition.
"""

import pytest
import numpy as np
from backend.vision.face_engine import FaceEngine


@pytest.fixture
def engine():
    return FaceEngine(
        provider="cpu",
        recognition_threshold=0.5,
    )


def test_compare_identical_embeddings(engine):
    """Identical embeddings must yield cosine similarity ~ 1.0."""
    emb = np.random.randn(512).astype(np.float32)
    score = engine.compare(emb, emb)
    assert score == pytest.approx(1.0, rel=1e-4)


def test_compare_orthogonal_embeddings(engine):
    """Orthogonal embeddings must yield cosine similarity ~ 0.0."""
    emb1 = np.zeros(512, dtype=np.float32)
    emb2 = np.zeros(512, dtype=np.float32)
    emb1[0] = 1.0
    emb2[1] = 1.0
    score = engine.compare(emb1, emb2)
    assert score == pytest.approx(0.0, abs=1e-5)


def test_vectorized_recognize_finds_best_match(engine):
    """Test that vectorized recognize finds the correct user above threshold."""
    # Create target embedding
    target_emb = np.random.randn(512).astype(np.float32)
    target_emb /= np.linalg.norm(target_emb)

    # Create slightly perturbed version of target (simulating same face across frames)
    noise = np.random.randn(512).astype(np.float32)
    noise /= np.linalg.norm(noise)
    query_emb = target_emb * 0.95 + noise * 0.05
    query_emb /= np.linalg.norm(query_emb)

    # Populate database with decoy faces
    db = {}
    for i in range(20):
        decoy = np.random.randn(512).astype(np.float32)
        db[f"user_{i}"] = decoy / np.linalg.norm(decoy)

    # Insert target as known user
    db["correct_user_id"] = target_emb

    matched_user, score = engine.recognize(query_emb, db)

    assert matched_user == "correct_user_id"
    assert score > 0.8


def test_recognize_below_threshold_returns_none(engine):
    """Recognize should return None if best match is below recognition_threshold."""
    query_emb = np.random.randn(512).astype(np.float32)
    query_emb /= np.linalg.norm(query_emb)

    db = {
        "user_1": -query_emb  # Opposite vector
    }

    matched_user, score = engine.recognize(query_emb, db)
    assert matched_user is None
