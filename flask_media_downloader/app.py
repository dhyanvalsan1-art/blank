import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, Any

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.utils import secure_filename
import yt_dlp


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024 * 1024  # 512MB upload cap

BASE_DIR = Path(__file__).resolve().parent
JOBS_DIR = BASE_DIR / "jobs"
JOBS_DIR.mkdir(exist_ok=True)

ALLOWED_UPLOADS = {".mp4"}
TASK_TTL_SECONDS = 60 * 30  # 30 minutes
DOWNLOAD_CLEANUP_DELAY_SECONDS = 30

tasks: Dict[str, Dict[str, Any]] = {}
tasks_lock = threading.Lock()
cleanup_thread_started = False


def update_task(task_id: str, **kwargs: Any) -> None:
    with tasks_lock:
        if task_id in tasks:
            tasks[task_id].update(kwargs)


def create_task() -> str:
    task_id = uuid.uuid4().hex
    task_dir = JOBS_DIR / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    with tasks_lock:
        tasks[task_id] = {
            "id": task_id,
            "status": "queued",
            "progress": 0,
            "stage": "Queued",
            "message": "",
            "error": None,
            "created_at": time.time(),
            "task_dir": str(task_dir),
            "output_path": None,
            "output_filename": None,
        }
    return task_id


def mark_failed(task_id: str, error_message: str) -> None:
    update_task(
        task_id,
        status="failed",
        error=error_message,
        message=error_message,
        stage="Failed",
    )


def mark_complete(task_id: str, output_path: Path) -> None:
    update_task(
        task_id,
        status="completed",
        progress=100,
        stage="Completed",
        output_path=str(output_path),
        output_filename=output_path.name,
    )


def run_ffprobe_duration_seconds(input_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(input_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def convert_to_mp3_with_progress(input_path: Path, output_path: Path, task_id: str, base_progress: int = 70) -> None:
    duration_seconds = run_ffprobe_duration_seconds(input_path)
    duration_ms = max(duration_seconds * 1000.0, 1.0)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-acodec",
        "libmp3lame",
        "-q:a",
        "2",
        "-progress",
        "pipe:1",
        "-nostats",
        str(output_path),
    ]

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        universal_newlines=True,
    )

    if proc.stdout is None:
        raise RuntimeError("Unable to read FFmpeg progress output.")

    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue
        if line.startswith("out_time_ms="):
            out_time_ms = float(line.split("=", 1)[1] or 0)
            conv_pct = max(0, min(100, int((out_time_ms / duration_ms) * 100)))
            total_pct = base_progress + int((conv_pct / 100) * (100 - base_progress))
            update_task(task_id, progress=min(total_pct, 99), stage="Converting")
        elif line == "progress=end":
            update_task(task_id, progress=99, stage="Converting")

    return_code = proc.wait()
    if return_code != 0:
        stderr_out = proc.stderr.read() if proc.stderr else "Unknown FFmpeg error"
        raise RuntimeError(f"FFmpeg conversion failed: {stderr_out.strip()}")


def process_url_task(task_id: str, media_url: str, output_format: str) -> None:
    task_dir = Path(tasks[task_id]["task_dir"])
    download_base = task_dir / "source"
    update_task(task_id, status="running", stage="Downloading", progress=1)

    def hook(d: Dict[str, Any]) -> None:
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes", 0)
            if total > 0:
                pct = int((downloaded / total) * 70)
                update_task(task_id, progress=max(1, min(70, pct)), stage="Downloading")
        elif status == "finished":
            update_task(task_id, progress=70, stage="Download complete")

    ydl_opts = {
        "outtmpl": str(download_base) + ".%(ext)s",
        "progress_hooks": [hook],
        "quiet": True,
        "noplaylist": True,
    }

    if output_format == "mp4":
        ydl_opts["format"] = "bestvideo+bestaudio/best"
        ydl_opts["merge_output_format"] = "mp4"
    else:
        ydl_opts["format"] = "bestaudio/best"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(media_url, download=True)
            downloaded_path = Path(ydl.prepare_filename(info))
            if output_format == "mp4":
                final_output = downloaded_path
                if final_output.suffix.lower() != ".mp4":
                    target = final_output.with_suffix(".mp4")
                    shutil.move(str(final_output), str(target))
                    final_output = target
                update_task(task_id, stage="Finalizing", progress=95)
                mark_complete(task_id, final_output)
                return

            mp3_output = task_dir / f"{downloaded_path.stem}.mp3"
            convert_to_mp3_with_progress(downloaded_path, mp3_output, task_id, base_progress=70)
            mark_complete(task_id, mp3_output)
    except Exception as exc:
        mark_failed(task_id, str(exc))


def process_upload_task(task_id: str, uploaded_file_path: Path) -> None:
    task_dir = Path(tasks[task_id]["task_dir"])
    output_path = task_dir / f"{uploaded_file_path.stem}.mp3"
    try:
        update_task(task_id, status="running", progress=5, stage="Preparing conversion")
        convert_to_mp3_with_progress(uploaded_file_path, output_path, task_id, base_progress=0)
        mark_complete(task_id, output_path)
    except Exception as exc:
        mark_failed(task_id, str(exc))


def cleanup_task_files(task_id: str) -> None:
    with tasks_lock:
        task = tasks.get(task_id)
        if not task:
            return
        task_dir = task.get("task_dir")
    if task_dir and Path(task_dir).exists():
        shutil.rmtree(task_dir, ignore_errors=True)


def delayed_cleanup(task_id: str, delay_seconds: int = DOWNLOAD_CLEANUP_DELAY_SECONDS) -> None:
    time.sleep(delay_seconds)
    cleanup_task_files(task_id)
    with tasks_lock:
        if task_id in tasks:
            tasks.pop(task_id, None)


def periodic_cleanup_worker() -> None:
    while True:
        now = time.time()
        stale_ids = []
        with tasks_lock:
            for task_id, task in tasks.items():
                if now - task.get("created_at", now) > TASK_TTL_SECONDS:
                    stale_ids.append(task_id)
        for task_id in stale_ids:
            cleanup_task_files(task_id)
            with tasks_lock:
                tasks.pop(task_id, None)
        time.sleep(60)


def start_cleanup_worker() -> None:
    global cleanup_thread_started
    if cleanup_thread_started:
        return
    cleanup_thread_started = True
    threading.Thread(target=periodic_cleanup_worker, daemon=True).start()


@app.route("/")
def index():
    return render_template("index.html")


@app.post("/api/start-url")
def start_url():
    payload = request.get_json(silent=True) or {}
    media_url = (payload.get("url") or "").strip()
    output_format = (payload.get("format") or "").strip().lower()

    if not media_url:
        return jsonify({"error": "URL is required."}), 400
    if output_format not in {"mp3", "mp4"}:
        return jsonify({"error": "Format must be mp3 or mp4."}), 400

    task_id = create_task()
    thread = threading.Thread(target=process_url_task, args=(task_id, media_url, output_format), daemon=True)
    thread.start()
    return jsonify({"task_id": task_id})


@app.post("/api/start-upload")
def start_upload():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded."}), 400
    file = request.files["file"]
    if not file.filename:
        return jsonify({"error": "Invalid filename."}), 400

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_UPLOADS:
        return jsonify({"error": "Only MP4 files are allowed."}), 400

    task_id = create_task()
    task_dir = Path(tasks[task_id]["task_dir"])
    safe_name = secure_filename(file.filename)
    uploaded_path = task_dir / safe_name
    file.save(uploaded_path)

    thread = threading.Thread(target=process_upload_task, args=(task_id, uploaded_path), daemon=True)
    thread.start()
    return jsonify({"task_id": task_id})


@app.get("/api/status/<task_id>")
def status(task_id: str):
    with tasks_lock:
        task = tasks.get(task_id)
        if not task:
            return jsonify({"error": "Task not found."}), 404
        response = {
            "id": task["id"],
            "status": task["status"],
            "progress": task["progress"],
            "stage": task["stage"],
            "message": task["message"],
            "error": task["error"],
            "download_url": f"/api/download/{task_id}" if task["status"] == "completed" else None,
            "filename": task["output_filename"],
        }
    return jsonify(response)


@app.get("/api/download/<task_id>")
def download(task_id: str):
    with tasks_lock:
        task = tasks.get(task_id)
        if not task or task.get("status") != "completed" or not task.get("output_path"):
            return jsonify({"error": "File not available."}), 404
        output_path = Path(task["output_path"])
        download_name = task.get("output_filename") or output_path.name

    if not output_path.exists():
        return jsonify({"error": "File no longer exists."}), 410

    threading.Thread(target=delayed_cleanup, args=(task_id,), daemon=True).start()
    return send_file(output_path, as_attachment=True, download_name=download_name)


start_cleanup_worker()


if __name__ == "__main__":
    app.run(debug=True)
