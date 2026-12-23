import asyncio
import json
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw, ImageFont


MAX_DURATION_SEC = 15.0
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
JOB_TTL_SEC = 30 * 60
ALLOWED_EXTS = {".mp4", ".mov", ".webm", ".mkv"}
RAMP = np.array(list(" .:-=+*#%@"))

BASE_TMP = Path(tempfile.gettempdir()) / "video_to_code_jobs"
BASE_TMP.mkdir(parents=True, exist_ok=True)

JobStatus = Literal["queued", "processing", "done", "failed"]


@dataclass
class JobRecord:
    job_id: str
    work_dir: Path
    output_path: Path
    created_at: float = field(default_factory=time.time)
    status: JobStatus = "queued"
    error: str | None = None


JOBS: dict[str, JobRecord] = {}
JOB_SEMAPHORE = asyncio.Semaphore(2)
app = FastAPI(title="Video to Code")


def probe_duration_seconds(path: Path) -> float:
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail="ffprobe/ffmpeg not installed or not in PATH",
        ) from exc
    data = json.loads(proc.stdout)
    return float(data["format"]["duration"])


def frame_to_ascii(img: Image.Image, cols: int = 100) -> list[str]:
    width, height = img.size
    if width == 0 or height == 0:
        raise ValueError("Invalid image dimensions")

    rows = max(1, int((height / width) * cols * 0.5))
    gray = np.asarray(
        img.convert("L").resize((cols, rows), Image.Resampling.BILINEAR),
        dtype=np.float32,
    )
    indices = np.clip((gray / 255.0) * (len(RAMP) - 1), 0, len(RAMP) - 1).astype(int)
    return ["".join(row) for row in RAMP[indices]]


def render_ascii_frame(
    lines: list[str],
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    fg: tuple[int, int, int] = (0, 255, 120),
    bg: tuple[int, int, int] = (10, 12, 14),
) -> Image.Image:
    cell_width, cell_height = 8, 14
    width = len(lines[0]) * cell_width
    height = len(lines) * cell_height
    output = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(output)

    for row, line in enumerate(lines):
        draw.text((0, row * cell_height), line, fill=fg, font=font)
    return output


def run_conversion_pipeline(
    input_path: Path,
    output_path: Path,
    cols: int = 100,
    fps: int = 12,
) -> None:
    work_dir = input_path.parent
    frame_dir = work_dir / "source_frames"
    rendered_dir = work_dir / "rendered_frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    rendered_dir.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-vf",
            f"fps={fps}",
            str(frame_dir / "frame_%06d.png"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=120,
    )

    source_frames = sorted(frame_dir.glob("frame_*.png"))
    if not source_frames:
        raise RuntimeError("FFmpeg did not produce any frames")

    font = ImageFont.load_default()
    previous: np.ndarray | None = None
    for index, frame_path in enumerate(source_frames):
        with Image.open(frame_path) as frame:
            gray_frame = np.asarray(frame.convert("L"), dtype=np.float32)
            if previous is not None:
                gray_frame = gray_frame * 0.8 + previous * 0.2
            previous = gray_frame
            smoothed = Image.fromarray(gray_frame.astype(np.uint8), mode="L").convert("RGB")
            lines = frame_to_ascii(smoothed, cols=cols)
            rendered = render_ascii_frame(lines, font)
            rendered.save(rendered_dir / f"rendered_{index:06d}.png")

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-framerate",
            str(fps),
            "-i",
            str(rendered_dir / "rendered_%06d.png"),
            "-i",
            str(input_path),
            "-map",
            "0:v:0",
            "-map",
            "1:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-c:a",
            "aac",
            "-shortest",
            str(output_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=120,
    )


async def process_job(job_id: str, input_path: Path, cols: int, fps: int) -> None:
    job = JOBS.get(job_id)
    if not job:
        return

    async with JOB_SEMAPHORE:
        job.status = "processing"
        try:
            await asyncio.to_thread(
                run_conversion_pipeline,
                input_path,
                job.output_path,
                cols,
                fps,
            )
            job.status = "done"
        except subprocess.TimeoutExpired:
            job.status = "failed"
            job.error = "Conversion timed out"
        except subprocess.CalledProcessError as exc:
            job.status = "failed"
            details = exc.stderr.decode("utf-8", errors="replace").strip() if isinstance(exc.stderr, bytes) else exc.stderr
            job.error = f"FFmpeg failed: {details[-500:]}" if details else f"FFmpeg failed (exit {exc.returncode})"
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
        finally:
            input_path.unlink(missing_ok=True)
            for directory_name in ("source_frames", "rendered_frames"):
                shutil.rmtree(input_path.parent / directory_name, ignore_errors=True)


async def reap_expired_jobs() -> None:
    while True:
        await asyncio.sleep(60)
        cutoff = time.time() - JOB_TTL_SEC
        expired = [job_id for job_id, record in JOBS.items() if record.created_at < cutoff]
        for job_id in expired:
            record = JOBS.pop(job_id, None)
            if record:
                shutil.rmtree(record.work_dir, ignore_errors=True)


@app.on_event("startup")
async def on_startup() -> None:
    for child in BASE_TMP.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
    asyncio.create_task(reap_expired_jobs())


@app.post("/jobs", status_code=202)
async def create_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    cols: int = 100,
    fps: int = 12,
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(status_code=400, detail="Unsupported video format")
    if not 40 <= cols <= 240:
        raise HTTPException(status_code=400, detail="cols must be between 40 and 240")
    if not 1 <= fps <= 30:
        raise HTTPException(status_code=400, detail="fps must be between 1 and 30")

    job_id = uuid.uuid4().hex
    work_dir = BASE_TMP / job_id
    work_dir.mkdir(parents=True, exist_ok=True)
    input_path = work_dir / f"input{ext}"
    output_path = work_dir / "output.mp4"

    written = 0
    try:
        with input_path.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                written += len(chunk)
                if written > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="File exceeds 50 MB limit")
                output.write(chunk)

        duration = probe_duration_seconds(input_path)
        if duration <= 0 or duration > MAX_DURATION_SEC:
            raise HTTPException(
                status_code=400,
                detail=f"Video duration must be between 0 and {MAX_DURATION_SEC:g} seconds",
            )
    except HTTPException:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError) as exc:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"Unable to inspect video: {exc}") from exc
    finally:
        await file.close()

    job = JobRecord(job_id=job_id, work_dir=work_dir, output_path=output_path)
    JOBS[job_id] = job
    background_tasks.add_task(process_job, job_id, input_path, cols, fps)
    return {"job_id": job_id, "status": job.status}


@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    payload: dict[str, object] = {
        "job_id": job.job_id,
        "status": job.status,
        "error": job.error,
    }
    if job.status == "done":
        payload["download_url"] = f"/jobs/{job.job_id}/download"
    return payload


@app.get("/jobs/{job_id}/download")
def download_job(job_id: str):
    job = JOBS.get(job_id)
    if not job or job.status != "done" or not job.output_path.exists():
        raise HTTPException(status_code=404, detail="Output not ready")
    return FileResponse(
        job.output_path,
        media_type="video/mp4",
        filename=f"{job_id}_code.mp4",
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


app.mount("/", StaticFiles(directory="static", html=True), name="static")
