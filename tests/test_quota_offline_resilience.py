"""
Unit tests for Quota Exhaustion & Offline Fallback Resilience.
Validates that when Firestore is unreachable or daily quota is exceeded,
all repositories and biometric lookups seamlessly function via the local store.
"""

import pytest
from unittest.mock import patch
from google.api_core.exceptions import ResourceExhausted

from backend.db.local_store import get_local_store
from backend.db.schemas import UserModel, UserRole, ScheduleModel, AdminModel, EventCreate, EventType, EventSeverity
from backend.db.repositories import (
    UserRepository,
    ScheduleRepository,
    AdminRepository,
    EventRepository,
    _event_writer,
)
from backend.core.encryption import BiometricEncryptor
import numpy as np


def test_event_repository_ring_buffer_zero_firestore_reads():
    """Live events query should be served directly from in-memory ring buffer without querying Firestore."""
    ev = EventCreate(
        type=EventType.ACCESS_GRANTED,
        user_id="user_test_ring_01",
        camera_id="cam_01",
        severity=EventSeverity.INFO,
        details={"name": "Alice In-Memory"},
    )
    EventRepository.create(ev, flush=False)

    # Calling query should find the event in memory without touching Firestore
    with patch("backend.db.repositories.get_firestore") as mock_firestore:
        results = EventRepository.query(user_id="user_test_ring_01", limit=10)
        assert len(results) >= 1
        assert results[0].user_id == "user_test_ring_01"
        # Verify get_firestore was NOT called because ring buffer had the match!
        mock_firestore.assert_not_called()


def test_user_repository_quota_exhaustion_fallback():
    """When Firestore throws ResourceExhausted (429 Quota Exceeded), UserRepository falls back to LocalStore."""
    local_store = get_local_store()
    test_user_data = {
        "id": "offline_user_99",
        "name": "Offline Survivor",
        "student_id": "99887766",
        "role": "student",
        "active": True,
    }
    local_store.save_document(UserRepository.COLLECTION, "offline_user_99", test_user_data)

    with patch("backend.db.repositories.get_firestore", side_effect=ResourceExhausted("429 Daily quota exceeded")):
        from backend.db.cache import get_cache
        get_cache().clear()

        # 1. get_by_id fallback
        user = UserRepository.get_by_id("offline_user_99")
        assert user is not None
        assert user.name == "Offline Survivor"

        # 2. get_all fallback
        get_cache().clear()
        all_users = UserRepository.get_all(active_only=True)
        assert any(u.id == "offline_user_99" for u in all_users)


def test_biometric_descriptors_offline_decryption(monkeypatch):
    """Biometric recognition database loads and decrypts successfully from local store when Firestore is quota-blocked."""
    monkeypatch.setenv("LABSECURE_MASTER_KEY", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    local_store = get_local_store()
    encryptor = BiometricEncryptor()

    sample_vec = np.random.randn(128).astype(np.float32)
    sample_vec /= np.linalg.norm(sample_vec)
    encrypted_blob = encryptor.encrypt(BiometricEncryptor.serialize_embedding(sample_vec))

    test_doc = {
        "id": "bio_offline_user_01",
        "name": "Biometric Survivor",
        "role": "teacher",
        "face_descriptor_encrypted": encrypted_blob,
    }
    local_store.save_document(UserRepository.COLLECTION, "bio_offline_user_01", test_doc)

    with patch("backend.db.repositories.get_firestore", side_effect=ResourceExhausted("429 Quota Exceeded")):
        from backend.db.cache import get_cache
        get_cache().clear()

        descriptors = UserRepository.get_all_descriptors()
        matched = [d for d in descriptors if d["user_id"] == "bio_offline_user_01"]
        assert len(matched) == 1
        assert len(matched[0]["descriptor"]) == 128
        assert np.isclose(np.linalg.norm(matched[0]["descriptor"]), 1.0, atol=1e-3)


def test_admin_and_schedule_offline_fallback():
    """Login and schedule evaluation continue working seamlessly when Firestore is offline."""
    local_store = get_local_store()

    # Save admin & schedule locally
    admin_hash = AdminRepository.hash_password("masterkey123")
    local_store.save_document(AdminRepository.COLLECTION, "admin_offline", {
        "id": "admin_offline",
        "username": "offline_admin",
        "password_hash": admin_hash,
        "role": "admin",
    })

    local_store.save_document(ScheduleRepository.COLLECTION, "sched_offline", {
        "id": "sched_offline",
        "name": "Offline Telematics Schedule",
        "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
        "start_time": "08:00",
        "end_time": "20:00",
        "roles": ["student", "teacher"],
        "active": True,
    })

    with patch("backend.db.repositories.get_firestore", side_effect=ResourceExhausted("429 Quota Exceeded")):
        from backend.db.cache import get_cache
        get_cache().clear()

        # Admin lookup
        admin = AdminRepository.get_by_username("offline_admin")
        assert admin is not None
        assert AdminRepository.verify_password("masterkey123", admin.password_hash)

        # Schedule lookup
        schedules = ScheduleRepository.get_all(active_only=True)
        assert any(s.id == "sched_offline" for s in schedules)
