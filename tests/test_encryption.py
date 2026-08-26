"""
Unit tests for LabSecure AES-256-GCM Biometric Encryption.
"""

import os
import pytest
import numpy as np
from backend.core.encryption import BiometricEncryptor


@pytest.fixture
def encryptor():
    # 32-byte (64 hex char) test key
    test_key = b"0123456789abcdef0123456789abcdef"
    return BiometricEncryptor(master_key=test_key)


def test_encryption_decryption_roundtrip(encryptor):
    """Test raw bytes encryption and decryption."""
    data = b"confidential-face-descriptor-bytes-test"
    payload = encryptor.encrypt(data)

    assert "ciphertext" in payload
    assert "nonce" in payload
    assert "tag" in payload
    assert "salt" in payload

    decrypted = encryptor.decrypt(payload)
    assert decrypted == data


def test_embedding_serialization_roundtrip_512(encryptor):
    """Test 512-d numpy face embedding serialization, encryption, and deserialization."""
    original_embedding = np.random.randn(512).astype(np.float32)
    serialized = BiometricEncryptor.serialize_embedding(original_embedding)
    payload = encryptor.encrypt(serialized)

    decrypted_bytes = encryptor.decrypt(payload)
    restored_embedding = BiometricEncryptor.deserialize_embedding(decrypted_bytes)

    assert restored_embedding.shape == (512,)
    np.testing.assert_allclose(original_embedding, restored_embedding, rtol=1e-5)


def test_embedding_serialization_roundtrip_128(encryptor):
    """Test 128-d SFace commercial embedding serialization, encryption, and deserialization."""
    original_embedding = np.random.randn(128).astype(np.float32)
    serialized = BiometricEncryptor.serialize_embedding(original_embedding)
    payload = encryptor.encrypt(serialized)

    decrypted_bytes = encryptor.decrypt(payload)
    restored_embedding = BiometricEncryptor.deserialize_embedding(decrypted_bytes)

    assert restored_embedding.shape == (128,)
    np.testing.assert_allclose(original_embedding, restored_embedding, rtol=1e-5)


def test_tamper_resistance(encryptor):
    """Test that tampering with ciphertext fails authentication."""
    data = b"secret-biometric-vector"
    payload = encryptor.encrypt(data)

    # Tamper with base64 ciphertext
    tampered_payload = payload.copy()
    raw_ct = list(tampered_payload["ciphertext"])
    raw_ct[0] = 'B' if raw_ct[0] == 'A' else 'A'
    tampered_payload["ciphertext"] = "".join(raw_ct)

    with pytest.raises(Exception):
        encryptor.decrypt(tampered_payload)


def test_invalid_key_length():
    """Test that keys with invalid size are rejected."""
    with pytest.raises(ValueError):
        BiometricEncryptor(master_key=b"too-short")
