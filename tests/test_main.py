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
