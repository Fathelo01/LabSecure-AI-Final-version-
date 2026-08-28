"""
LabSecure AI v2 — AES-256-GCM Encryption Utility
Encrypts and decrypts biometric face encodings for secure storage at rest.
"""

import os
import sys
import base64
import binascii
import hashlib
import hmac
import logging
import secrets
from pathlib import Path
from typing import Optional

from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes

logger = logging.getLogger(__name__)


def _load_key_from_windows_registry() -> Optional[str]:
    """
    Fallback for Windows: read LABSECURE_MASTER_KEY from the user's registry
    (HKCU\\Environment). Needed because processes launched from a terminal that
    predates `setx` / SetEnvironmentVariable won't have the var in os.environ.
    """
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, "LABSECURE_MASTER_KEY")
            return value or None
    except OSError:
        return None


# Primary on-disk key location. This directory is a mounted volume in the
# Docker deployment so the key survives container recreation — a regenerated
# key makes every stored biometric template permanently undecryptable.
_KEY_DIR = Path(os.environ.get("LABSECURE_KEY_DIR") or (Path(__file__).parent / "keys"))
_KEY_FILE = _KEY_DIR / ".master.key"

# Where the key lived before it was moved into a mountable directory. Still
# read so existing installations keep working after an upgrade.
_LEGACY_KEY_FILE = Path(__file__).parent / ".master.key"


def _read_key_file(path: Path) -> Optional[str]:
    try:
        if path.exists():
            saved = path.read_text(encoding="utf-8").strip()
            if len(saved) == 64:
                return saved
            logger.warning(f"Ignoring malformed master key at {path} (expected 64 hex chars)")
    except OSError as e:
        logger.warning(f"Could not read master key at {path}: {e}")
    return None


def _load_or_create_master_key() -> bytes:
    """
    Load or generate the 32-byte AES-256 master key in priority order:
    1. LABSECURE_MASTER_KEY environment variable (64-char hex)
    2. Windows Registry HKCU\\Environment
    3. Persistent key file in the key directory (or its pre-upgrade location)
    4. Auto-generated cryptographically secure 256-bit key
    """
    # 1. Environment variable
    env_key = os.environ.get("LABSECURE_MASTER_KEY")
    if env_key and len(env_key.strip()) == 64:
        return bytes.fromhex(env_key.strip())

    # 2. Windows registry
    reg_key = _load_key_from_windows_registry()
    if reg_key and len(reg_key.strip()) == 64:
        return bytes.fromhex(reg_key.strip())

    # 3. Persistent key file — current location, then the legacy one.
    saved_key = _read_key_file(_KEY_FILE)
    if saved_key:
        return bytes.fromhex(saved_key)

    legacy_key = _read_key_file(_LEGACY_KEY_FILE)
    if legacy_key:
        # Migrate it into the mountable directory so the next container
        # recreation does not lose it, but keep the original as a safety net.
        try:
            _KEY_DIR.mkdir(parents=True, exist_ok=True)
            _KEY_FILE.write_text(legacy_key, encoding="utf-8")
            if sys.platform != "win32":
                _KEY_FILE.chmod(0o600)
            logger.info(f"Migrated master key from {_LEGACY_KEY_FILE} to {_KEY_FILE}")
        except OSError as e:
            logger.warning(f"Could not migrate master key to {_KEY_FILE}: {e}")
        return bytes.fromhex(legacy_key)

    # 4. Auto-generate secure 256-bit key and save with restricted permissions
    new_key_hex = secrets.token_hex(32)
    try:
        _KEY_DIR.mkdir(parents=True, exist_ok=True)
        _KEY_FILE.write_text(new_key_hex, encoding="utf-8")
        if sys.platform != "win32":
            _KEY_FILE.chmod(0o600)
        logger.warning(
            f"Generated a NEW biometric master key at {_KEY_FILE}. "
            "Back this file up now — without it, every enrolled face template "
            "becomes permanently unrecoverable."
        )
    except OSError as e:
        logger.error(
            f"Could not persist master key ({e}). Falling back to an in-memory key — "
            "all biometric data written in this process will be unreadable after restart."
        )

    return bytes.fromhex(new_key_hex)


def record_aad(collection: str, record_id: str, field: str = "biometric") -> bytes:
    """
    Build the associated-data tag that binds a ciphertext to one record.

    Encrypting a face template with `record_aad("users", user.id)` means the
    stored ciphertext only decrypts under that exact identity — copying it onto
    another user's document makes the GCM tag fail, which blocks the template
    substitution attack (enrol as yourself, paste your template onto someone
    with wider door access).
    """
    return f"labsecure:v2:{collection}:{record_id}:{field}".encode("utf-8")


class BiometricEncryptor:
    """
    AES-256-GCM encryption for biometric data.
    
    Usage:
        encryptor = BiometricEncryptor()
        payload = encryptor.encrypt(face_embedding_bytes)
        # payload is a dict safe for storage
        
        original = encryptor.decrypt(payload)
    """

    NONCE_SIZE = 12   # 96-bit nonce (recommended for GCM)
    KEY_SIZE = 32     # 256-bit key
    TAG_SIZE = 16     # 128-bit authentication tag

    # Payload format version.
    #   1 — no associated data; ciphertext is not bound to its record.
    #   2 — optional AAD binds the ciphertext to a record identity, so a
    #       template cannot be copied from one user's record onto another's.
    CURRENT_VERSION = 2

    def __init__(self, master_key: Optional[bytes] = None):
        """
        Initialize with a master key.
        
        Args:
            master_key: 32-byte key. If None, resolves key automatically.
        """
        if master_key:
            self._master_key = master_key
        else:
            self._master_key = _load_or_create_master_key()

        if len(self._master_key) != self.KEY_SIZE:
            raise ValueError(f"Master key must be exactly {self.KEY_SIZE} bytes (got {len(self._master_key)})")

    def _derive_key(self, salt: bytes) -> bytes:
        """Derive an encryption key from master key using HKDF-like construction."""
        # HKDF-Extract
        prk = hmac.new(salt, self._master_key, hashlib.sha256).digest()
        # HKDF-Expand (single block, 32 bytes)
        okm = hmac.new(prk, b"labsecure-biometric-v2\x01", hashlib.sha256).digest()
        return okm

    def encrypt(self, plaintext: bytes, aad: Optional[bytes] = None) -> dict:
        """
        Encrypt data using AES-256-GCM.

        Args:
            plaintext: Raw bytes to encrypt (e.g., serialized face embedding).
            aad: Optional associated data authenticated but not encrypted.
                 Pass the record's identity (see `record_aad`) so the ciphertext
                 cannot be moved to a different record without failing the tag.

        Returns:
            dict with base64-encoded fields safe for storage:
            {
                "ciphertext": str,
                "nonce": str,
                "tag": str,
                "salt": str,
                "version": int
            }
        """
        salt = get_random_bytes(16)
        key = self._derive_key(salt)
        nonce = get_random_bytes(self.NONCE_SIZE)

        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        if aad:
            cipher.update(aad)
        ciphertext, tag = cipher.encrypt_and_digest(plaintext)

        return {
            "ciphertext": base64.b64encode(ciphertext).decode("utf-8"),
            "nonce": base64.b64encode(nonce).decode("utf-8"),
            "tag": base64.b64encode(tag).decode("utf-8"),
            "salt": base64.b64encode(salt).decode("utf-8"),
            # The version records whether this payload is AAD-bound, so a
            # reader knows whether to feed the AAD back in. Marking an
            # unbound payload as v2 would make every read fail the MAC check.
            "version": self.CURRENT_VERSION if aad else 1,
        }

    def decrypt(self, payload: dict, aad: Optional[bytes] = None) -> bytes:
        """
        Decrypt an AES-256-GCM encrypted payload.

        Args:
            payload: dict with base64-encoded ciphertext, nonce, tag, salt.
            aad: Associated data supplied at encryption time. Ignored for
                 version-1 payloads, which predate AAD binding.

        Returns:
            Decrypted plaintext bytes.

        Raises:
            ValueError: If decryption fails (tampered data, wrong key, or the
                        record identity does not match the one it was sealed to).
        """
        if not isinstance(payload, dict):
            raise ValueError(
                f"Invalid encryption payload: expected dict, got {type(payload).__name__}"
            )
        try:
            ciphertext = base64.b64decode(payload["ciphertext"])
            nonce = base64.b64decode(payload["nonce"])
            tag = base64.b64decode(payload["tag"])
            salt = base64.b64decode(payload["salt"])
        except KeyError as e:
            raise ValueError(f"Invalid encryption payload — missing field {e}")
        except (TypeError, ValueError, binascii.Error) as e:
            raise ValueError(f"Invalid encryption payload format: {e}")

        try:
            version = int(payload.get("version", 1))
        except (TypeError, ValueError):
            version = 1

        key = self._derive_key(salt)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        # Version 1 records were written before AAD binding existed, so they
        # authenticate the ciphertext alone.
        if aad and version >= 2:
            cipher.update(aad)

        try:
            plaintext = cipher.decrypt_and_verify(ciphertext, tag)
        except (ValueError, KeyError) as e:
            raise ValueError(f"Decryption failed — data may be tampered or key is incorrect: {e}")

        return plaintext

    def reencrypt(self, payload: dict, aad: Optional[bytes] = None) -> dict:
        """
        Re-seal an existing payload under the current key and format version.

        Used to migrate version-1 records onto AAD binding, and to roll records
        onto a new master key after rotation (decrypt with the old encryptor,
        re-encrypt with the new one).
        """
        plaintext = self.decrypt(payload, aad=aad)
        return self.encrypt(plaintext, aad=aad)

    def needs_migration(self, payload: dict) -> bool:
        """True if the payload predates the current format and should be re-sealed."""
        try:
            return int(payload.get("version", 1)) < self.CURRENT_VERSION
        except (AttributeError, TypeError, ValueError):
            return False

    @staticmethod
    def generate_master_key() -> str:
        """Generate a new random 256-bit master key as a hex string."""
        return get_random_bytes(32).hex()

    @staticmethod
    def serialize_embedding(embedding) -> bytes:
        """Serialize a numpy face embedding to bytes for encryption."""
        import numpy as np
        if isinstance(embedding, np.ndarray):
            return embedding.tobytes()
        raise TypeError(f"Expected numpy ndarray, got {type(embedding)}")

    @staticmethod
    def deserialize_embedding(data: bytes, dtype="float32", dim: Optional[int] = None):
        """Deserialize bytes back to a numpy face embedding (auto-detects dimension if dim is None)."""
        import numpy as np
        arr = np.frombuffer(data, dtype=dtype)
        if dim is not None:
            return arr.reshape(dim)
        return arr


def verify_key_matches_stored_data(sample_limit: int = 5) -> dict:
    """
    Check that the master key currently in use can decrypt existing records.

    The key resolution order ends in "auto-generate a new one", which is the
    right behaviour for a first run and a silent catastrophe on any later one:
    if the real key is not present, a fresh one is created, every existing
    template becomes undecryptable, and nothing obviously breaks until someone
    tries to recognise a face.

    Returns a summary; callers decide whether to warn or refuse to start.
    """
    from backend.db.local_store import get_local_store

    result = {"checked": 0, "ok": 0, "failed": 0, "healthy": True, "records_exist": False}

    try:
        encryptor = BiometricEncryptor()
        store = get_local_store()
    except Exception as e:
        logger.debug(f"Key integrity check skipped: {e}")
        return result

    for collection in ("users", "guests"):
        try:
            documents = store.get_all_documents(collection)
        except Exception:
            continue

        for doc in documents:
            payload = doc.get("face_descriptor_encrypted")
            if not payload or result["checked"] >= sample_limit:
                continue

            result["records_exist"] = True
            result["checked"] += 1
            try:
                encryptor.decrypt(payload, aad=record_aad(collection, doc.get("id", "")))
                result["ok"] += 1
            except ValueError:
                result["failed"] += 1

    # Every sampled template failing means the key is wrong, not that one
    # record is corrupt.
    result["healthy"] = not (result["checked"] > 0 and result["ok"] == 0)
    return result
