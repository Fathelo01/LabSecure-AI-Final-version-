"""
LabSecure AI v2 — Backup, Restore, and Key Rotation

An encrypted biometric database has a failure mode ordinary backups do not: a
backup you cannot decrypt is indistinguishable from no backup at all. So this
module does three things, and the third is the one that matters:

  1. `create_backup`  — snapshot every collection into one encrypted archive
  2. `restore_backup` — write a snapshot back
  3. `verify_backup`  — restore into a scratch directory and prove a stored
                        biometric template actually decrypts under the current
                        master key

The archive is encrypted with the same AES-256-GCM master key that protects the
templates, which means the key is required to read a backup. That is
deliberate: a backup readable without the key would be a way to exfiltrate
every face template in the building. It also means **losing the master key
loses the backups too** — the key must be stored separately from them.
"""

import json
import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from backend.core.encryption import BiometricEncryptor, record_aad

logger = logging.getLogger(__name__)

BACKUP_FORMAT_VERSION = 1

# Collections that make up a complete deployment. Door state is deliberately
# excluded: it is ephemeral, rebuilt from schedules on startup, and restoring a
# stale unlock would be a security regression.
BACKED_UP_COLLECTIONS = (
    "users",
    "guests",
    "schedules",
    "permissions",
    "rooms",
    "cameras",
    "admins",
    "events",
    "system_state",
)


class BackupError(RuntimeError):
    """Raised when a backup, restore, or verification cannot be completed."""


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return {"__datetime__": obj.isoformat()}
    if hasattr(obj, "value"):          # Enum
        return obj.value
    if isinstance(obj, bytes):
        import base64
        return {"__bytes__": base64.b64encode(obj).decode()}
    raise TypeError(f"Type {type(obj)} is not serializable")


def _json_object_hook(d: dict) -> Any:
    if "__datetime__" in d:
        return datetime.fromisoformat(d["__datetime__"])
    if "__bytes__" in d:
        import base64
        return base64.b64decode(d["__bytes__"])
    return d


# ── Reading and writing the live datastore ─────────────────────

def _read_collection(name: str) -> list[dict]:
    """Read every document in a collection."""
    from backend.db.local_store import get_local_store

    store = get_local_store()

    # Events live in their own indexed table, never the generic document store.
    if name == "events":
        return store.query_events(limit=10_000_000)

    try:
        from backend.db.datastore import get_datastore
        docs = []
        for doc in get_datastore().collection(name).stream():
            data = doc.to_dict() or {}
            data["id"] = doc.id
            docs.append(data)
        return docs
    except Exception as e:
        logger.warning(f"Datastore read failed for '{name}' ({e}); reading the store directly.")
        return store.get_all_documents(name)


def _write_collection(name: str, docs: Iterable[dict], *, into_local_only: bool = False) -> int:
    """Write documents back. Returns the number written."""
    from backend.db.local_store import get_local_store

    docs = list(docs)
    if not into_local_only:
        try:
            from backend.db.datastore import get_datastore
            db = get_datastore()
            written = 0
            for doc in docs:
                doc_id = doc.get("id")
                if not doc_id:
                    continue
                payload = {k: v for k, v in doc.items() if k != "id"}
                db.collection(name).document(doc_id).set(payload)
                written += 1
            return written
        except Exception as e:
            logger.warning(f"Datastore write failed for '{name}' ({e}); writing local store.")

    store = get_local_store()
    if name == "events":
        return store.save_events(docs)

    for doc in docs:
        doc_id = doc.get("id")
        if doc_id:
            store.save_document(name, doc_id, doc)
    return len(docs)


# ── Create ─────────────────────────────────────────────────────

def create_backup(destination: Path, *, collections: Iterable[str] = BACKED_UP_COLLECTIONS) -> dict:
    """
    Write an encrypted archive of the deployment to `destination`.

    Returns a manifest describing what was captured.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    encryptor = BiometricEncryptor()
    created_at = datetime.now(timezone.utc)

    payload: dict[str, Any] = {}
    counts: dict[str, int] = {}
    for name in collections:
        try:
            docs = _read_collection(name)
        except Exception as e:
            raise BackupError(f"Could not read collection '{name}': {e}") from e
        payload[name] = docs
        counts[name] = len(docs)

    manifest = {
        "format_version": BACKUP_FORMAT_VERSION,
        "created_at": created_at.isoformat(),
        "collections": counts,
        "total_documents": sum(counts.values()),
        # Recorded so a restore can warn when the archive came from a different
        # deployment than the one being restored into.
        "deployment_id": os.environ.get("LABSECURE_DEPLOYMENT_ID", "unset"),
    }

    body = json.dumps({"manifest": manifest, "data": payload}, default=_json_default).encode()
    sealed = encryptor.encrypt(body, aad=b"labsecure:backup:v1")

    # The manifest is stored in the clear alongside the ciphertext so an
    # operator can see what an archive contains without the master key. It
    # holds counts and timestamps only — never document contents.
    envelope = {
        "labsecure_backup": BACKUP_FORMAT_VERSION,
        "manifest": manifest,
        "payload": sealed,
    }

    tmp = destination.with_suffix(destination.suffix + ".partial")
    tmp.write_text(json.dumps(envelope), encoding="utf-8")
    if os.name != "nt":
        tmp.chmod(0o600)
    tmp.replace(destination)

    logger.info(
        f"Backup written to {destination} "
        f"({manifest['total_documents']} documents across {len(counts)} collections)."
    )
    return manifest


# ── Read ───────────────────────────────────────────────────────

def read_manifest(archive: Path) -> dict:
    """Return the cleartext manifest of an archive without decrypting it."""
    try:
        envelope = json.loads(Path(archive).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BackupError(f"Could not read archive {archive}: {e}") from e

    if "labsecure_backup" not in envelope:
        raise BackupError(f"{archive} is not a LabSecure backup archive.")
    return envelope.get("manifest", {})


def _open_archive(archive: Path) -> dict:
    """Decrypt an archive and return its {manifest, data} contents."""
    try:
        envelope = json.loads(Path(archive).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BackupError(f"Could not read archive {archive}: {e}") from e

    version = envelope.get("labsecure_backup")
    if version is None:
        raise BackupError(f"{archive} is not a LabSecure backup archive.")
    if version > BACKUP_FORMAT_VERSION:
        raise BackupError(
            f"Archive format v{version} is newer than this build understands "
            f"(v{BACKUP_FORMAT_VERSION}). Upgrade LabSecure before restoring."
        )

    encryptor = BiometricEncryptor()
    try:
        body = encryptor.decrypt(envelope["payload"], aad=b"labsecure:backup:v1")
    except (KeyError, ValueError) as e:
        raise BackupError(
            "Could not decrypt the archive. This almost always means the master key "
            "differs from the one that created it — check LABSECURE_MASTER_KEY. "
            f"({e})"
        ) from e

    return json.loads(body.decode(), object_hook=_json_object_hook)


# ── Restore ────────────────────────────────────────────────────

def restore_backup(
    archive: Path,
    *,
    collections: Optional[Iterable[str]] = None,
    into_local_only: bool = False,
) -> dict:
    """
    Restore an archive into the live datastore.

    Documents are written by id, so this overwrites matching records and leaves
    anything not present in the archive untouched. It is not a destructive
    wipe-and-replace — that would make a partial archive catastrophic.
    """
    contents = _open_archive(Path(archive))
    data = contents.get("data", {})
    wanted = set(collections) if collections else set(data.keys())

    restored: dict[str, int] = {}
    for name, docs in data.items():
        if name not in wanted:
            continue
        restored[name] = _write_collection(name, docs, into_local_only=into_local_only)

    logger.info(f"Restored {sum(restored.values())} documents from {archive}.")
    return {"manifest": contents.get("manifest", {}), "restored": restored}


# ── Verify (the restore drill) ─────────────────────────────────

def verify_backup(archive: Path) -> dict:
    """
    Prove an archive is actually usable.

    Decrypts the archive, restores it into a throwaway SQLite store, and then
    decrypts a real biometric template out of that restored copy under the
    current master key. Passing means the archive plus the key in hand can
    genuinely reconstitute the system; anything less is an untested backup.
    """
    from backend.db.local_store import LocalStore

    result: dict[str, Any] = {
        "archive": str(archive),
        "decrypted": False,
        "documents": 0,
        "templates_checked": 0,
        "templates_ok": 0,
        "problems": [],
    }

    contents = _open_archive(Path(archive))
    result["decrypted"] = True
    result["manifest"] = contents.get("manifest", {})

    data = contents.get("data", {})
    result["documents"] = sum(len(v) for v in data.values())

    scratch = Path(tempfile.mkdtemp(prefix="labsecure-verify-"))
    try:
        store = LocalStore(db_path=scratch / "verify.db")
        for name, docs in data.items():
            if name == "events":
                store.save_events(docs)
                continue
            for doc in docs:
                if doc.get("id"):
                    store.save_document(name, doc["id"], doc)

        encryptor = BiometricEncryptor()

        # Decrypt every stored template out of the *restored* copy.
        for collection in ("users", "guests"):
            for doc in store.get_all_documents(collection):
                payload = doc.get("face_descriptor_encrypted")
                if not payload:
                    continue
                result["templates_checked"] += 1
                doc_id = doc.get("id", "")
                try:
                    encryptor.decrypt(payload, aad=record_aad(collection, doc_id))
                    result["templates_ok"] += 1
                except ValueError as e:
                    result["problems"].append(
                        f"{collection}/{doc_id}: template did not decrypt ({e})"
                    )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    # No templates is not a failure — a system with nobody enrolled yet has
    # nothing to prove. It is a weaker guarantee, so say so separately rather
    # than reporting the archive as unusable.
    result["notes"] = []
    if result["templates_checked"] == 0:
        result["notes"].append(
            "No encrypted biometric templates were present, so decryption could not be "
            "proven end-to-end. The archive restored cleanly, but this is a weaker "
            "guarantee — re-run once someone is enrolled."
        )

    result["ok"] = result["decrypted"] and not result["problems"]
    return result


# ── Key rotation ───────────────────────────────────────────────

def rotate_master_key(new_key_hex: str, *, dry_run: bool = False) -> dict:
    """
    Re-encrypt every stored secret under a new master key.

    Needed for the "we think the key leaked" scenario, which otherwise has no
    answer. Each record is decrypted with the current key and re-sealed with
    the new one, preserving its AAD binding.

    Back up before running this, and keep the old key until the rotation has
    been verified — a record that fails to re-encrypt is left on the old key
    and reported, so a partial rotation is recoverable rather than fatal.
    """
    if len(new_key_hex.strip()) != 64:
        raise BackupError("New master key must be 64 hex characters (32 bytes).")

    try:
        new_key = bytes.fromhex(new_key_hex.strip())
    except ValueError as e:
        raise BackupError(f"New master key is not valid hex: {e}") from e

    old = BiometricEncryptor()
    new = BiometricEncryptor(master_key=new_key)

    summary: dict[str, Any] = {"rotated": 0, "skipped": 0, "failed": [], "dry_run": dry_run}

    targets = (
        ("users", "face_descriptor_encrypted", "biometric"),
        ("guests", "face_descriptor_encrypted", "biometric"),
    )

    for collection, field, purpose in targets:
        for doc in _read_collection(collection):
            doc_id = doc.get("id")
            payload = doc.get(field)
            if not doc_id or not payload:
                summary["skipped"] += 1
                continue

            aad = record_aad(collection, doc_id, purpose)
            try:
                plaintext = old.decrypt(payload, aad=aad)
                resealed = new.encrypt(plaintext, aad=aad)
            except ValueError as e:
                summary["failed"].append(f"{collection}/{doc_id}: {e}")
                continue

            if not dry_run:
                try:
                    _write_collection(collection, [{**doc, field: resealed}])
                except Exception as e:
                    summary["failed"].append(f"{collection}/{doc_id}: write failed ({e})")
                    continue

            summary["rotated"] += 1

    # TOTP secrets are sealed with the same key and must move with it.
    for doc in _read_collection("admins"):
        doc_id = doc.get("id")
        stored = doc.get("totp_secret_encrypted")
        if not doc_id or not stored:
            continue
        aad = record_aad("admins", doc_id, "totp")
        try:
            payload = json.loads(stored)
            secret = old.decrypt(payload, aad=aad)
            resealed = json.dumps(new.encrypt(secret, aad=aad), separators=(",", ":"))
        except (ValueError, TypeError) as e:
            summary["failed"].append(f"admins/{doc_id} (totp): {e}")
            continue

        if not dry_run:
            try:
                _write_collection("admins", [{**doc, "totp_secret_encrypted": resealed}])
            except Exception as e:
                summary["failed"].append(f"admins/{doc_id} (totp): write failed ({e})")
                continue

        summary["rotated"] += 1

    summary["ok"] = not summary["failed"]
    return summary


# ── Unreadable template cleanup ────────────────────────────────

def prune_unreadable_templates(dry_run: bool = True) -> dict:
    """
    Find and clear biometric templates that no longer decrypt.

    A template encrypted under a key you no longer hold is dead weight: it
    cannot authenticate anyone, it keeps the startup integrity check red, and it
    leaves the record looking enrolled when it is not. Clearing it drops the
    person back to "needs enrolment", which is the truth.

    The user record itself is kept — only the biometric fields are cleared. Any
    photograph reference is dropped too, since it is unreadable for the same
    reason.
    """
    from backend.services.photo_storage import get_photo_storage

    summary: dict[str, Any] = {
        "dry_run": dry_run,
        "checked": 0,
        "unreadable": [],
        "cleared": 0,
        "failed": [],
    }

    try:
        photos = get_photo_storage()
    except Exception:
        photos = None

    encryptor = BiometricEncryptor()

    for collection in ("users", "guests"):
        for doc in _read_collection(collection):
            doc_id = doc.get("id")
            payload = doc.get("face_descriptor_encrypted")
            if not doc_id or not payload:
                continue

            summary["checked"] += 1
            try:
                encryptor.decrypt(payload, aad=record_aad(collection, doc_id))
                continue  # Readable — leave it alone.
            except ValueError:
                pass

            summary["unreadable"].append({
                "collection": collection,
                "id": doc_id,
                "name": doc.get("name", "?"),
            })

            if dry_run:
                continue

            photo_ref = doc.get("face_encoding_ref")
            if photo_ref and photos:
                try:
                    photos.delete(photo_ref)
                except Exception as e:
                    logger.debug(f"Could not delete photo {photo_ref}: {e}")

            cleaned = {k: v for k, v in doc.items()
                       if k not in ("face_descriptor_encrypted", "face_descriptor", "face_encoding_ref")}
            try:
                _write_collection(collection, [cleaned])
                summary["cleared"] += 1
            except Exception as e:
                summary["failed"].append(f"{collection}/{doc_id}: {e}")

    summary["ok"] = not summary["failed"]
    return summary
