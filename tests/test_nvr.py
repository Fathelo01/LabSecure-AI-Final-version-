"""
Unit tests for NVR Multi-Channel RTSP URL Generator and Prober.
"""

from backend.utils.nvr_utils import build_nvr_rtsp_url


def test_build_hikvision_rtsp_url():
    url_main = build_nvr_rtsp_url(
        host="192.168.1.100",
        port=554,
        username="admin",
        password="password123",
        brand="hikvision",
        channel=1,
        subtype=0,
    )
    assert url_main == "rtsp://admin:password123@192.168.1.100:554/Streaming/Channels/101"

    url_sub = build_nvr_rtsp_url(
        host="192.168.1.100",
        port=554,
        username="admin",
        password="password123",
        brand="hikvision",
        channel=3,
        subtype=1,
    )
    assert url_sub == "rtsp://admin:password123@192.168.1.100:554/Streaming/Channels/302"


def test_build_dahua_rtsp_url():
    url = build_nvr_rtsp_url(
        host="10.0.0.50",
        port=554,
        username="admin",
        password="pass",
        brand="dahua",
        channel=2,
        subtype=0,
    )
    assert url == "rtsp://admin:pass@10.0.0.50:554/cam/realmonitor?channel=2&subtype=0"


def test_build_uniview_rtsp_url():
    url = build_nvr_rtsp_url(
        host="192.168.0.200",
        port=554,
        username="admin",
        password="123",
        brand="uniview",
        channel=4,
        subtype=0,
    )
    assert url == "rtsp://admin:123@192.168.0.200:554/ch4/main"


def test_build_reolink_rtsp_url():
    url = build_nvr_rtsp_url(
        host="192.168.1.60",
        port=554,
        username="admin",
        password="sec",
        brand="reolink",
        channel=1,
        subtype=0,
    )
    assert url == "rtsp://admin:sec@192.168.1.60:554/h264Preview_01_main"


def test_build_axis_rtsp_url():
    url = build_nvr_rtsp_url(
        host="192.168.1.75",
        port=554,
        username="root",
        password="pass",
        brand="axis",
        channel=1,
        subtype=0,
    )
    assert url == "rtsp://root:pass@192.168.1.75:554/axis-media/media.amp?camera=1"


def test_build_generic_nvr_url():
    url = build_nvr_rtsp_url(
        host="192.168.1.99",
        port=8554,
        username="user",
        password="pwd",
        brand="generic",
        channel=5,
    )
    assert url == "rtsp://user:pwd@192.168.1.99:8554/ch5"
