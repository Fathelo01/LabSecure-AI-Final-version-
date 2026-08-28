"""
Tests for AAD binding on encrypted biometric templates.

The attack these defend against: an operator (or anything with write access to
the database) copies the ciphertext of their own enrolled face template onto a
different user's document. Without binding, the template decrypts fine and the
attacker's face now opens whatever doors that user can open.
"""

import numpy as np
import pytest

from backend.core.encryption import BiometricEncryptor, record_aad


@pytest.fixture
def enc():
    return BiometricEncryptor()


def test_template_decrypts_under_its_own_record(enc):
    aad = record_aad("users", "user_alice")
    template = np.random.rand(128).astype(np.float32)
    payload = enc.encrypt(BiometricEncryptor.serialize_embedding(template), aad=aad)

    restored = BiometricEncryptor.deserialize_embedding(enc.decrypt(payload, aad=aad))
    assert np.allclose(template, restored)


def test_template_moved_to_another_user_is_rejected(enc):
    """The substitution attack must fail the GCM tag check."""
    template = np.random.rand(128).astype(np.float32)
    payload = enc.encrypt(
        BiometricEncryptor.serialize_embedding(template),
        aad=record_aad("users", "user_alice"),
    )

    with pytest.raises(ValueError, match="Decryption failed"):
        enc.decrypt(payload, aad=record_aad("users", "user_bob"))


def test_template_moved_across_collections_is_rejected(enc):
    """A guest template cannot be promoted onto a permanent user record."""
    payload = enc.encrypt(b"template", aad=record_aad("guests", "g_1"))

    with pytest.raises(ValueError):
        enc.decrypt(payload, aad=record_aad("users", "g_1"))


def test_stripping_the_aad_is_rejected(enc):
    """Dropping the AAD must not be a way to bypass the binding."""
    payload = enc.encrypt(b"template", aad=record_aad("users", "user_alice"))

    with pytest.raises(ValueError):
        enc.decrypt(payload, aad=None)


def test_legacy_unbound_records_still_decrypt(enc):
    """
    Records written before binding existed are version 1 and must keep working
    after the upgrade — otherwise deploying this locks everyone out.
    """
    legacy = enc.encrypt(b"legacy-template")
    assert legacy["version"] == 1

    assert enc.decrypt(legacy, aad=record_aad("users", "user_alice")) == b"legacy-template"
    assert enc.decrypt(legacy) == b"legacy-template"


def test_bound_records_are_marked_version_2(enc):
    bound = enc.encrypt(b"x", aad=record_aad("users", "u1"))
    assert bound["version"] == 2
    assert not enc.needs_migration(bound)
    assert enc.needs_migration(enc.encrypt(b"x"))


def test_reencrypt_migrates_a_legacy_record(enc):
    legacy = enc.encrypt(b"template")
    aad = record_aad("users", "user_alice")

    migrated = enc.reencrypt(legacy, aad=aad)

    assert migrated["version"] == 2
    assert enc.decrypt(migrated, aad=aad) == b"template"
    with pytest.raises(ValueError):
        enc.decrypt(migrated, aad=record_aad("users", "user_bob"))


def test_tampered_ciphertext_is_rejected(enc):
    import base64

    aad = record_aad("users", "user_alice")
    payload = enc.encrypt(b"template", aad=aad)

    raw = bytearray(base64.b64decode(payload["ciphertext"]))
    raw[0] ^= 0xFF
    payload["ciphertext"] = base64.b64encode(bytes(raw)).decode()

    with pytest.raises(ValueError):
        enc.decrypt(payload, aad=aad)


@pytest.mark.parametrize("bad", [b"bytes", "a string", None, 42, []])
def test_non_dict_payloads_raise_valueerror(enc, bad):
    """The old code passed bytes here and blew up with a confusing TypeError."""
    with pytest.raises(ValueError):
        enc.decrypt(bad)
