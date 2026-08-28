"""
LabSecure AI v2 — Rooms API
Manage rooms/labs that cameras and schedules are assigned to.
"""

from fastapi import APIRouter, HTTPException, Depends

from backend.db.schemas import RoomModel, RoomCreate, RoomUpdate, EventCreate, EventType, EventSeverity, AdminModel
from backend.db.repositories import RoomRepository, EventRepository
from backend.api.auth import get_current_admin

router = APIRouter(prefix="/api/rooms", tags=["Rooms"])


# ── CRUD ──────────────────────────────────────────────

@router.get("/", response_model=list[RoomModel])
def list_rooms(current_admin: AdminModel = Depends(get_current_admin)):
    """List all rooms (requires admin authentication)."""
    return RoomRepository.get_all()


@router.get("/{room_id}", response_model=RoomModel)
def get_room(room_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Get a single room by ID (requires admin authentication)."""
    room = RoomRepository.get_by_id(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")
    return room


@router.post("/", response_model=RoomModel, status_code=201)
def create_room(data: RoomCreate, current_admin: AdminModel = Depends(get_current_admin)):
    """Create a new room (requires admin authentication)."""
    room = RoomRepository.create(data)

    EventRepository.create(EventCreate(
        type=EventType.ROOM_CREATED,
        details={"name": data.name, "floor": data.floor or "N/A", "created_by": current_admin.username},
        severity=EventSeverity.INFO,
    ))

    return room


@router.put("/{room_id}", response_model=RoomModel)
def update_room(room_id: str, data: RoomUpdate, current_admin: AdminModel = Depends(get_current_admin)):
    """Update a room (requires admin authentication)."""
    room = RoomRepository.update(room_id, data)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    EventRepository.create(EventCreate(
        type=EventType.ROOM_UPDATED,
        details={"room_id": room_id, "name": room.name, "updated_by": current_admin.username},
        severity=EventSeverity.INFO,
    ))

    return room


@router.delete("/{room_id}")
def delete_room(room_id: str, current_admin: AdminModel = Depends(get_current_admin)):
    """Delete a room (requires admin authentication)."""
    room = RoomRepository.get_by_id(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    if not RoomRepository.delete(room_id):
        raise HTTPException(status_code=404, detail="Room not found")

    EventRepository.create(EventCreate(
        type=EventType.ROOM_DELETED,
        details={"room_id": room_id, "name": room.name, "deleted_by": current_admin.username},
        severity=EventSeverity.WARNING,
    ))

    return {"status": "deleted", "room_id": room_id}
