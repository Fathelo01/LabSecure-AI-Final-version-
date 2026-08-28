"""
Unit tests for RBAC privilege escalation prevention and IoT hardware security.
"""

import pytest
from unittest.mock import patch, MagicMock
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.main import app
from backend.db.schemas import AdminModel, AdminCreate
from backend.api.auth import get_current_admin


@pytest.fixture
def client():
    return TestClient(app)


def test_teacher_cannot_create_admin(client):
    """Teachers must receive 403 Forbidden when attempting to create admin accounts."""
    teacher_admin = AdminModel(
        id="teacher_01",
        username="prof_smith",
        password_hash="mock_hash",
        role="teacher",
        created_at=None,
    )

    app.dependency_overrides[get_current_admin] = lambda: teacher_admin
    try:
        response = client.post(
            "/api/auth/admins",
            json={"username": "new_evil_admin", "password": "password123", "role": "admin"},
        )
        assert response.status_code == 403
        assert "Superadmin privilege required" in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_teacher_cannot_delete_admin(client):
    """Teachers must receive 403 Forbidden when attempting to delete admin accounts."""
    teacher_admin = AdminModel(
        id="teacher_01",
        username="prof_smith",
        password_hash="mock_hash",
        role="teacher",
        created_at=None,
    )

    app.dependency_overrides[get_current_admin] = lambda: teacher_admin
    try:
        response = client.delete("/api/auth/admins/target_admin_99")
        assert response.status_code == 403
        assert "Superadmin privilege required" in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_admin_can_create_admin(client):
    """Superadmins with role='admin' are allowed to create admin accounts."""
    super_admin = AdminModel(
        id="admin_01",
        username="root_admin",
        password_hash="mock_hash",
        role="admin",
        created_at=None,
    )

    app.dependency_overrides[get_current_admin] = lambda: super_admin
    try:
        with patch("backend.db.repositories.AdminRepository.get_by_username", return_value=None), \
             patch("backend.db.repositories.AdminRepository.create") as mock_create, \
             patch("backend.db.repositories.EventRepository.create"):
            
            created_mock = AdminModel(id="adm_new", username="sub_admin", password_hash="mock_hash", role="admin", created_at=None)
            mock_create.return_value = created_mock

            response = client.post(
                "/api/auth/admins",
                json={"username": "sub_admin", "password": "securepass123", "role": "admin"},
            )
            assert response.status_code == 201
            assert response.json()["username"] == "sub_admin"
    finally:
        app.dependency_overrides.clear()


def test_hardware_state_pico_api_key(client, monkeypatch):
    """When PICO_API_KEY is configured, requests without key or with wrong key receive 401."""
    monkeypatch.setenv("PICO_API_KEY", "secret_pico_token_xyz")

    # 1. No key -> 401
    res_no_key = client.get("/api/doors/hardware/state")
    assert res_no_key.status_code == 401

    # 2. Wrong key -> 401
    res_bad_key = client.get("/api/doors/hardware/state", headers={"X-Pico-Key": "wrong_token"})
    assert res_bad_key.status_code == 401

    # 3. Correct key -> 200
    res_good_key = client.get("/api/doors/hardware/state", headers={"X-Pico-Key": "secret_pico_token_xyz"})
    assert res_good_key.status_code == 200
    assert "unlocked" in res_good_key.json()


def test_unauthenticated_sensitive_queries_rejected(client):
    """Unauthenticated clients must receive 401 Unauthorized for sensitive endpoints."""
    # 1. Users list
    res_users = client.get("/api/users/")
    assert res_users.status_code == 401

    # 2. Guests list
    res_guests = client.get("/api/guests/")
    assert res_guests.status_code == 401

    # 3. Events compliance export
    res_events = client.get("/api/events/export")
    assert res_events.status_code == 401

    # 4. Door status & list
    res_doors = client.get("/api/doors/")
    assert res_doors.status_code == 401

    # 5. Permissions list
    res_perms = client.get("/api/permissions/")
    assert res_perms.status_code == 401
