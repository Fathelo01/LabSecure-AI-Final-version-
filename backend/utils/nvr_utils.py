"""
LabSecure AI v2 — NVR & DVR Multi-Channel Stream Utilities
Builds vendor-specific RTSP stream URLs and probes channel availability for major NVR brands:
- Hikvision
- Dahua & Amcrest
- Uniview (UNV)
- Reolink
- Axis Communications
- Hanwha Techwin (Samsung)
- Generic ONVIF / RTSP NVRs
"""

import logging
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Optional
import cv2

logger = logging.getLogger(__name__)


def build_nvr_rtsp_url(
    host: str,
    port: int = 554,
    username: Optional[str] = None,
    password: Optional[str] = None,
    brand: str = "generic",
    channel: int = 1,
    subtype: int = 0,  # 0 = Mainstream (HD), 1 = Substream (low-res/AI)
) -> str:
    """
    Generate the standard RTSP stream URL for an NVR channel based on manufacturer specifications.
    """
    clean_host = host.strip()
    # Strip existing protocol if user pasted a full URL
    for prefix in ("rtsp://", "rtsps://", "http://", "https://"):
        if clean_host.startswith(prefix):
            clean_host = clean_host[len(prefix):]

    # Remove trailing paths or port if attached to host
    if "/" in clean_host:
        clean_host = clean_host.split("/")[0]
    if ":" in clean_host:
        parts = clean_host.split(":")
        clean_host = parts[0]
        try:
            port = int(parts[1])
        except ValueError:
            pass

    # Build auth prefix
    auth = ""
    if username:
        user_enc = urllib.parse.quote(username, safe="")
        pass_enc = urllib.parse.quote(password or "", safe="")
        auth = f"{user_enc}:{pass_enc}@"

    brand_lower = (brand or "generic").lower().strip()

    if brand_lower == "hikvision":
        # Hikvision: /Streaming/Channels/{channel}01 for mainstream, {channel}02 for substream
        stream_id = f"{channel}01" if subtype == 0 else f"{channel}02"
        path = f"/Streaming/Channels/{stream_id}"

    elif brand_lower in ("dahua", "amcrest"):
        # Dahua/Amcrest: /cam/realmonitor?channel={channel}&subtype={subtype}
        path = f"/cam/realmonitor?channel={channel}&subtype={subtype}"

    elif brand_lower == "uniview":
        # Uniview (UNV): /ch{channel}/main or /ch{channel}/sub
        stream_type = "main" if subtype == 0 else "sub"
        path = f"/ch{channel}/{stream_type}"

    elif brand_lower == "reolink":
        # Reolink: /h264Preview_{channel:02d}_main or _sub
        stream_type = "main" if subtype == 0 else "sub"
        path = f"/h264Preview_{channel:02d}_{stream_type}"

    elif brand_lower == "axis":
        # Axis: /axis-media/media.amp?camera={channel}
        path = f"/axis-media/media.amp?camera={channel}"

    elif brand_lower in ("hanwha", "samsung"):
        # Hanwha: /profile{channel}/media.smp
        path = f"/profile{channel}/media.smp"

    else:
        # Generic RTSP / ONVIF NVR
        path = f"/ch{channel}"

    return f"rtsp://{auth}{clean_host}:{port}{path}"


def probe_single_channel(rtsp_url: str, timeout_seconds: float = 2.5) -> bool:
    """
    Attempt to read a single frame from an RTSP stream to verify if the channel is active.
    """
    cap = None
    try:
        # OpenCV ffmpeg RTSP options for fast probing
        cap = cv2.VideoCapture(rtsp_url, cv2.CAP_FFMPEG)
        cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(timeout_seconds * 1000))
        cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(timeout_seconds * 1000))

        if not cap.isOpened():
            return False

        ret, frame = cap.read()
        return bool(ret and frame is not None and frame.size > 0)
    except Exception as e:
        logger.debug(f"Channel probe failed for {rtsp_url}: {e}")
        return False
    finally:
        if cap is not None:
            cap.release()


def probe_nvr(
    host: str,
    port: int = 554,
    username: Optional[str] = None,
    password: Optional[str] = None,
    brand: str = "generic",
    channel_count: int = 4,
    subtype: int = 0,
    max_workers: int = 8,
) -> list[dict]:
    """
    Probe all specified channels of an NVR concurrently.
    Returns a list of channel status dictionaries.
    """
    channels_to_probe = []
    for ch in range(1, channel_count + 1):
        url = build_nvr_rtsp_url(
            host=host,
            port=port,
            username=username,
            password=password,
            brand=brand,
            channel=ch,
            subtype=subtype,
        )
        # Redacted URL for safe display (password hidden)
        redacted_url = build_nvr_rtsp_url(
            host=host,
            port=port,
            username=username,
            password="***" if password else None,
            brand=brand,
            channel=ch,
            subtype=subtype,
        )
        channels_to_probe.append((ch, url, redacted_url))

    results = []

    def _worker(item):
        ch_num, full_url, red_url = item
        is_online = probe_single_channel(full_url)
        return {
            "channel_number": ch_num,
            "name": f"NVR Ch {ch_num} ({brand.title()})",
            "rtsp_url": full_url,
            "display_url": red_url,
            "is_online": is_online,
        }

    with ThreadPoolExecutor(max_workers=min(max_workers, channel_count)) as executor:
        for res in executor.map(_worker, channels_to_probe):
            results.append(res)

    results.sort(key=lambda x: x["channel_number"])
    return results
