"""
Cookiecast downloader backend.
"""
import os, re, base64, shutil, tempfile, time, uuid
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse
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

DATA_DIR     = Path(tempfile.gettempdir()) / "cookiecast"
DATA_DIR.mkdir(parents=True, exist_ok=True)
COOKIES_PATH = DATA_DIR / "cookies.txt"

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
YOUTUBE_RE     = re.compile(r"^https?://(www\.|m\.)?(youtube\.com|youtu\.be)/", re.I)

def load_cookies_from_env():
    b64 = os.environ.get("COOKIES_B64", "")
    if b64 and not COOKIES_PATH.exists():
        try:
            COOKIES_PATH.write_bytes(base64.b64decode(b64))
            print("✅ Cookies loaded from env")
        except Exception as e:
            print(f"⚠️ Cookie load failed: {e}")

load_cookies_from_env()

def clean_url(url: str) -> str:
    url = url.strip()
    url = re.sub(r'[?&]si=[^&]*', '', url)
    url = re.sub(r'[?&]feature=[^&]*', '', url)
    return url.rstrip('?&')

def require_admin(x_admin_password: Optional[str] = Header(None)):
    if not ADMIN_PASSWORD:
        raise HTTPException(500, "ADMIN_PASSWORD not configured")
    if x_admin_password != ADMIN_PASSWORD:
        raise HTTPException(401, "Invalid admin password")
    return True

@app.get("/")
def health():
    load_cookies_from_env()
    return {"ok": True, "service": "cookiecast", "cookies": COOKIES_PATH.exists()}

@app.get("/ping")
def ping():
    load_cookies_from_env()
    return {"ok": True, "ts": int(time.time()), "cookies": COOKIES_PATH.exists()}

@app.post("/admin/cookies", dependencies=[Depends(require_admin)])
async def upload_cookies(cookies: UploadFile = File(...)):
    data = await cookies.read()
    if not data: raise HTTPException(400, "Empty file")
    COOKIES_PATH.write_bytes(data)
    return {"ok": True, "size": len(data), "saved_at": int(time.time())}

@app.delete("/admin/cookies", dependencies=[Depends(require_admin)])
def delete_cookies():
    if COOKIES_PATH.exists(): COOKIES_PATH.unlink()
    return {"ok": True}

@app.get("/admin/cookies")
async def admin_ui(x_admin_password: Optional[str] = Header(None)):
    if x_admin_password:
        if x_admin_password != ADMIN_PASSWORD:
            raise HTTPException(401, "Invalid admin password")
        if not COOKIES_PATH.exists():
            return JSONResponse({"present": False})
        st = COOKIES_PATH.stat()
        return JSONResponse({"present": True, "size": st.st_size, "updated_at": int(st.st_mtime)})
    html = Path(__file__).parent / "admin.html"
    if html.exists():
        return HTMLResponse(html.read_text())
    return JSONResponse({"present": COOKIES_PATH.exists()})

def get_format(fmt: str, quality: str) -> str:
    return "bestaudio/best" if fmt == "mp3" else "best"  # always works
    # old code below (disabled)
    """Always returns a working format string with multiple fallbacks."""
    if fmt == "mp3":
        return "bestaudio/best"
    # Video format with many fallbacks — never fails
    if quality == "best":
        return "bestvideo+bestaudio/best"
    q = quality.replace("p","")
    return (
        f"bestvideo[height<={q}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={q}]+bestaudio/"
        f"bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo+bestaudio/"
        f"best"
    )

def do_download(url: str, format: str = "mp4", quality: str = "720"):
    load_cookies_from_env()
    url = clean_url(url)

    if not YOUTUBE_RE.match(url):
        raise HTTPException(400, "Invalid YouTube URL")
    if format not in {"mp4", "mp3"}:
        raise HTTPException(400, "format must be mp4 or mp3")

    workdir      = Path(tempfile.mkdtemp(prefix="cc_"))
    out_template = str(workdir / f"{uuid.uuid4().hex}.%(ext)s")
    fmt          = get_format(format, quality)

    ydl_opts = {
        "format"    : fmt,
        "outtmpl"   : out_template,
        "quiet"     : True,
        "noprogress": True,
        "geo_bypass": True,
        "retries"   : 5,
        "extractor_args": {
            "youtube": {
                "player_client": ["ios", "android", "web"],
            }
        },
    }

    if format == "mp3":
        ydl_opts["postprocessors"] = [{
            "key"             : "FFmpegExtractAudio",
            "preferredcodec"  : "mp3",
            "preferredquality": "320",
        }]
    else:
        ydl_opts["merge_output_format"] = "mp4"

    if COOKIES_PATH.exists():
        ydl_opts["cookiefile"] = str(COOKIES_PATH)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info  = ydl.extract_info(url, download=True)
            final = Path(ydl.prepare_filename(info))
            if format == "mp3":
                final = final.with_suffix(".mp3")
            elif not final.exists():
                # find any mp4 in workdir
                mp4s = list(workdir.glob("*.mp4"))
                if mp4s:
                    final = mp4s[0]
                else:
                    files = list(workdir.iterdir())
                    if files: final = files[0]
    except yt_dlp.utils.DownloadError as e:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(400, f"yt-dlp error: {e}")
    except Exception as e:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(500, f"Server error: {e}")

    if not final.exists():
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(500, "Output file not found")

    title    = (info.get("title") or "video").strip()
    safe     = re.sub(r"[^\w\-. ]+", "_", title)[:120]
    filename = f"{safe}.{'mp3' if format == 'mp3' else 'mp4'}"

    return FileResponse(
        path=str(final),
        filename=filename,
        media_type="audio/mpeg" if format == "mp3" else "video/mp4",
        background=BackgroundTask(shutil.rmtree, workdir, True),
    )

@app.post("/download")
async def download(
    url    : str = Form(...),
    format : str = Form("mp4"),
    quality: str = Form("720"),
):
    return do_download(url, format, quality)

@app.get("/get")
async def download_get(url: str, format: str = "mp4", quality: str = "720"):
    return do_download(url, format, quality)
