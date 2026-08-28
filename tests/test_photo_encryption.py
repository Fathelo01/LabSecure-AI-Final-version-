"""
End-to-end tests for encrypted enrollment-photo storage and retrieval.

These now exercise the real storage path. The previous versions mocked the
storage blob to return the encryptor's *dict* directly, which meant they passed
while the production path — where storage returns bytes — was broken in both
directions: `upload_from_string` received a dict and threw, and `decrypt`
received raw bytes and threw. Nothing encrypted was ever successfully stored.
"""

import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

from backend.main import app
from backend.api.auth import get_current_admin
from backend.core.encryption import record_aad
from backend.db.schemas import AdminModel, UserModel, GuestModel, UserRole
from backend.services.photo_storage import (
    LocalPhotoStorage,
    PhotoStorageError,
    load_encrypted_photo,
    save_encrypted_photo,
    set_photo_storage,
)

SAMPLE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01mock_jpeg_payload"

ADMIN = AdminModel(id="admin_01", username="root_admin", password_hash="hash", role="admin")


@pytest.fixture
def storage(tmp_path, monkeypatch):
    """A real filesystem store rooted in a temp directory."""
    monkeypatch.setenv(
        "LABSECURE_MASTER_KEY",
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    store = LocalPhotoStorage(root=tmp_path / "photos")
    set_photo_storage(store)
    yield store
    set_photo_storage(None)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def as_admin():
    app.dependency_overrides[get_current_admin] = lambda: ADMIN
    yield
    app.dependency_overrides.clear()


# ── The storage layer itself ───────────────────────────────────

def test_encrypted_photo_round_trips(storage):
    ref = "faces/user_1.enc"
    aad = record_aad("users", "user_1", "photo")

    save_encrypted_photo(ref, SAMPLE_JPEG, aad=aad)

    assert load_encrypted_photo(ref, aad=aad) == SAMPLE_JPEG


def test_stored_bytes_are_not_the_plaintext(storage):
    """Regression: the encrypted payload must actually reach disk as bytes."""
    ref = "faces/user_1.enc"
    save_encrypted_photo(ref, SAMPLE_JPEG, aad=record_aad("users", "user_1", "photo"))

    raw = storage.load(ref)
    assert isinstance(raw, bytes)
    assert SAMPLE_JPEG not in raw


def test_photo_is_bound_to_its_record(storage):
    """A photo copied onto another user's record must not decrypt."""
    ref = "faces/user_1.enc"
    save_encrypted_photo(ref, SAMPLE_JPEG, aad=record_aad("users", "user_1", "photo"))

    with pytest.raises(PhotoStorageError, match="Could not decrypt"):
        load_encrypted_photo(ref, aad=record_aad("users", "user_2", "photo"))


def test_pre_upgrade_plaintext_photos_still_load(storage):
    """Photos written before encryption worked must not be orphaned."""
    storage.save("faces/legacy.jpg", SAMPLE_JPEG)

    assert load_encrypted_photo("faces/legacy.jpg") == SAMPLE_JPEG


def test_missing_photo_raises(storage):
    with pytest.raises(PhotoStorageError, match="not found"):
        load_encrypted_photo("faces/nope.enc")


def test_delete_removes_the_file(storage):
    ref = "faces/user_1.enc"
    save_encrypted_photo(ref, SAMPLE_JPEG)
    assert storage.exists(ref)

    assert storage.delete(ref) is True
    assert storage.exists(ref) is False
    assert storage.delete(ref) is False


@pytest.mark.parametrize("evil", ["../../../etc/passwd", "/etc/passwd", "a/../../../../tmp/x"])
def test_directory_traversal_is_rejected(storage, evil):
    """References come from database records and must not escape the root."""
    with pytest.raises(PhotoStorageError, match="escapes the storage root"):
        storage.save(evil, b"pwned")


def test_files_are_owner_only(storage):
    import os

    ref = "faces/user_1.enc"
    save_encrypted_photo(ref, SAMPLE_JPEG)
    path = storage._resolve(ref)
    if os.name != "nt":
        assert oct(path.stat().st_mode)[-3:] == "600"


# ── Through the API ────────────────────────────────────────────

def test_user_photo_retrieved_by_admin(client, storage, as_admin):
    user = UserModel(
        id="user_enc_01", name="Charlie Subject", student_id="87654321",
        role=UserRole.STUDENT, face_encoding_ref="faces/user_enc_01.enc",
    )
    save_encrypted_photo(
        user.face_encoding_ref, SAMPLE_JPEG,
        aad=record_aad("users", user.id, "photo"),
    )

    with patch("backend.db.repositories.UserRepository.get_by_id", return_value=user):
        res = client.get("/api/users/user_enc_01/photo")

    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert res.content == SAMPLE_JPEG


def test_guest_photo_retrieved_by_admin(client, storage, as_admin):
    guest = GuestModel(
        id="guest_enc_02", name="Visitor Dana",
        purpose="Site tour", sponsor_id="user_1",
        face_encoding_ref="faces/guest_enc_02.enc",
    )
    save_encrypted_photo(
        guest.face_encoding_ref, SAMPLE_JPEG,
        aad=record_aad("guests", guest.id, "photo"),
    )

    with patch("backend.db.repositories.GuestRepository.get_by_id", return_value=guest):
        res = client.get("/api/guests/guest_enc_02/photo")

    assert res.status_code == 200
    assert res.content == SAMPLE_JPEG


def test_missing_photo_returns_404(client, storage, as_admin):
    user = UserModel(
        id="user_enc_01", name="Charlie", student_id="1",
        role=UserRole.STUDENT, face_encoding_ref="faces/absent.enc",
    )
    with patch("backend.db.repositories.UserRepository.get_by_id", return_value=user):
        res = client.get("/api/users/user_enc_01/photo")

    assert res.status_code == 404


def test_photo_requires_authentication(client, storage):
    """No dependency override here — the endpoint must refuse."""
    res = client.get("/api/users/user_enc_01/photo")
    assert res.status_code == 401
