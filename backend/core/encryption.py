"""
LabSecure AI v2 — AES-256-GCM Encryption Utility
Encrypts and decrypts biometric face encodings for secure storage in Firestore.
"""

import os
import sys
import base64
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


def _load_or_create_master_key() -> bytes:
    """
    Load or generate the 32-byte AES-256 master key in priority order:
    1. LABSECURE_MASTER_KEY environment variable (64-char hex)
    2. Windows Registry HKCU\\Environment
    3. Persistent local key file (.master.key)
    4. Auto-generated cryptographically secure 256-bit key (saved to .master.key)
    """
    # 1. Environment variable
    env_key = os.environ.get("LABSECURE_MASTER_KEY")
    if env_key and len(env_key.strip()) == 64:
        return bytes.fromhex(env_key.strip())

    # 2. Windows registry
    reg_key = _load_key_from_windows_registry()
    if reg_key and len(reg_key.strip()) == 64:
        return bytes.fromhex(reg_key.strip())

    # 3. Persistent local key file
    key_file = Path(__file__).parent / ".master.key"
    if key_file.exists():
        try:
            saved_key = key_file.read_text(encoding="utf-8").strip()
            if len(saved_key) == 64:
                return bytes.fromhex(saved_key)
        except Exception:
            pass

    # 4. Auto-generate secure 256-bit key and save with restricted permissions
    new_key_hex = secrets.token_hex(32)
    try:
        key_file.write_text(new_key_hex, encoding="utf-8")
        if sys.platform != "win32":
            key_file.chmod(0o600)
        logger.info(f"Generated new Biometric Master Key persisted at {key_file.name}")
    except Exception as e:
        logger.warning(f"Could not write master key file ({e}). Using in-memory key.")

    return bytes.fromhex(new_key_hex)


class BiometricEncryptor:
    """
    AES-256-GCM encryption for biometric data.
    
    Usage:
        encryptor = BiometricEncryptor()
        payload = encryptor.encrypt(face_embedding_bytes)
        # payload is a dict safe for Firestore storage
        
        original = encryptor.decrypt(payload)
    """

    NONCE_SIZE = 12   # 96-bit nonce (recommended for GCM)
    KEY_SIZE = 32     # 256-bit key
    TAG_SIZE = 16     # 128-bit authentication tag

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

    def encrypt(self, plaintext: bytes) -> dict:
        """
        Encrypt data using AES-256-GCM.
        
        Args:
            plaintext: Raw bytes to encrypt (e.g., serialized face embedding).
            
        Returns:
            dict with base64-encoded fields safe for Firestore:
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
        ciphertext, tag = cipher.encrypt_and_digest(plaintext)

        return {
            "ciphertext": base64.b64encode(ciphertext).decode("utf-8"),
            "nonce": base64.b64encode(nonce).decode("utf-8"),
            "tag": base64.b64encode(tag).decode("utf-8"),
            "salt": base64.b64encode(salt).decode("utf-8"),
            "version": 1,
        }

    def decrypt(self, payload: dict) -> bytes:
        """
        Decrypt an AES-256-GCM encrypted payload.
        
        Args:
            payload: dict with base64-encoded ciphertext, nonce, tag, salt.
            
        Returns:
            Decrypted plaintext bytes.
            
        Raises:
            ValueError: If decryption fails (tampered data, wrong key).
        """
        try:
            ciphertext = base64.b64decode(payload["ciphertext"])
            nonce = base64.b64decode(payload["nonce"])
            tag = base64.b64decode(payload["tag"])
            salt = base64.b64decode(payload["salt"])
        except (KeyError, Exception) as e:
            raise ValueError(f"Invalid encryption payload format: {e}")

        key = self._derive_key(salt)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)

        try:
            plaintext = cipher.decrypt_and_verify(ciphertext, tag)
        except (ValueError, KeyError) as e:
            raise ValueError(f"Decryption failed — data may be tampered or key is incorrect: {e}")

        return plaintext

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
