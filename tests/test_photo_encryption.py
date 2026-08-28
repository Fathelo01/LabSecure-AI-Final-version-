"""
Unit tests for end-to-end raw biometric photo encryption and authenticated retrieval.
"""

import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from backend.main import app
from backend.db.schemas import AdminModel, UserModel, GuestModel, UserRole
from backend.api.auth import get_current_admin
from backend.core.encryption import BiometricEncryptor


@pytest.fixture
def client():
    return TestClient(app)


def test_user_photo_authenticated_decryption(client, monkeypatch):
    """Encrypted photo storage blobs must be decrypted when retrieved by authenticated admins."""
    monkeypatch.setenv("LABSECURE_MASTER_KEY", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    encryptor = BiometricEncryptor()

    sample_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01mock_jpeg_payload"
    encrypted_blob_data = encryptor.encrypt(sample_jpeg)

    admin = AdminModel(
        id="admin_01",
        username="root_admin",
        password_hash="hash",
        role="admin",
        created_at=None,
    )
    mock_user = UserModel(
        id="user_enc_01",
        name="Charlie Subject",
        student_id="87654321",
        role=UserRole.STUDENT,
        face_encoding_ref="face_photos/user_enc_01/photo.enc",
    )

    app.dependency_overrides[get_current_admin] = lambda: admin
    try:
        with patch("backend.db.repositories.UserRepository.get_by_id", return_value=mock_user), \
             patch("backend.db.firebase_client.get_storage_bucket") as mock_bucket:

            mock_blob = MagicMock()
            mock_blob.exists.return_value = True
            mock_blob.download_as_bytes.return_value = encrypted_blob_data
            mock_bucket.return_value.blob.return_value = mock_blob

            res = client.get("/api/users/user_enc_01/photo")
            assert res.status_code == 200
            assert res.headers["content-type"] == "image/jpeg"
            assert res.content == sample_jpeg
    finally:
        app.dependency_overrides.clear()


def test_guest_photo_authenticated_decryption(client, monkeypatch):
    """Encrypted guest photo storage blobs must be decrypted when retrieved by authenticated admins."""
    monkeypatch.setenv("LABSECURE_MASTER_KEY", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    encryptor = BiometricEncryptor()

    sample_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01mock_guest_jpeg_payload"
    encrypted_blob_data = encryptor.encrypt(sample_jpeg)

    admin = AdminModel(
        id="admin_01",
        username="root_admin",
        password_hash="hash",
        role="admin",
        created_at=None,
    )
    mock_guest = GuestModel(
        id="guest_enc_02",
        name="Diana Visitor",
        purpose="Guest",
        sponsor_id="teacher_1",
        face_encoding_ref="face_photos/guests/guest_enc_02/photo.enc",
    )

    app.dependency_overrides[get_current_admin] = lambda: admin
    try:
        with patch("backend.db.repositories.GuestRepository.get_by_id", return_value=mock_guest), \
             patch("backend.db.firebase_client.get_storage_bucket") as mock_bucket:

            mock_blob = MagicMock()
            mock_blob.exists.return_value = True
            mock_blob.download_as_bytes.return_value = encrypted_blob_data
            mock_bucket.return_value.blob.return_value = mock_blob

            res = client.get("/api/guests/guest_enc_02/photo")
            assert res.status_code == 200
            assert res.headers["content-type"] == "image/jpeg"
            assert res.content == sample_jpeg
    finally:
        app.dependency_overrides.clear()
