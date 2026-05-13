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
YOUTUBE_RE = re.compile(r"^https?://(www\.|m\.)?(youtube\.com|youtu\.be)/", re.I)

def load_cookies_from_env():
    b64 = os.environ.get("COOKIES_B64", "")
    if b64 and not COOKIES_PATH.exists():
        try:
            COOKIES_PATH.write_bytes(base64.b64decode(b64))
            print("Cookies loaded from env")
        except Exception as e:
            print(f"Cookie load failed: {e}")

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

def get_ydl_opts(fmt: str, quality: str, out_template: str) -> dict:
    # Try multiple clients — tv_embedded never needs signature solving
    clients = ["tv_embedded", "android_vr", "web_creator"]

    if fmt == "mp3":
        format_str = "bestaudio/best"
    else:
        q = quality.replace("p", "")
        if quality == "best":
            format_str = "bestvideo+bestaudio/best"
        else:
            format_str = f"bestvideo[height<={q}]+bestaudio/best"

    opts = {
        "format"    : format_str,
        "outtmpl"   : out_template,
        "quiet"     : True,
        "noprogress": True,
        "geo_bypass": True,
        "retries"   : 5,
        "merge_output_format": "mp4",
        "extractor_args": {
            "youtube": {
                "player_client": clients,
            }
        },
        "http_headers": {
            "User-Agent": "com.google.android.youtube/19.29.37 (Linux; U; Android 14) gzip",
        },
    }

    if COOKIES_PATH.exists():
        opts["cookiefile"] = str(COOKIES_PATH)

    if fmt == "mp3":
        opts["postprocessors"] = [{
            "key"             : "FFmpegExtractAudio",
            "preferredcodec"  : "mp3",
            "preferredquality": "320",
        }]

    return opts

@app.get("/")
def root():
    load_cookies_from_env()
    return {"ok": True, "service": "cookiecast", "cookies": COOKIES_PATH.exists()}

@app.get("/ping")
def ping():
    load_cookies_from_env()
    return {"ok": True, "ts": int(time.time()), "cookies": COOKIES_PATH.exists()}

@app.post("/admin/cookies", dependencies=[Depends(require_admin)])
async def upload_cookies(cookies: UploadFile = File(...)):
    data = await cookies.read()
    if not data:
        raise HTTPException(400, "Empty file")
    COOKIES_PATH.write_bytes(data)
    return {"ok": True, "size": len(data), "saved_at": int(time.time())}

@app.delete("/admin/cookies", dependencies=[Depends(require_admin)])
def delete_cookies():
    if COOKIES_PATH.exists():
        COOKIES_PATH.unlink()
    return {"ok": True}

@app.get("/admin/cookies")
async def admin_ui(x_admin_password: Optional[str] = Header(None)):
    if x_admin_password:
        if x_admin_password != ADMIN_PASSWORD:
            raise HTTPException(401, "Invalid admin password")
        if not COOKIES_PATH.exists():
            return JSONResponse({"present": False})
        st = COOKIES_PATH.stat()
        return JSONResponse({
            "present"   : True,
            "size"      : st.st_size,
            "updated_at": int(st.st_mtime),
        })
    html = Path(__file__).parent / "admin.html"
    if html.exists():
        return HTMLResponse(html.read_text())
    return JSONResponse({"present": COOKIES_PATH.exists()})

def do_download(url: str, format: str = "mp4", quality: str = "720"):
    load_cookies_from_env()
    url = clean_url(url)

    if not YOUTUBE_RE.match(url):
        raise HTTPException(400, "Invalid YouTube URL")
    if format not in {"mp4", "mp3"}:
        raise HTTPException(400, "format must be mp4 or mp3")

    workdir      = Path(tempfile.mkdtemp(prefix="cc_"))
    out_template = str(workdir / f"{uuid.uuid4().hex}.%(ext)s")
    ydl_opts     = get_ydl_opts(format, quality, out_template)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

            # Find output file
            if format == "mp3":
                files = list(workdir.glob("*.mp3"))
            else:
                files = list(workdir.glob("*.mp4"))

            if not files:
                files = [f for f in workdir.iterdir() if f.is_file()]

            if not files:
                raise Exception("No output file found")

            final = sorted(files, key=lambda f: f.stat().st_size, reverse=True)[0]

    except yt_dlp.utils.DownloadError as e:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(400, f"yt-dlp error: {e}")
    except Exception as e:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(500, f"Server error: {e}")

    title    = (info.get("title") or "video").strip()
    safe     = re.sub(r"[^\w\-. ]+", "_", title)[:120]
    ext      = "mp3" if format == "mp3" else "mp4"
    filename = f"{safe}.{ext}"

    return FileResponse(
        path=str(final),
        filename=filename,
        media_type="audio/mpeg" if format == "mp3" else "video/mp4",
        background=BackgroundTask(shutil.rmtree, workdir, True),
    )

@app.post("/download")
async def download_post(
    url    : str = Form(...),
    format : str = Form("mp4"),
    quality: str = Form("720"),
):
    return do_download(url, format, quality)

@app.get("/get")
async def download_get(url: str, format: str = "mp4", quality: str = "720"):
    return do_download(url, format, quality)
