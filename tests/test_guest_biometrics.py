"""
Unit tests for Guest Biometrics integration with the Vision Pipeline & Repositories.
"""

import pytest
import numpy as np
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

from backend.db.repositories import GuestRepository
from backend.core.encryption import BiometricEncryptor
from backend.vision.pipeline import VisionPipeline


@pytest.fixture
def encryptor():
    test_key = b"0123456789abcdef0123456789abcdef"
    return BiometricEncryptor(master_key=test_key)


def test_guest_repository_get_all_descriptors(encryptor, monkeypatch):
    """Test loading and decrypting active guest face descriptors."""
    monkeypatch.setenv("LABSECURE_MASTER_KEY", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    test_encryptor = BiometricEncryptor()
    guest_emb_128 = np.random.randn(128).astype(np.float32)
    serialized = BiometricEncryptor.serialize_embedding(guest_emb_128)
    encrypted_payload = test_encryptor.encrypt(serialized)

    from backend.utils.sim_clock import sim_clock
    sim_clock.reset()
    now = sim_clock.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    future = now + timedelta(hours=4)
    past = now - timedelta(hours=2)

    doc_active = MagicMock()
    doc_active.id = "guest_active_01"
    doc_active.to_dict.return_value = {
        "name": "Active Guest",
        "valid_until": future,
        "revoked": False,
        "face_descriptor_encrypted": encrypted_payload,
    }

    doc_expired = MagicMock()
    doc_expired.id = "guest_expired_02"
    doc_expired.to_dict.return_value = {
        "name": "Expired Guest",
        "valid_until": past,
        "revoked": False,
        "face_descriptor_encrypted": encrypted_payload,
    }

    with patch("backend.db.repositories.get_firestore") as mock_fs:
        mock_col = MagicMock()
        mock_fs.return_value.collection.return_value = mock_col
        mock_col.where.return_value.stream.return_value = [doc_active, doc_expired]

        with patch("backend.db.repositories.get_cache") as mock_cache:
            mock_cache.return_value.get.return_value = None  # Force fresh fetch
            
            descriptors = GuestRepository.get_all_descriptors(active_only=True)

            assert len(descriptors) == 1
            assert descriptors[0]["user_id"] == "guest_active_01"
            assert descriptors[0]["name"] == "Active Guest"
            assert descriptors[0]["role"] == "guest"
            assert descriptors[0]["is_guest"] is True
            assert len(descriptors[0]["descriptor"]) == 128
            np.testing.assert_allclose(descriptors[0]["descriptor"], guest_emb_128, rtol=1e-5)


def test_pipeline_update_database_accepts_128d_guests():
    """Test that VisionPipeline.update_database cleanly accepts 128-d guest and user embeddings."""
    pipeline = VisionPipeline.__new__(VisionPipeline)
    pipeline.face_engine = MagicMock()
    pipeline.face_engine.embedding_dimension = 128
    pipeline.face_engine.engine_type = "sface"
    pipeline.face_database = {}
    pipeline.user_info = {}

    user_emb = np.random.randn(128).astype(np.float32)
    guest_emb = np.random.randn(128).astype(np.float32)

    db_input = {
        "user_01": user_emb,
        "guest_01": guest_emb,
        "bad_dim_user": np.random.randn(512).astype(np.float32),  # Should be skipped
    }
    user_info_input = {
        "user_01": {"name": "Alice", "role": "student", "is_guest": False},
        "guest_01": {"name": "Bob Guest", "role": "guest", "is_guest": True},
    }

    pipeline.update_database(db_input, user_info_input)

    assert "user_01" in pipeline.face_database
    assert "guest_01" in pipeline.face_database
    assert "bad_dim_user" not in pipeline.face_database
    assert len(pipeline.face_database) == 2
