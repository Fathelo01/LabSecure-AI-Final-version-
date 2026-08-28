"""
LabSecure AI v2 — Emergency Mode API
Kill switch to instantly lock/unlock the lab.
"""

from fastapi import APIRouter, HTTPException, Depends

from backend.db.schemas import EmergencyAction, SystemState, EventCreate, EventType, EventSeverity, AdminModel
from backend.db.repositories import SystemStateRepository, EventRepository
from backend.api.auth import get_current_admin

router = APIRouter(prefix="/api/emergency", tags=["Emergency"])


@router.get("/status", response_model=SystemState)
def get_emergency_status():
    """Get current emergency lockdown status."""
    return SystemStateRepository.get()


@router.post("/activate")
def activate_emergency(action: EmergencyAction, current_admin: AdminModel = Depends(get_current_admin)):
    """
    Activate emergency lockdown (requires admin login).
    Instantly locks the lab and revokes all access permissions regardless of schedule.
    """
    state = SystemStateRepository.get()
    if state.emergency_lock:
        raise HTTPException(status_code=409, detail="Emergency lockdown is already active")

    actor = action.activated_by or current_admin.username
    SystemStateRepository.set_emergency(activated=True, activated_by=actor)

    # Setting the flag blocks new unlocks, but doors already standing open must
    # be closed too — that is the whole point of a lockdown.
    from backend.api.door_controller import lock_all_doors
    locked_rooms = lock_all_doors(reason="emergency_lockdown")

    EventRepository.create(EventCreate(
        type=EventType.EMERGENCY_LOCK,
        details={
            "activated_by": actor,
            "admin_user": current_admin.username,
            "doors_force_locked": len(locked_rooms),
        },
        severity=EventSeverity.CRITICAL,
    ))

    return {
        "status": "emergency_activated",
        "message": "Lab is now in EMERGENCY LOCKDOWN. All access revoked.",
        "activated_by": actor,
        "doors_locked": locked_rooms,
    }


@router.post("/deactivate")
def deactivate_emergency(action: EmergencyAction, current_admin: AdminModel = Depends(get_current_admin)):
    """
    Deactivate emergency lockdown (requires admin login).
    Restores normal access control based on schedules and permissions.
    """
    state = SystemStateRepository.get()
    if not state.emergency_lock:
        raise HTTPException(status_code=409, detail="Emergency lockdown is not active")

    actor = action.activated_by or current_admin.username
    SystemStateRepository.set_emergency(activated=False, activated_by=actor)

    EventRepository.create(EventCreate(
        type=EventType.EMERGENCY_UNLOCK,
        details={"deactivated_by": actor, "admin_user": current_admin.username},
        severity=EventSeverity.CRITICAL,
    ))

    return {
        "status": "emergency_deactivated",
        "message": "Emergency lockdown lifted. Normal access control restored.",
        "deactivated_by": actor,
    }

