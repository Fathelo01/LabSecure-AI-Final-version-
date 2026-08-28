"""
Tests for backup, restore, verification, and key rotation.

These run entirely against an isolated SQLite store, so they never touch a
live deployment.
"""

import json
from unittest.mock import patch

import numpy as np
import pytest

from backend.core.encryption import BiometricEncryptor, record_aad
from backend.db.local_store import LocalStore
from backend.services import backup as backup_mod
from backend.services.backup import (
    BackupError,
    create_backup,
    read_manifest,
    restore_backup,
    rotate_master_key,
    verify_backup,
)


@pytest.fixture
def isolated_store(tmp_path, monkeypatch):
    """An isolated SQLite store standing in for the whole datastore."""
    from backend.db.datastore import reset_datastore

    store = LocalStore(db_path=tmp_path / "live.db")
    monkeypatch.setattr("backend.db.local_store.get_local_store", lambda: store)
    monkeypatch.setattr("backend.db.local_store._local_store", store)

    # The datastore client caches whichever store it was constructed with.
    reset_datastore()
    monkeypatch.setattr(
        "backend.db.document_store.DocumentStore.__init__",
        lambda self, s=None: setattr(self, "_store", store),
    )
    yield store
    reset_datastore()


@pytest.fixture
def seeded(isolated_store):
    """Two users with real AAD-bound templates, plus supporting records."""
    enc = BiometricEncryptor()
    for uid, name in (("u_alice", "Alice"), ("u_bob", "Bob")):
        template = np.random.rand(128).astype(np.float32)
        payload = enc.encrypt(
            BiometricEncryptor.serialize_embedding(template),
            aad=record_aad("users", uid),
        )
        isolated_store.save_document("users", uid, {
            "id": uid, "name": name, "active": True,
            "face_descriptor_encrypted": payload,
        })

    isolated_store.save_document("rooms", "room_a", {"id": "room_a", "name": "Lab A"})
    isolated_store.save_document("schedules", "sch_1", {
        "id": "sch_1", "name": "Networks", "room_id": "room_a",
        "days": ["monday"], "start_time": "08:00", "end_time": "10:00",
    })
    return isolated_store


# ── Create ─────────────────────────────────────────────────────

def test_backup_captures_all_collections(seeded, tmp_path):
    manifest = create_backup(tmp_path / "b.lsb")

    assert manifest["collections"]["users"] == 2
    assert manifest["collections"]["rooms"] == 1
    assert manifest["collections"]["schedules"] == 1
    assert manifest["total_documents"] == 4
    assert (tmp_path / "b.lsb").exists()


def test_archive_body_is_encrypted(seeded, tmp_path):
    """Names must not be readable without the master key."""
    archive = tmp_path / "b.lsb"
    create_backup(archive)

    raw = archive.read_text()
    assert "Alice" not in raw
    assert "u_alice" not in raw
    # The manifest stays in the clear — counts only, never contents.
    assert "total_documents" in raw


def test_manifest_readable_without_decrypting(seeded, tmp_path):
    create_backup(tmp_path / "b.lsb")
    manifest = read_manifest(tmp_path / "b.lsb")

    assert manifest["total_documents"] == 4
    assert "created_at" in manifest


def test_archive_permissions_are_owner_only(seeded, tmp_path):
    archive = tmp_path / "b.lsb"
    create_backup(archive)
    assert oct(archive.stat().st_mode)[-3:] == "600"


# ── Verify — the restore drill ─────────────────────────────────

def test_verify_passes_on_a_good_archive(seeded, tmp_path):
    archive = tmp_path / "b.lsb"
    create_backup(archive)

    result = verify_backup(archive)

    assert result["ok"] is True
    assert result["decrypted"] is True
    assert result["templates_checked"] == 2
    assert result["templates_ok"] == 2
    assert result["problems"] == []


def test_verify_fails_under_a_different_master_key(seeded, tmp_path):
    """The whole point: an archive you cannot decrypt must report FAIL."""
    archive = tmp_path / "b.lsb"
    create_backup(archive)

    wrong_key = bytes.fromhex(BiometricEncryptor.generate_master_key())
    with patch.object(
        backup_mod, "BiometricEncryptor", lambda *a, **k: BiometricEncryptor(master_key=wrong_key)
    ):
        with pytest.raises(BackupError, match="master key"):
            verify_backup(archive)


def test_verify_flags_a_tampered_template(seeded, tmp_path):
    """A template swapped between records must be caught by the drill."""
    alice = seeded.get_document("users", "u_alice")
    seeded.save_document("users", "u_bob", {
        **seeded.get_document("users", "u_bob"),
        # Bob's record now carries Alice's ciphertext.
        "face_descriptor_encrypted": alice["face_descriptor_encrypted"],
    })

    archive = tmp_path / "b.lsb"
    create_backup(archive)
    result = verify_backup(archive)

    assert result["ok"] is False
    assert any("u_bob" in p for p in result["problems"])


def test_verify_rejects_unparseable_junk(tmp_path):
    junk = tmp_path / "notes.txt"
    junk.write_text("not a backup")

    with pytest.raises(BackupError, match="Could not read archive"):
        verify_backup(junk)


def test_verify_rejects_valid_json_that_is_not_an_archive(tmp_path):
    """Readable JSON without the archive marker must still be refused."""
    impostor = tmp_path / "config.json"
    impostor.write_text(json.dumps({"some": "other file"}))

    with pytest.raises(BackupError, match="not a LabSecure backup"):
        verify_backup(impostor)


def test_verify_rejects_a_missing_file(tmp_path):
    with pytest.raises(BackupError, match="Could not read archive"):
        verify_backup(tmp_path / "does-not-exist.lsb")


def test_verify_rejects_a_future_format(seeded, tmp_path):
    archive = tmp_path / "b.lsb"
    create_backup(archive)

    envelope = json.loads(archive.read_text())
    envelope["labsecure_backup"] = 99
    archive.write_text(json.dumps(envelope))

    with pytest.raises(BackupError, match="newer than this build"):
        verify_backup(archive)


# ── Restore ────────────────────────────────────────────────────

def test_restore_brings_back_deleted_records(seeded, tmp_path):
    archive = tmp_path / "b.lsb"
    create_backup(archive)

    seeded.delete_document("users", "u_alice")
    assert seeded.get_document("users", "u_alice") is None

    restore_backup(archive, into_local_only=True)

    restored = seeded.get_document("users", "u_alice")
    assert restored is not None
    assert restored["name"] == "Alice"


def test_restored_template_still_decrypts(seeded, tmp_path):
    archive = tmp_path / "b.lsb"
    create_backup(archive)
    seeded.delete_document("users", "u_alice")
    restore_backup(archive, into_local_only=True)

    doc = seeded.get_document("users", "u_alice")
    plaintext = BiometricEncryptor().decrypt(
        doc["face_descriptor_encrypted"], aad=record_aad("users", "u_alice")
    )
    assert len(BiometricEncryptor.deserialize_embedding(plaintext)) == 128


def test_restore_can_target_specific_collections(seeded, tmp_path):
    archive = tmp_path / "b.lsb"
    create_backup(archive)

    seeded.delete_document("users", "u_alice")
    seeded.delete_document("rooms", "room_a")

    restore_backup(archive, collections=["rooms"], into_local_only=True)

    assert seeded.get_document("rooms", "room_a") is not None
    assert seeded.get_document("users", "u_alice") is None


def test_restore_leaves_unrelated_records_alone(seeded, tmp_path):
    """Restore merges by id; it is not a destructive wipe-and-replace."""
    archive = tmp_path / "b.lsb"
    create_backup(archive)

    seeded.save_document("users", "u_carol", {"id": "u_carol", "name": "Carol"})
    restore_backup(archive, into_local_only=True)

    assert seeded.get_document("users", "u_carol") is not None


# ── Key rotation ───────────────────────────────────────────────

def test_rotation_reencrypts_under_the_new_key(seeded):
    new_key_hex = BiometricEncryptor.generate_master_key()

    summary = rotate_master_key(new_key_hex)

    assert summary["ok"] is True
    assert summary["rotated"] == 2

    new_enc = BiometricEncryptor(master_key=bytes.fromhex(new_key_hex))
    doc = seeded.get_document("users", "u_alice")
    plaintext = new_enc.decrypt(
        doc["face_descriptor_encrypted"], aad=record_aad("users", "u_alice")
    )
    assert len(BiometricEncryptor.deserialize_embedding(plaintext)) == 128


def test_rotated_records_no_longer_open_with_the_old_key(seeded):
    new_key_hex = BiometricEncryptor.generate_master_key()
    rotate_master_key(new_key_hex)

    old_enc = BiometricEncryptor()
    doc = seeded.get_document("users", "u_alice")
    with pytest.raises(ValueError):
        old_enc.decrypt(doc["face_descriptor_encrypted"], aad=record_aad("users", "u_alice"))


def test_rotation_preserves_aad_binding(seeded):
    """Re-sealed records must stay bound to their own record id."""
    new_key_hex = BiometricEncryptor.generate_master_key()
    rotate_master_key(new_key_hex)

    new_enc = BiometricEncryptor(master_key=bytes.fromhex(new_key_hex))
    doc = seeded.get_document("users", "u_alice")
    with pytest.raises(ValueError):
        new_enc.decrypt(doc["face_descriptor_encrypted"], aad=record_aad("users", "u_bob"))


def test_dry_run_changes_nothing(seeded):
    before = seeded.get_document("users", "u_alice")["face_descriptor_encrypted"]

    summary = rotate_master_key(BiometricEncryptor.generate_master_key(), dry_run=True)

    assert summary["dry_run"] is True
    assert summary["rotated"] == 2
    assert seeded.get_document("users", "u_alice")["face_descriptor_encrypted"] == before


@pytest.mark.parametrize("bad", ["", "tooshort", "z" * 64, "ab" * 40])
def test_rotation_rejects_a_malformed_key(seeded, bad):
    with pytest.raises(BackupError):
        rotate_master_key(bad)
