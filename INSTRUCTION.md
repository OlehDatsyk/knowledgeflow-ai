# KnowledgeFlow AI: setup and operations

## 1. Run with Docker (recommended)

Requirements: Docker Desktop.

- **Windows:** double-click `Start App.bat`.
- **macOS:** double-click `Start App (Mac).command`. If macOS blocks it, right-click it and choose **Open**.

The script:

1. Creates `.env` with random `JWT_SECRET_KEY`, `ENCRYPTION_KEY` and `POSTGRES_PASSWORD`, only if `.env` does not exist yet.
2. Runs `docker compose up -d --build`, which starts PostgreSQL 17 with pgvector and the app container. The app applies migrations on start.
3. Waits for `/api/health/ready`, then opens <http://localhost:8090>.

Register an account; you get your own workspace. Stop the app with `docker compose down`. Your data stays in the `pgdata` volume. `docker compose down -v` deletes all data.

The worker runs inside the app container by default. To run it as a separate container instead:

```bash
EMBEDDED_WORKER=false docker compose --profile worker up -d
```

## 2. Development setup

Requirements: Python 3.12, Node 22 or newer, and Docker (for PostgreSQL).

```bash
# PostgreSQL + pgvector on 127.0.0.1:5442 (matches the default DATABASE_URL)
docker run -d --name kf-pg -p 127.0.0.1:5442:5432 \
  -e POSTGRES_USER=knowledgeflow -e POSTGRES_PASSWORD=knowledgeflow -e POSTGRES_DB=knowledgeflow \
  pgvector/pgvector:pg17

# Backend
cd backend
python -m venv .venv
.venv/Scripts/activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:get_app --factory --reload --port 8000

# Frontend (second terminal)
cd frontend
npm ci
npm run dev                       # http://localhost:5173, proxies /api to :8000
```

Use `127.0.0.1` rather than `localhost` in `DATABASE_URL`. On some Windows setups, `localhost` resolves to IPv6 first and the connection hangs.

### Checks

```bash
# backend
ruff check . && ruff format --check . && mypy app && pytest -q
EVAL_REPORT=evaluation/retrieval_report.json pytest tests/test_retrieval_eval.py -q   # refresh eval report

# frontend
npm run lint && npm run typecheck && npm test && npm run build
```

The tests need the PostgreSQL container. They create and reset a separate `knowledgeflow_test` database, which you can override with `TEST_DATABASE_URL`. Tests never call real AI providers: provider HTTP calls go through a mock transport.

## 3. Configuration

All settings are environment variables; see `.env.example` for the full list with comments. Empty values are ignored. The ones that matter most:

| Variable | Purpose |
| --- | --- |
| `APP_ENV` | Set to `production` in deployments. This enforces a strong `JWT_SECRET_KEY` and Secure cookies. |
| `JWT_SECRET_KEY` | Signs access tokens and download links. Random, at least 32 characters. |
| `ENCRYPTION_KEY` | Encrypts stored AI keys. If you change it, saved keys become unreadable and admins must re-enter them. |
| `DATABASE_URL` | PostgreSQL with the `vector` extension available. `postgres://` URLs are accepted. |
| `STORAGE_BACKEND` | `database` (default; files stored in PostgreSQL), `local` (disk), or `s3` (any S3-compatible store). |
| `EMBEDDED_WORKER` | Run background jobs inside the web process (`true`), or use `python -m app.worker`. |
| `PLATFORM_AI_KEYS_ENABLED` | If `true`, the server's `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` are available to every workspace. Default `false`. |
| `MAX_UPLOAD_MB`, `QUOTA_*` | Upload limits and per-workspace quotas. |
| `SMTP_*` | Needed for password-reset emails. Without SMTP, reset links are only printed to the console in development, and are never sent in production. |

### AI providers

AI providers are optional. Admins add keys in **AI settings** inside the app. Keys are stored encrypted, and only the last four characters are ever shown.

- **Embeddings:** `local-hash-384` (free; matches words, not meaning), OpenAI `text-embedding-3-small`/`-large`, or Gemini `gemini-embedding-001`.
- **Answers:** any OpenAI, Anthropic or Gemini chat model your key can use. Suggested models are listed in the UI.
- **Test connection** calls the provider's free model-list endpoint, not a paid completion.
- **Billing:** embedding documents and generating answers are billed by the provider. To switch an existing knowledge base to a paid embedder, open **Settings → Change settings and re-index**. This re-embeds every chunk, and the dialog warns you first.

## 4. Deploy to Render (free)

The free Blueprint in `render.yaml` creates:

- **`knowledgeflow-ai`:** a Docker web service on the free plan. It builds the UI, applies migrations on start, and runs the job worker in-process.
- **`knowledgeflow-db`:** a free Render PostgreSQL 17 database. pgvector is enabled by the first migration. `ipAllowList: []` blocks access from outside Render.
- **Generated values:** a random `JWT_SECRET_KEY` and `ENCRYPTION_KEY`. `FRONTEND_URL` and `BACKEND_URL` are derived automatically from Render's `RENDER_EXTERNAL_URL`.

Steps:

1. Push the repository to GitHub.
2. Go to <https://dashboard.render.com> and choose **New → Blueprint**. Connect the repository and click **Apply**. Leave the optional key fields empty unless you want server-wide AI keys.
3. The first build takes about 5–10 minutes. Open `https://<service>.onrender.com/api/health/ready`; it should show `"status": "ok"`, a pgvector version, and `"worker": {"alive": 1}`.
4. Optionally run the end-to-end smoke test. It uses synthetic data, makes no paid calls, and deletes what it creates:
   ```bash
   cd backend && python scripts/smoke_test.py https://<service>.onrender.com
   ```

### Free-tier limits

- **Sleep:** the web service sleeps after 15 minutes without traffic. The first request after that takes about a minute. Jobs queued before sleep resume on wake.
- **Memory:** 512 MB RAM. Very large PDFs or spreadsheets may be slow; the upload limit is set to 10 MB in the Blueprint.
- **Database lifetime:** the free Render PostgreSQL **expires 30 days after creation**, with a 14-day grace period to upgrade, and is capped at 1 GB. Uploaded files are stored in the database, so the Blueprint lowers the storage quota to 200 MB per workspace.

### Keeping data longer than 30 days, still free

Use an external PostgreSQL that supports pgvector, such as the free tiers of Neon or Supabase. This is also the way to go if your Render account already has its one free database: Render allows only one, and a second Blueprint database fails with "cannot have more than one active free tier database".

`render-external-db.yaml` is the same free web service without a Render database:

1. Create the database and copy its connection string. On Neon (free plan, no card): create a project and copy the connection string from **Connect**. Keep `sslmode=require` if it is in the URL.
2. In Render, choose **New → Blueprint**, select the repository, and set **Blueprint Path** to `render-external-db.yaml`.
3. Paste the connection string into the `DATABASE_URL` field. Render stores it as a secret. Leave the other optional fields empty, then click **Deploy Blueprint**.
4. Migrations create the `vector` extension on first start. On Supabase you may need to enable `vector` once under **Database → Extensions**.

The Blueprint lowers the storage quota to 150 MB per workspace to fit Neon's 0.5 GB free storage.

### Upgrading later

- **Paid Render PostgreSQL:** no expiry, backups included. Change `plan` in the database block.
- **Starter web service:** no sleeping. A separate background worker can then be added with `startCommand: /app/start.sh worker` and `EMBEDDED_WORKER=false`.
- **Object storage:** set `STORAGE_BACKEND=s3` with Cloudflare R2, S3 or MinIO so files no longer use database space.

## 5. Operations

- **Health:**
  - `/api/health` checks that the process is up.
  - `/api/health/ready` checks the database, pgvector (including a cosine query), the migration version, and worker heartbeat and queue size.
- **Migrations:** `alembic upgrade head`. The container runs this on start; set `SKIP_MIGRATIONS=true` to skip it.
- **Backups:** back up PostgreSQL. With `STORAGE_BACKEND=database`, the backup also contains every uploaded file. Free Render databases have no backups.
- **Re-indexing:** changing the embedding model or chunking requires a re-index. Search keeps serving each document's old index until its new one is complete.
- **Rotating `JWT_SECRET_KEY`** signs everyone out. **Rotating `ENCRYPTION_KEY`** requires re-entering AI keys.
- **Audit log:** **Workspace → Audit log** (admins) records membership changes, uploads, deletions, re-indexing, AI-key changes and file downloads. Account events such as sign-ins are recorded without a workspace and are not shown there.

## 6. Troubleshooting

| Symptom | Fix |
| --- | --- |
| Documents stay *Queued* | Check that `/api/health/ready` shows `worker.alive ≥ 1`. On Render free, the service may have been asleep; it continues after waking. |
| *Failed: no API key* on a knowledge base | Its embedding provider has no key. Add one in **AI settings**, or re-index it with the local embedder. |
| Chat says *Not enough evidence* | Retrieval found nothing relevant. Try other wording. With the local embedder, paraphrases that share no words with the documents are not matched; a semantic embedder fixes that. |
| Scanned PDF has no text | OCR is not included. Run OCR first (for example `ocrmypdf`) and upload the result. |
| Signed out after a few minutes | The refresh cookie was blocked. Over plain `http://` on a non-localhost host, set `COOKIE_SECURE=false`, or serve over HTTPS. |
