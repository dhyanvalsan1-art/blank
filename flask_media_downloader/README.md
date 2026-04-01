# Flask Media Downloader

Web app built with Flask + Bootstrap to:
- Download from YouTube/Instagram URL as MP3 or MP4
- Upload MP4 manually and convert to MP3
- Show live progress with a download button on completion
- Auto-clean temporary files

## Requirements

- Python 3.9+
- `ffmpeg` and `ffprobe` available on PATH

Install on Windows (example with winget):

```powershell
winget install Gyan.FFmpeg
```

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000).

## Publish As Website (Render)

This project includes `Dockerfile` + `render.yaml`, so deployment is simple:

1. Push the `flask_media_downloader` folder to a GitHub repository.
2. Log in to [Render](https://render.com/) and click **New +** -> **Blueprint**.
3. Connect your GitHub repo and select it.
4. Render will detect `render.yaml` and create a web service automatically.
5. After build completes, open your Render URL (`https://<your-service>.onrender.com`).

Notes:
- `ffmpeg` is installed in the container via `Dockerfile`.
- App runs with Gunicorn in production.
- Keep the Render plan with enough RAM/CPU for video processing.

## Notes

- Files are processed under `jobs/<task_id>/`.
- Completed tasks are removed shortly after download.
- Stale tasks are removed automatically after 30 minutes.
