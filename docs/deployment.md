# Plumbline Deployment Guide & Environment Reference

Plumbline is split into two independently deployable services:
- **Backend API (`apps/api`):** FastAPI + SQLite + Tree-sitter container (`apps/api/Dockerfile`).
- **Frontend UI (`apps/web`):** Next.js 15 static/SSR app with offline static **Demo Mode** (`public/demo/`) and automatic backend waking-up detection.

---

## 1. Free-Host Quotas Checked (Render + Vercel)

| Host | Role | Free Tier Quotas | Operational Impact on Plumbline |
| --- | --- | --- | --- |
| **Render (Free Web Service)** | Backend (`apps/api/Dockerfile`) | 512 MB RAM, 0.1 shared CPU, 750 instance hrs/mo, **15 min idle spin-down** (~50s cold start), **ephemeral local disk** | `Dockerfile` intentionally omits heavy `sentence-transformers`/`torch` so memory stays well under 512 MB. Ephemeral disk wipes SQLite on restart; UI shows a **Backend Waking Up** banner with one-click **Switch to Demo Mode** during cold starts. |
| **Vercel (Hobby Plan)** | Frontend (`apps/web`) | 100 GB bandwidth/mo, 1M CDN requests/mo, 100 deployments/day, 1 concurrent build, **non-commercial personal use only** | Easily hosts Next.js 15 + static `public/demo/` JSON bundle with instant CDN delivery even while the backend is sleeping. |

---

## 2. Environment Variable Reference

### Backend (`apps/api`)

| Variable | Default | Required | Purpose |
| --- | --- | --- | --- |
| `PORT` | `8000` | No | TCP port bound by `uvicorn` inside the container (set automatically by Render). |
| `PLUMBLINE_DB` | `.plumbline/plumbline.db` (`/data/plumbline.db` in Docker, `/tmp/plumbline.db` in `render.yaml`) | No | Path to the SQLite database file (or `:memory:`). |
| `PLUMBLINE_CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Yes (prod) | Comma-separated allowed frontend origins (e.g. `https://plumbline.vercel.app`). |
| `GEMINI_API_KEY` | *(unset)* | For `/ask` | Google Gemini API key. If unset, `/ask` returns HTTP 503 while indexing, graph, impact, health, and diff still work. |
| `GEMINI_MODEL` | `gemini-2.5-flash` | No | Gemini model identifier used by `GeminiLLMProvider`. |
| `MAX_REPO_MB` | `200` | No | Hard maximum checked-out repository size in MiB enforced by `FetchLimits`. |
| `FETCH_TIMEOUT_SECONDS` | `120` | No | Wall-clock timeout in seconds for git fetch/checkout operations. |
| `ASK_RATE_LIMIT_MAX` | `20` | No | Maximum `/ask` requests per client IP per rate-limit window. |
| `ASK_RATE_LIMIT_WINDOW_SECONDS` | `60` | No | Sliding window duration in seconds for `/ask` rate limiting. |

### Frontend (`apps/web`)

| Variable | Default | Required | Purpose |
| --- | --- | --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` | `http://127.0.0.1:8000` | Yes (prod) | Public HTTPS base URL of the deployed FastAPI backend (e.g. `https://plumbline-api.onrender.com`). |

---

## 3. Deploying to Free Hosts (No Local Docker Required)

### Backend on Render (Docker Blueprint)
1. Push this repository to GitHub.
2. In Render, click **New -> Blueprint** and select this GitHub repository (Render reads `render.yaml` automatically).
3. Set `GEMINI_API_KEY` (optional) and update `PLUMBLINE_CORS_ORIGINS` to your Vercel URL.
4. Render builds `apps/api/Dockerfile` in the cloud and verifies `/health`.

### Frontend on Vercel (Hobby)
1. In Vercel, click **Add New -> Project** and import this GitHub repository.
2. Set **Root Directory** to `apps/web`.
3. Add environment variable `NEXT_PUBLIC_API_BASE_URL=https://<your-render-service>.onrender.com`.
4. Deploy. Visitors can browse immediately in **Demo Mode** if the Render free instance is waking up.

---

## 4. Running Locally with Docker (Optional)

```bash
cd apps/api
docker build -t plumbline-api .
docker run --rm -p 8000:8000 \
  -e PLUMBLINE_CORS_ORIGINS="http://localhost:3000" \
  -e GEMINI_API_KEY="${GEMINI_API_KEY:-}" \
  plumbline-api
```

---

## 5. Readiness Probes & Smoke Test

- **Liveness:** `GET /health` -> `{"status": "ok", "version": "..."}`
- **Readiness:** `GET /ready` -> checks SQLite DB schema (`db`) and chunks/symbols/FTS5 lexical index availability (`index`), returning HTTP `200` (`{"status": "ready", "checks": {"db": true, "index": true}}`) or HTTP `503` on failure.

Run the deployment smoke test against your local or deployed URLs:

```bash
python scripts/smoke_test.py \
  --api-url https://plumbline-api.onrender.com \
  --web-url https://plumbline.vercel.app \
  --retries 12 \
  --retry-delay 5
```
