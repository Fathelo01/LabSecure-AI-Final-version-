"""
Unit tests for GDPR Article 17 'Right to be Forgotten' & BIPA Biometric Consent.
"""

import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from backend.main import app
from backend.db.schemas import AdminModel, UserModel, GuestModel, UserRole
from backend.api.auth import get_current_admin


@pytest.fixture
def client():
    return TestClient(app)


def test_user_gdpr_erase_requires_superadmin(client):
    """Teachers cannot trigger GDPR erasure (403 Forbidden)."""
    teacher = AdminModel(
        id="teacher_01",
        username="prof_jones",
        password_hash="hash",
        role="teacher",
        created_at=None,
    )
    app.dependency_overrides[get_current_admin] = lambda: teacher
    try:
        res = client.post("/api/users/user_target_123/gdpr-erase")
        assert res.status_code == 403
        assert "Superadmin privilege required" in res.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_user_gdpr_erase_success(client):
    """Superadmins can permanently erase users and purge biometric storage."""
    admin = AdminModel(
        id="admin_01",
        username="root_admin",
        password_hash="hash",
        role="admin",
        created_at=None,
    )
    mock_user = UserModel(
        id="user_123",
        name="Alice Subject",
        student_id="12345678",
        role=UserRole.STUDENT,
        face_encoding_ref="face_photos/user_123/photo.jpg",
    )

    app.dependency_overrides[get_current_admin] = lambda: admin
    try:
        with patch("backend.db.repositories.UserRepository.get_by_id", return_value=mock_user), \
             patch("backend.db.repositories.UserRepository.delete", return_value=True) as mock_del, \
             patch("backend.services.photo_storage.get_photo_storage") as mock_storage, \
             patch("backend.services.face_db_manager.reload_pipeline_database") as mock_reload, \
             patch("backend.db.repositories.EventRepository.create") as mock_event:

            # Erasure must delete the photograph through the storage layer,
            # whichever backend is configured.
            mock_photos = MagicMock()
            mock_photos.delete.return_value = True
            mock_storage.return_value = mock_photos

            res = client.post("/api/users/user_123/gdpr-erase")
            assert res.status_code == 200
            assert res.json()["status"] == "erased"

            mock_photos.delete.assert_called_once()
            mock_del.assert_called_once_with("user_123")
            mock_reload.assert_called_once()
            mock_event.assert_called_once()
    finally:
        app.dependency_overrides.clear()


def test_guest_gdpr_erase_success(client):
    """Superadmins can permanently erase guest passes and purge biometric storage."""
    admin = AdminModel(
        id="admin_01",
        username="root_admin",
        password_hash="hash",
        role="admin",
        created_at=None,
    )
    mock_guest = GuestModel(
        id="guest_999",
        name="Bob Visitor",
        purpose="Audit Meeting",
        sponsor_id="teacher_1",
        face_encoding_ref="face_photos/guests/guest_999/photo.jpg",
    )

    app.dependency_overrides[get_current_admin] = lambda: admin
    try:
        with patch("backend.db.repositories.GuestRepository.get_by_id", return_value=mock_guest), \
             patch("backend.db.repositories.GuestRepository.delete", return_value=True) as mock_del, \
             patch("backend.services.photo_storage.get_photo_storage") as mock_storage, \
             patch("backend.services.face_db_manager.reload_pipeline_database") as mock_reload, \
             patch("backend.db.repositories.EventRepository.create") as mock_event:

            # Erasure must delete the photograph through the storage layer,
            # whichever backend is configured.
            mock_photos = MagicMock()
            mock_photos.delete.return_value = True
            mock_storage.return_value = mock_photos

            res = client.post("/api/guests/guest_999/gdpr-erase")
            assert res.status_code == 200
            assert res.json()["status"] == "erased"

            mock_photos.delete.assert_called_once()
            mock_del.assert_called_once_with("guest_999")
            mock_reload.assert_called_once()
            mock_event.assert_called_once()
    finally:
        app.dependency_overrides.clear()
