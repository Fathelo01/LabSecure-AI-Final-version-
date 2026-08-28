"""
LabSecure AI v2 — WebSocket Live Feed
Streams annotated JPEG frames to the frontend dashboard.

Authentication: the client must send a JSON auth message within 5 seconds of
connecting. This avoids placing the JWT in the URL query string (which is logged
by proxies and web servers).

Expected auth message format:
    {"type": "auth", "token": "<jwt>"}

Server responds with:
    {"type": "auth_ok"}   — on success, then starts streaming frames
    {"type": "auth_fail"} — on failure, then closes the connection
"""

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter(tags=["Live Feed"])

logger = logging.getLogger(__name__)

# Reference set by main.py at startup
_pipeline = None

# Auth timeout: client must send the auth message within this many seconds
_AUTH_TIMEOUT_SECONDS = 5.0

# Roles permitted to watch live camera video. Teachers get scheduling and
# attendance, but surveillance footage is an admin-only surface.
_FEED_ROLES = {"admin"}


def set_pipeline(pipeline):
    global _pipeline
    _pipeline = pipeline


def _resolve_camera_id(camera_id: str) -> str:
    """Resolve a stored camera ID to a pipeline camera ID using the shared map."""
    from backend.api.cameras import resolve_camera_id
    return resolve_camera_id(camera_id)


class ConnectionManager:
    """Manages active WebSocket connections per camera."""

    def __init__(self):
        self.active_connections: dict[str, list[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, camera_id: str):
        if camera_id not in self.active_connections:
            self.active_connections[camera_id] = []
        self.active_connections[camera_id].append(websocket)

    def disconnect(self, websocket: WebSocket, camera_id: str):
        if camera_id in self.active_connections:
            self.active_connections[camera_id] = [
                ws for ws in self.active_connections[camera_id] if ws != websocket
            ]


manager = ConnectionManager()


@router.websocket("/ws/feed/{camera_id}")
async def feed_websocket(websocket: WebSocket, camera_id: str):
    """
    WebSocket endpoint for live camera feed.
    Streams annotated JPEG frames as binary messages.

    Authentication uses a post-connect JSON message instead of a URL query
    parameter so the JWT never appears in server or proxy access logs.
    """
    await websocket.accept()

    # ── Post-connect auth handshake ────────────────────────
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=_AUTH_TIMEOUT_SECONDS)
        msg = json.loads(raw)
    except asyncio.TimeoutError:
        logger.warning(f"[{camera_id}] WS auth timeout — no auth message within {_AUTH_TIMEOUT_SECONDS}s")
        await websocket.send_text(json.dumps({"type": "auth_fail", "reason": "Auth timeout"}))
        await websocket.close(code=4001)
        return
    except Exception as parse_err:
        logger.warning(f"[{camera_id}] WS auth parse error: {parse_err}")
        await websocket.send_text(json.dumps({"type": "auth_fail", "reason": "Invalid auth message"}))
        await websocket.close(code=4001)
        return

    if msg.get("type") != "auth" or not msg.get("token"):
        await websocket.send_text(json.dumps({"type": "auth_fail", "reason": "Expected {type:'auth', token:'...'}"})) 
        await websocket.close(code=4001)
        return

    try:
        from backend.api.auth import decode_token
        # decode_token enforces the "access" type and the revocation denylist.
        # Accepting any signed JWT here would let a 7-day refresh token — or a
        # logged-out session — stream live camera video.
        claims = decode_token(msg["token"], "access")
    except Exception as auth_err:
        logger.warning(f"[{camera_id}] WS auth failed: {auth_err}")
        await websocket.send_text(json.dumps({"type": "auth_fail", "reason": "Invalid token"}))
        await websocket.close(code=4001)
        return

    if claims.get("role") not in _FEED_ROLES:
        logger.warning(
            f"[{camera_id}] WS auth rejected: role {claims.get('role')!r} may not view camera feeds"
        )
        await websocket.send_text(json.dumps({"type": "auth_fail", "reason": "Insufficient privileges"}))
        await websocket.close(code=4003)
        return

    await websocket.send_text(json.dumps({"type": "auth_ok"}))

    # ── Resolve camera and register connection ─────────────
    pipeline_camera_id = _resolve_camera_id(camera_id)
    if pipeline_camera_id != camera_id:
        logger.info(f"Camera ID mapped: {camera_id} -> {pipeline_camera_id}")

    await manager.connect(websocket, camera_id)

    last_timestamp = 0.0  # Track last sent frame to avoid duplicates

    try:
        while True:
            if _pipeline is None:
                await asyncio.sleep(0.1)
                continue

            # Use snapshot cache (non-consuming) instead of queue
            frame = _pipeline.get_snapshot(pipeline_camera_id)

            if frame and frame.timestamp > last_timestamp:
                last_timestamp = frame.timestamp
                jpeg_bytes = frame.to_jpeg()
                await websocket.send_bytes(jpeg_bytes)
            else:
                await asyncio.sleep(0.04)  # ~25fps polling

    except WebSocketDisconnect:
        manager.disconnect(websocket, camera_id)
    except Exception as e:
        logger.error(f"WebSocket error for {camera_id}: {e}")
        manager.disconnect(websocket, camera_id)
