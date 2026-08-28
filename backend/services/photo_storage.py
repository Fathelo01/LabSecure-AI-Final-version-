"""
LabSecure AI v2 — Enrollment Photo Storage

Enrollment photographs are stored encrypted, keyed by an opaque reference held
on the user or guest record (`face_encoding_ref`).

Two backends behind one interface:

Photographs live under a configured directory on the appliance itself.
References are relative paths like "faces/<user_id>.enc".
"""

import logging
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class PhotoStorageError(RuntimeError):
    """Raised when a photo cannot be stored or retrieved."""


class PhotoStorage(ABC):
    """Content-addressed blob storage for encrypted enrollment photographs."""

    @abstractmethod
    def save(self, ref: str, data: bytes) -> str:
        """Store `data` at `ref`. Returns the reference."""

    @abstractmethod
    def load(self, ref: str) -> bytes:
        """Return the bytes at `ref`. Raises PhotoStorageError if absent."""

    @abstractmethod
    def delete(self, ref: str) -> bool:
        """Delete `ref`. Returns True if something was removed."""

    @abstractmethod
    def exists(self, ref: str) -> bool:
        """True if `ref` is present."""


class LocalPhotoStorage(PhotoStorage):
    """
    Filesystem-backed storage.

    References are validated against directory traversal before touching disk:
    they arrive from database records, and a record carrying "../../etc/passwd"
    must not be able to read or overwrite anything outside the photo root.
    """

    def __init__(self, root: Optional[Path] = None):
        configured = root or os.environ.get("LABSECURE_PHOTO_DIR") or "backend/db/photos"
        self.root = Path(configured).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, ref: str) -> Path:
        if not ref or not isinstance(ref, str):
            raise PhotoStorageError("Photo reference must be a non-empty string.")

        candidate = (self.root / ref).resolve()
        if not candidate.is_relative_to(self.root):
            raise PhotoStorageError(f"Photo reference escapes the storage root: {ref!r}")
        return candidate

    def save(self, ref: str, data: bytes) -> str:
        path = self._resolve(ref)
        path.parent.mkdir(parents=True, exist_ok=True)

        # Write to a temp file and rename, so a crash mid-write cannot leave a
        # truncated photo that later fails to decrypt.
        tmp = path.with_suffix(path.suffix + ".partial")
        try:
            tmp.write_bytes(data)
            if os.name != "nt":
                tmp.chmod(0o600)
            tmp.replace(path)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise PhotoStorageError(f"Could not write photo {ref}: {e}") from e
        return ref

    def load(self, ref: str) -> bytes:
        path = self._resolve(ref)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            raise PhotoStorageError(f"Photo not found: {ref}")
        except OSError as e:
            raise PhotoStorageError(f"Could not read photo {ref}: {e}") from e

    def delete(self, ref: str) -> bool:
        try:
            path = self._resolve(ref)
        except PhotoStorageError:
            return False
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError as e:
            logger.warning(f"Could not delete photo {ref}: {e}")
            return False

    def exists(self, ref: str) -> bool:
        try:
            return self._resolve(ref).is_file()
        except PhotoStorageError:
            return False


_storage: Optional[PhotoStorage] = None


def get_photo_storage() -> PhotoStorage:
    """
    Return the configured photo store.
    """
    global _storage
    if _storage is None:
        _storage = LocalPhotoStorage()
        logger.info(f"Photo storage: {_storage.root}")
    return _storage


def set_photo_storage(storage: Optional[PhotoStorage]) -> None:
    """Override the backend (tests, and the migration tool)."""
    global _storage
    _storage = storage


# ── Encrypted photo helpers ────────────────────────────────────
#
# BiometricEncryptor.encrypt() returns a dict of base64 fields, not bytes.
# Handing that straight to a storage API silently fails, and handing raw stored
# bytes back to decrypt() raises. Both happened. These helpers own the
# serialization so no call site has to remember the shape.

_PHOTO_MAGIC = b"LSPH1\n"   # Marks a JSON-serialized encrypted payload.


def save_encrypted_photo(ref: str, jpeg_bytes: bytes, aad: Optional[bytes] = None) -> str:
    """Encrypt a photograph and store it."""
    import json

    from backend.core.encryption import BiometricEncryptor

    payload = BiometricEncryptor().encrypt(jpeg_bytes, aad=aad)
    blob = _PHOTO_MAGIC + json.dumps(payload, separators=(",", ":")).encode()
    return get_photo_storage().save(ref, blob)


def load_encrypted_photo(ref: str, aad: Optional[bytes] = None) -> bytes:
    """
    Load and decrypt a photograph.

    Photographs written before encryption worked are stored as plain JPEG. They
    are detected by the absence of the magic prefix and returned as-is, so an
    upgrade does not orphan them.
    """
    import json

    from backend.core.encryption import BiometricEncryptor

    blob = get_photo_storage().load(ref)

    if not blob.startswith(_PHOTO_MAGIC):
        logger.debug(f"Photo {ref} is not encrypted (pre-upgrade record); returning as-is.")
        return blob

    try:
        payload = json.loads(blob[len(_PHOTO_MAGIC):].decode())
    except (ValueError, UnicodeDecodeError) as e:
        raise PhotoStorageError(f"Photo {ref} is malformed: {e}") from e

    try:
        return BiometricEncryptor().decrypt(payload, aad=aad)
    except ValueError as e:
        raise PhotoStorageError(f"Could not decrypt photo {ref}: {e}") from e
