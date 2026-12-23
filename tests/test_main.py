from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


client = TestClient(main.app)


def test_frame_to_ascii_produces_a_grid():
    from PIL import Image

    lines = main.frame_to_ascii(Image.new("L", (100, 50), color=128).convert("RGB"), cols=40)
    assert len(lines) == 10
    assert all(len(line) == 40 for line in lines)


def test_create_job_rejects_unsupported_extension():
    response = client.post(
        "/jobs",
        files={"file": ("clip.txt", b"not a video", "text/plain")},
    )
    assert response.status_code == 400
    assert "Unsupported" in response.json()["detail"]


def test_create_job_rejects_long_video():
    with patch.object(main, "probe_duration_seconds", return_value=16.0):
        response = client.post(
            "/jobs",
            files={"file": ("clip.mp4", b"fake video", "video/mp4")},
        )
    assert response.status_code == 400
    assert "duration" in response.json()["detail"]


def test_create_job_returns_service_unavailable_when_ffprobe_is_missing():
    with patch.object(main.subprocess, "run", side_effect=FileNotFoundError):
        response = client.post(
            "/jobs",
            files={"file": ("WhatsApp Video.mp4", b"fake video", "video/mp4")},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "ffprobe/ffmpeg not installed or not in PATH"


def test_frontend_assets_and_favicon_are_served():
    assert client.get("/").status_code == 200
    assert client.get("/styles.css").status_code == 200
    assert client.get("/app.js").status_code == 200
    assert client.get("/favicon.ico").status_code == 204
