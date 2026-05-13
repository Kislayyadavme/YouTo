"""
Cookiecast downloader backend.
- POST /download         public, accepts a YouTube URL, returns the file
- POST /admin/cookies    admin-only, uploads cookies.txt that all downloads use
- GET  /admin/cookies    admin-only, returns metadata (size, mtime)
- DELETE /admin/cookies  admin-only, removes stored cookies
- GET  /ping             keep-alive (also returns whether cookies are loaded)
"""
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask
import yt_dlp

app = FastAPI(title="Cookiecast API")

ALLOWED_ORIGINS = os.environ.get("ALLOWED_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in ALLOWED_ORIGINS],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# Persistent path. Add a Render Disk mounted at /data for true persistence
# across deploys & sleeps. Falls back to /tmp if /data isn't writable.
DATA_DIR = Path("/data" if os.access("/data", os.W_OK) else tempfile.gettempdir()) / "cookiecast"
DATA_DIR.mkdir(parents=True, exist_ok=True)
COOKIES_PATH = DATA_DIR / "cookies.txt"

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
YOUTUBE_RE = re.compile(r"^https?://(www\.|m\.)?(youtube\.com|youtu\.be)/", re.I)


def require_admin(x_admin_password: Optional[str] = Header(None)):
    if not ADMIN_PASSWORD:
        raise HTTPException(500, "ADMIN_PASSWORD not configured on the server")
    if x_admin_password != ADMIN_PASSWORD:
        raise HTTPException(401, "Invalid admin password")
    return True


@app.get("/")
def health():
    return {"ok": True, "service": "cookiecast", "cookies": COOKIES_PATH.exists()}


@app.get("/ping")
def ping():
    """Keep-alive endpoint. Hit this every ~10 min to stop Render from sleeping."""
    return {
        "ok": True,
        "ts": int(time.time()),
        "cookies": COOKIES_PATH.exists(),
    }


# ---- Admin: cookie management ----
@app.post("/admin/cookies", dependencies=[Depends(require_admin)])
async def upload_cookies(cookies: UploadFile = File(...)):
    data = await cookies.read()
    if not data:
        raise HTTPException(400, "Empty file")
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(400, "Cookies file too large (max 2MB)")
    head = data[:200].decode("utf-8", errors="ignore")
    if "# Netscape HTTP Cookie File" not in head and "youtube.com" not in head.lower():
        raise HTTPException(400, "Doesn't look like a Netscape cookies.txt for YouTube")
    COOKIES_PATH.write_bytes(data)
    return {"ok": True, "size": len(data), "saved_at": int(time.time())}


@app.get("/admin/cookies", dependencies=[Depends(require_admin)])
def cookies_status():
    if not COOKIES_PATH.exists():
        return {"present": False}
    st = COOKIES_PATH.stat()
    return {"present": True, "size": st.st_size, "updated_at": int(st.st_mtime)}


@app.delete("/admin/cookies", dependencies=[Depends(require_admin)])
def delete_cookies():
    if COOKIES_PATH.exists():
        COOKIES_PATH.unlink()
    return {"ok": True}


# ---- Public: download ----
@app.post("/download")
async def download(
    url: str = Form(...),
    format: str = Form("mp4"),
    quality: str = Form("best"),
):
    url = url.split("&")[0].split("?si=")[0].strip()
    if not YOUTUBE_RE.match(url):
        raise HTTPException(400, "Invalid YouTube URL")
    if format not in {"mp4", "mp3"}:
        raise HTTPException(400, "format must be mp4 or mp3")

    workdir = Path(tempfile.mkdtemp(prefix="cc_"))
    out_template = str(workdir / f"{uuid.uuid4().hex}.%(ext)s")

    if format == "mp3":
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": out_template,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "320" if quality == "best" else ("192" if quality == "1080" else "128"),
            }],
            "quiet": True,
            "noprogress": True,
        }
    else:
        fmt = "bv*+ba/b" if quality == "best" else f"bv*[height<={quality}]+ba/b[height<={quality}]"
        ydl_opts = {
            "format": fmt,
            "outtmpl": out_template,
            "merge_output_format": "mp4",
            "quiet": True,
            "noprogress": True,
        }

    if COOKIES_PATH.exists():
        ydl_opts["cookiefile"] = str(COOKIES_PATH)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            final = Path(ydl.prepare_filename(info))
            if format == "mp3":
                final = final.with_suffix(".mp3")
            elif not final.exists():
                final = final.with_suffix(".mp4")
    except yt_dlp.utils.DownloadError as e:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(400, f"yt-dlp error: {e}") from e
    except Exception as e:  # noqa: BLE001
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(500, f"Server error: {e}") from e

    if not final.exists():
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(500, "Output file not found")

    title = (info.get("title") or "video").strip()
    safe = re.sub(r"[^\w\-. ]+", "_", title)[:120]
    filename = f"{safe}.{'mp3' if format == 'mp3' else 'mp4'}"

    return FileResponse(
        path=str(final),
        filename=filename,
        media_type="audio/mpeg" if format == "mp3" else "video/mp4",
        background=BackgroundTask(shutil.rmtree, workdir, True),
    )


@app.get("/get")
async def download_get(url: str, format: str = "mp4", quality: str = "720"):
    return await download(url=url, format=format, quality=quality)
