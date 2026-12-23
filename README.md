# Video to Code

A small FastAPI app that turns an uploaded image or video into ASCII-style code art.

## Requirements

- Python 3.10+
- FFmpeg and FFprobe available on `PATH`
- A 64-bit Python environment

## Run

```powershell
py -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
py -m pip install -r requirements.txt
uvicorn main:app --reload
```

Open `http://127.0.0.1:8000`.

## Limits

- 50 MB upload size
- 15 second video duration
- MP4, MOV, WEBM, and MKV inputs
- 40–240 output columns
- 1–30 FPS

Jobs are stored in the system temporary directory and deleted 30 minutes after creation.
