"""
LabSecure AI v2 — Camera Health Monitor Service
Pings cameras and switch ports to report network health.
"""

import time
import threading
import logging
import subprocess
import platform
from typing import Optional

from backend.config import get_config

logger = logging.getLogger(__name__)


class CameraMonitor:
    """
    Monitors camera and switch connectivity via ICMP ping.
    Runs in a background thread and exposes health status.
    """

    def __init__(self):
        net_config = get_config("network")
        cam_config = get_config("cameras")

        self.switch_ip = net_config.get("switch_ip", "")
        self.ping_interval = net_config.get("ping_interval_seconds", 30)
        self.ping_timeout = net_config.get("ping_timeout_seconds", 2)

        # Health state
        self._health: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self):
        """Start the background monitoring thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()
        logger.info("Camera health monitor started")

    def stop(self):
        """Stop the monitoring thread."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=3)
        logger.info("Camera health monitor stopped")

    def get_health(self) -> dict[str, dict]:
        """Get current health status for all targets."""
        with self._lock:
            return dict(self._health)

    def _get_current_targets(self) -> dict[str, str]:
        """Dynamically assemble all active IP targets from config and database."""
        targets: dict[str, str] = {}
        # From config
        for cam in get_config("cameras"):
            if cam.get("type") == "ip" and cam.get("static_ip"):
                targets[cam["id"]] = cam["static_ip"]

        # From database
        try:
            from backend.db.repositories import CameraRepository
            db_cameras = CameraRepository.get_all()
            for cam in db_cameras:
                if cam.type == "ip" and cam.ip:
                    # Extract IP if full RTSP URL was stored
                    clean_ip = cam.ip
                    if "://" in clean_ip:
                        try:
                            clean_ip = clean_ip.split("://")[-1].split("@")[-1].split("/")[0].split(":")[0]
                        except Exception:
                            pass
                    targets[cam.id or cam.name] = clean_ip
        except Exception:
            pass

        if self.switch_ip:
            targets["switch"] = self.switch_ip

        return targets

    def _monitor_loop(self):
        """Background monitoring loop."""
        while self._running:
            targets = self._get_current_targets()
            for target_id, ip in targets.items():
                result = self._ping(ip)
                with self._lock:
                    self._health[target_id] = {
                        "id": target_id,
                        "ip": ip,
                        "reachable": result["reachable"],
                        "latency_ms": result["latency_ms"],
                        "last_check": time.time(),
                    }

            time.sleep(self.ping_interval)

    def _ping(self, host: str) -> dict:
        """
        Cross-platform ICMP ping.
        Returns: {"reachable": bool, "latency_ms": float | None}
        """
        try:
            # Build platform-appropriate ping command
            sys_platform = platform.system().lower()
            if sys_platform == "windows":
                cmd = ["ping", "-n", "1", "-w", str(self.ping_timeout * 1000), host]
            else:
                cmd = ["ping", "-c", "1", "-W", str(self.ping_timeout), host]

            start = time.time()
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.ping_timeout + 2,
            )
            elapsed = (time.time() - start) * 1000  # ms

            reachable = result.returncode == 0
            return {
                "reachable": reachable,
                "latency_ms": round(elapsed, 1) if reachable else None,
            }

        except (subprocess.TimeoutExpired, Exception) as e:
            logger.debug(f"Ping failed for {host}: {e}")
            return {"reachable": False, "latency_ms": None}
