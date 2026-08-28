"""
LabSecure AI v2 — Event Log API
Query and stream system events with filtering and pagination.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Query, Depends

from backend.db.schemas import EventModel, AdminModel
from backend.db.repositories import EventRepository
from backend.api.auth import get_current_admin

router = APIRouter(prefix="/api/events", tags=["Events"])


@router.get("/", response_model=list[EventModel])
def list_events(
    type: Optional[str] = Query(None, description="Filter by event type"),
    severity: Optional[str] = Query(None, description="Filter by severity"),
    camera_id: Optional[str] = Query(None, description="Filter by camera ID"),
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    from_time: Optional[datetime] = Query(None, alias="from", description="From timestamp (ISO 8601)"),
    to_time: Optional[datetime] = Query(None, alias="to", description="To timestamp (ISO 8601)"),
    limit: int = Query(100, ge=1, le=500, description="Max results"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    current_admin: AdminModel = Depends(get_current_admin),
):
    """
    Query system events with optional filters (requires admin authentication).
    Results are ordered by timestamp descending (newest first).
    """
    return EventRepository.query(
        event_type=type,
        severity=severity,
        camera_id=camera_id,
        user_id=user_id,
        from_time=from_time,
        to_time=to_time,
        limit=limit,
        offset=offset,
    )


@router.get("/types")
def list_event_types():
    """Get all possible event types."""
    from backend.db.schemas import EventType
    return [{"value": e.value, "label": e.value.replace("_", " ").title()} for e in EventType]


@router.get("/stats")
def event_stats(
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    current_admin: AdminModel = Depends(get_current_admin),
):
    """Get event count statistics by type and severity (requires admin authentication)."""
    events = EventRepository.query(from_time=from_time, to_time=to_time, limit=500)

    type_counts: dict[str, int] = {}
    severity_counts: dict[str, int] = {}

    for event in events:
        type_counts[event.type] = type_counts.get(event.type, 0) + 1
        severity_counts[event.severity] = severity_counts.get(event.severity, 0) + 1

    return {
        "total": len(events),
        "by_type": type_counts,
        "by_severity": severity_counts,
    }


@router.get("/export")
def export_events(
    format: str = Query("csv", description="Export format: csv or json"),
    type: Optional[str] = Query(None, description="Filter by event type"),
    severity: Optional[str] = Query(None, description="Filter by severity"),
    from_time: Optional[datetime] = Query(None, alias="from"),
    to_time: Optional[datetime] = Query(None, alias="to"),
    current_admin: AdminModel = Depends(get_current_admin),
):
    """
    Export audit events for compliance reporting (CSV or JSON format).
    Requires administrator authentication.
    """
    import csv
    import io
    import json
    from fastapi.responses import Response

    events = EventRepository.query(
        event_type=type,
        severity=severity,
        from_time=from_time,
        to_time=to_time,
        limit=1000,
    )

    now_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    if format.lower() == "json":
        json_data = [e.model_dump(mode="json") for e in events]
        content = json.dumps(json_data, indent=2)
        return Response(
            content=content,
            media_type="application/json",
            headers={"Content-Disposition": f"attachment; filename=labsecure_audit_{now_str}.json"},
        )

    # Default: CSV export
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Timestamp (UTC)", "Event ID", "Type", "Severity", "User ID", "Camera ID", "Details"])

    for e in events:
        ts_str = e.timestamp.isoformat() if e.timestamp else ""
        details_str = json.dumps(e.details) if e.details else ""
        writer.writerow([
            ts_str,
            e.id or "",
            e.type,
            e.severity,
            e.user_id or "",
            e.camera_id or "",
            details_str,
        ])

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=labsecure_audit_{now_str}.csv"},
    )
