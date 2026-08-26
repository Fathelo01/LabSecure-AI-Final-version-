"""
Unit tests for LabSecure AccessController logic.
"""

import pytest
from datetime import datetime
from unittest.mock import patch, MagicMock

from backend.core.access_control import AccessController
from backend.db.schemas import SystemState, GuestModel, EventType


@pytest.fixture
def controller():
    return AccessController()


def test_emergency_lockdown_denies_access(controller):
    """When emergency lock is active, all requests must be denied."""
    with patch("backend.db.repositories.SystemStateRepository.get") as mock_state:
        mock_state.return_value = SystemState(emergency_lock=True)

        decision = controller.validate(
            user_id="user_123",
            role="student",
            is_live=True,
            liveness_score=0.95,
        )

        assert decision.granted is False
        assert decision.event_type == EventType.ACCESS_DENIED
        assert "Emergency lockdown" in decision.reason


def test_liveness_failure_denies_access(controller):
    """When liveness check fails (spoof detected), access must be denied."""
    with patch("backend.db.repositories.SystemStateRepository.get") as mock_state:
        mock_state.return_value = SystemState(emergency_lock=False)

        decision = controller.validate(
            user_id="user_123",
            role="student",
            is_live=False,
            liveness_score=0.2,
        )

        assert decision.granted is False
        assert decision.event_type == EventType.ACCESS_DENIED
        assert "spoofing" in decision.reason.lower()


def test_unknown_face_denies_access(controller):
    """Unknown face (user_id=None) returns UNKNOWN_FACE decision."""
    with patch("backend.db.repositories.SystemStateRepository.get") as mock_state:
        mock_state.return_value = SystemState(emergency_lock=False)

        decision = controller.validate(
            user_id=None,
            role=None,
            is_live=True,
            liveness_score=0.9,
        )

        assert decision.granted is False
        assert decision.event_type == EventType.UNKNOWN_FACE
