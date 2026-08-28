"""
Regression tests for the authentication hardening pass.

Each test here corresponds to a specific defect that shipped and was fixed:
token-type confusion, MFA fail-open, non-functional TOTP storage, session
revocation, and the unannotated request body on admin creation.
"""

import json
import time
from datetime import timedelta
from unittest.mock import patch

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.api.auth import (
    JWT_SECRET,
    JWT_ALGORITHM,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_admin,
    bump_account_epoch,
    _create_token,
    _encrypt_totp_secret,
    _decrypt_totp_secret,
    _revoke_jti,
)
from backend.db.schemas import AdminModel


@pytest.fixture(autouse=True)
def clean_redis():
    """Each test starts with an empty denylist so state does not leak across."""
    from backend.core.redis_client import get_redis
    r = get_redis()
    yield
    for prefix in ("revoked:jti:", "auth:epoch:", "rl:"):
        try:
            keys = r.keys(f"{prefix}*") if hasattr(r, "keys") else []
            if keys:
                r.delete(*keys)
        except Exception:
            pass


@pytest.fixture
def client():
    return TestClient(app)


# ── Token type confusion ───────────────────────────────────────

def test_refresh_token_rejected_where_access_token_expected():
    """A refresh token must not authenticate an access-token surface."""
    refresh = create_refresh_token("admin")

    with pytest.raises(jwt.InvalidTokenError):
        decode_token(refresh, "access")


def test_access_token_rejected_at_refresh_endpoint(client):
    access = create_access_token("admin", "admin")
    res = client.post("/api/auth/refresh", headers={
        "X-Client-Type": "native",
        "X-Refresh-Token": access,
    })
    assert res.status_code == 401


def test_mfa_challenge_token_is_not_an_access_token():
    """The 3-minute MFA challenge token must not unlock the API on its own."""
    challenge = _create_token({"sub": "admin", "type": "mfa_challenge"}, timedelta(minutes=3))

    with pytest.raises(jwt.InvalidTokenError):
        decode_token(challenge, "access")


# ── Session revocation ─────────────────────────────────────────

def test_revoked_jti_is_rejected():
    token = create_access_token("admin", "admin")
    payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])

    assert decode_token(token, "access")["sub"] == "admin"

    _revoke_jti(payload["jti"])

    with pytest.raises(jwt.InvalidTokenError):
        decode_token(token, "access")


def test_account_epoch_revokes_all_existing_tokens():
    """Password change / MFA disable must invalidate every issued token."""
    first = create_access_token("alice", "admin")
    second = create_refresh_token("alice")
    assert decode_token(first, "access")
    assert decode_token(second, "refresh")

    time.sleep(1.1)  # epoch has one-second resolution
    bump_account_epoch("alice")

    for token, kind in ((first, "access"), (second, "refresh")):
        with pytest.raises(jwt.InvalidTokenError):
            decode_token(token, kind)

    # A token minted after the reset still works.
    assert decode_token(create_access_token("alice", "admin"), "access")


def test_every_token_carries_a_unique_jti():
    a = jwt.decode(create_access_token("admin", "admin"), JWT_SECRET, algorithms=[JWT_ALGORITHM])
    b = jwt.decode(create_access_token("admin", "admin"), JWT_SECRET, algorithms=[JWT_ALGORITHM])
    assert a["jti"] and b["jti"] and a["jti"] != b["jti"]


# ── TOTP secret storage ────────────────────────────────────────

def test_totp_secret_round_trips():
    """Regression: encrypt() returns a dict, so .hex() raised AttributeError."""
    secret = "JBSWY3DPEHPK3PXP"
    stored = _encrypt_totp_secret(secret, "admin_01")

    assert isinstance(stored, str)
    assert json.loads(stored)["version"] == 2  # AAD-bound
    assert _decrypt_totp_secret(stored, "admin_01") == secret


def test_totp_secret_is_bound_to_its_admin_record():
    """A secret copied onto another admin's record must not decrypt."""
    stored = _encrypt_totp_secret("JBSWY3DPEHPK3PXP", "admin_01")

    with pytest.raises(ValueError):
        _decrypt_totp_secret(stored, "admin_02")


def test_malformed_totp_secret_raises_cleanly():
    with pytest.raises(ValueError):
        _decrypt_totp_secret("not-json", "admin_01")


# ── MFA fail-open ──────────────────────────────────────────────

def test_login_fails_closed_when_mfa_enabled_but_secret_missing(client):
    """
    Regression: `if mfa_enabled and totp_secret_enc` silently skipped MFA and
    issued full tokens when the secret was absent.
    """
    broken = AdminModel(
        id="admin_01",
        username="root_admin",
        password_hash="hash",
        role="admin",
        mfa_enabled=True,
        totp_secret_encrypted=None,
    )

    with patch("backend.db.repositories.AdminRepository.get_by_username", return_value=broken), \
         patch("backend.db.repositories.AdminRepository.verify_password", return_value=True), \
         patch("backend.db.repositories.EventRepository.create"):
        res = client.post("/api/auth/login", json={"username": "root_admin", "password": "correct"})

    assert res.status_code == 503
    assert "access_token" not in res.json()


def test_mfa_enabled_login_does_not_return_a_usable_token(client):
    """Step 1 of MFA login must hand back a challenge, never an access token."""
    secret_blob = _encrypt_totp_secret("JBSWY3DPEHPK3PXP", "admin_01")
    admin = AdminModel(
        id="admin_01",
        username="root_admin",
        password_hash="hash",
        role="admin",
        mfa_enabled=True,
        totp_secret_encrypted=secret_blob,
    )

    with patch("backend.db.repositories.AdminRepository.get_by_username", return_value=admin), \
         patch("backend.db.repositories.AdminRepository.verify_password", return_value=True), \
         patch("backend.db.repositories.EventRepository.create"):
        res = client.post("/api/auth/login", json={"username": "root_admin", "password": "correct"})

    assert res.status_code == 200
    body = res.json()
    assert body["mfa_required"] is True
    assert body["access_token"] == ""

    with pytest.raises(jwt.InvalidTokenError):
        decode_token(body["mfa_token"], "access")


# ── Admin creation body parsing ────────────────────────────────

def test_create_admin_parses_json_body(client):
    """
    Regression: the `data` parameter lost its AdminCreate annotation, so
    FastAPI treated it as a query parameter and every call returned 422.
    """
    superadmin = AdminModel(id="admin_01", username="root_admin", password_hash="h", role="admin")
    created = AdminModel(id="adm_new", username="sub_admin", password_hash="h", role="admin")

    app.dependency_overrides[get_current_admin] = lambda: superadmin
    try:
        with patch("backend.db.repositories.AdminRepository.get_by_username", return_value=None), \
             patch("backend.db.repositories.AdminRepository.create", return_value=created), \
             patch("backend.db.repositories.EventRepository.create"):
            res = client.post("/api/auth/admins", json={
                "username": "sub_admin", "password": "securepass123", "role": "admin",
            })
        assert res.status_code == 201
    finally:
        app.dependency_overrides.pop(get_current_admin, None)


def test_create_admin_rejects_short_password(client):
    superadmin = AdminModel(id="admin_01", username="root_admin", password_hash="h", role="admin")

    app.dependency_overrides[get_current_admin] = lambda: superadmin
    try:
        res = client.post("/api/auth/admins", json={
            "username": "sub_admin", "password": "short", "role": "admin",
        })
        assert res.status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_admin, None)


# ── Session persistence across a page reload ───────────────────

def _login(client, headers=None):
    from backend.db.schemas import AdminModel

    admin = AdminModel(id="a1", username="root", password_hash="h", role="admin")
    with patch("backend.db.repositories.AdminRepository.get_by_username", return_value=admin), \
         patch("backend.db.repositories.AdminRepository.verify_password", return_value=True), \
         patch("backend.db.repositories.EventRepository.create"), \
         patch("backend.api.auth._resolve_teacher_user_id", return_value=None):
        return client.post(
            "/api/auth/login", json={"username": "root", "password": "pw"},
            headers=headers or {},
        )


def test_session_survives_a_reload_over_plain_http(client, monkeypatch):
    """
    Regression: the refresh cookie was unconditionally `Secure`, so a browser on
    http://localhost never sent it back and every reload landed on the login
    page.
    """
    from backend.db.schemas import AdminModel

    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.setattr("backend.api.auth.COOKIE_SECURE_FORCED", None)

    admin = AdminModel(id="a1", username="root", password_hash="h", role="admin")

    # The account lookup must stay patched across the reload, exactly as a real
    # account would still exist.
    with patch("backend.db.repositories.AdminRepository.get_by_username", return_value=admin), \
         patch("backend.db.repositories.AdminRepository.verify_password", return_value=True), \
         patch("backend.db.repositories.EventRepository.create"), \
         patch("backend.api.auth._resolve_teacher_user_id", return_value=None):
        assert client.post(
            "/api/auth/login", json={"username": "root", "password": "pw"}
        ).status_code == 200

        # The reload: no in-memory access token, only the cookie.
        assert client.post("/api/auth/refresh").status_code == 200


def test_cookie_is_not_secure_over_plain_http(client, monkeypatch):
    monkeypatch.setattr("backend.api.auth.COOKIE_SECURE_FORCED", None)
    assert "Secure" not in (_login(client).headers.get("set-cookie") or "")


def test_cookie_is_secure_behind_a_tls_proxy(client, monkeypatch):
    """A TLS-terminating proxy forwards X-Forwarded-Proto; honour it."""
    monkeypatch.setattr("backend.api.auth.COOKIE_SECURE_FORCED", None)
    res = _login(client, {"X-Forwarded-Proto": "https"})
    assert "Secure" in (res.headers.get("set-cookie") or "")


def test_cookie_secure_can_be_forced_on(client, monkeypatch):
    monkeypatch.setattr("backend.api.auth.COOKIE_SECURE_FORCED", True)
    assert "Secure" in (_login(client).headers.get("set-cookie") or "")
