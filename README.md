# Cookiecast API

FastAPI + yt-dlp + ffmpeg backend for the Cookiecast YouTube downloader.

## Deploy on Render

1. Push to GitHub.
2. Render → **New → Web Service** → connect repo.
3. **Root Directory:** `server`. Render auto-detects the Dockerfile.
4. Add env vars:
   - `ADMIN_PASSWORD` — long random string. Required for the admin panel.
   - `ALLOWED_ORIGINS` — your frontend URL, e.g. `https://your-app.lovable.app` (comma-separate multiples). Use `*` only for testing.
5. **Add a Persistent Disk** (Settings → Disks → Add disk):
   - Mount path: `/data`
   - Size: 1 GB
   This keeps `cookies.txt` across restarts. Without it, Render's free tier wipes the cookie when the instance sleeps.
6. Deploy, copy the URL (e.g. `https://cookiecast-api.onrender.com`).

## Wire it to the frontend

- Open the app → click **API** (top-right) → paste your Render URL → Save.
- Go to **/admin** → enter your `ADMIN_PASSWORD` → upload `cookies.txt`.

## Stop Render from sleeping (free tier)

Render's free tier spins the service down after ~15 min idle. The frontend pings `/ping` every 10 min while open, but that only helps when someone has the tab open. For 24/7 uptime, set up an external pinger:

- **UptimeRobot** (free): add an HTTP monitor for `https://your-app.onrender.com/ping` every 5 min.
- **cron-job.org** (free): same idea.

Both keep the dyno warm without you keeping a tab open.

## Endpoints

| Method | Path | Auth | Notes |
| --- | --- | --- | --- |
| GET | `/` | — | health |
| GET | `/ping` | — | keep-alive |
| POST | `/download` | — | form: `url`, `format`, `quality` → returns file. Uses stored cookies automatically. |
| POST | `/admin/cookies` | `X-Admin-Password` | upload `cookies.txt` |
| GET | `/admin/cookies` | `X-Admin-Password` | status (size, updated_at) |
| DELETE | `/admin/cookies` | `X-Admin-Password` | remove cookies |

## Local dev

```bash
cd server
pip install -r requirements.txt
# install ffmpeg via your OS
ADMIN_PASSWORD=test uvicorn main:app --reload --port 8000
```

## Getting cookies.txt

Use the **Get cookies.txt LOCALLY** browser extension while signed into YouTube, export, upload via /admin. Use a throwaway Google account.
