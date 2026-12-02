# KnowledgeFlow AI

Private knowledge bases with retrieval-augmented answers. Upload PDF, DOCX, TXT, Markdown, CSV and XLSX files, then search them or ask questions. Every answer cites the exact passages it relies on, and you can open each one in the document viewer.

[![CI](https://github.com/OlehDatsyk/knowledgeflow-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/OlehDatsyk/knowledgeflow-ai/actions/workflows/ci.yml)

**Stack:** FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · PostgreSQL + pgvector · React 19 · TypeScript · Vite · Tailwind CSS v4 · Radix UI (shadcn-style components) · Lucide icons.

## What it does

- **Workspaces and roles.** Owner, admin, editor and viewer roles. Every API route is scoped to a workspace and checks membership, so one workspace cannot read another's data.
- **Knowledge bases and collections.** Each knowledge base has its own embedding model, chunking and retrieval settings. Collections control visibility: everyone, editors and above, or private.
- **Ingestion pipeline.** Files are checked by content signature, and zip bombs and macro documents are rejected. Each file is parsed, normalised and chunked with exact character offsets, then embedded and indexed by a background job queue with retries. Re-indexing builds the new index next to the old one and swaps them atomically.
- **Hybrid retrieval.** pgvector cosine similarity and PostgreSQL full-text search are fused with Reciprocal Rank Fusion, then reranked by term coverage and de-duplicated. The retrieved context is kept within a size budget. Every retrieval stores diagnostics.
- **Grounded answers.** Answers use OpenAI, Anthropic or Gemini models with `[S1]`-style citations, and invalid citations are removed. If the evidence is weak, the app says so instead of calling a model. Retrieved text is treated as untrusted data: instruction-like passages are flagged and cannot break out of the prompt.
- **Works without API keys.** A free local embedder (feature hashing, keyword-level) handles embeddings. Without a generation model, chat returns the most relevant cited passages.
- **Search, document viewer, analytics, usage quotas and audit log.** Analytics come only from real records. Billing is not implemented and is clearly labelled as a future integration.
- **Security.**
  - Passwords are hashed with argon2.
  - Access tokens are short-lived JWTs. Refresh tokens are rotated httpOnly cookies, and reuse of an old token revokes the whole token family.
  - CSRF header check, rate limits, CSP and other security headers.
  - API keys are encrypted at rest and only the last four characters are ever shown.
  - File downloads use short-lived signed URLs.

## Quick start

**Easiest (Docker Desktop required):** double-click **`Start App.bat`** (Windows) or **`Start App (Mac).command`** (macOS). The script creates a `.env` with random secrets, starts PostgreSQL and the app, and opens <http://localhost:8090>.

**Manual (Docker):**

```bash
cp .env.example .env          # then set JWT_SECRET_KEY and ENCRYPTION_KEY to random values
docker compose up --build     # http://localhost:8090
```

**Development setup** (hot reload, separate API and UI): see [INSTRUCTION.md](INSTRUCTION.md).

## Deploy to Render for free

`render.yaml` is a free-tier Blueprint: one Docker web service plus one free Render PostgreSQL database with pgvector.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/OlehDatsyk/knowledgeflow-ai)

1. Click the button above, or fork this repository to your GitHub account.
2. In Render, choose **New → Blueprint**, select the repository, and click **Apply**.
3. Wait for the deploy. Open `https://<service>.onrender.com/api/health/ready` and confirm `"status": "ok"`.

Free-tier caveats:

- The service sleeps after 15 minutes idle, and the next request takes about a minute.
- The free database **expires after 30 days** and is limited to 1 GB.

If your Render account already has its one free database, or you want data to last longer, use `render-external-db.yaml` with a free Neon or Supabase database instead. Details are in [INSTRUCTION.md](INSTRUCTION.md#deploy-to-render-free).

## Costs

The app itself costs nothing to run locally or on Render's free tier. Optional AI providers bill you directly: OpenAI or Gemini for embeddings, and OpenAI, Anthropic or Gemini for answers. Usage and token counts are recorded per workspace, and you can set quotas.

## Retrieval quality

A synthetic evaluation (28 questions, 4 off-topic questions, 6 documents) runs in the test suite with the free local embedder. Hybrid search reaches recall@3 = 0.89, MRR = 0.88 and precision@1 = 0.89. Off-topic questions are rejected 75% of the time. The misses are paraphrases with no shared words, which a keyword-level embedder cannot match. Results on your documents will differ.

See [PROJECT_REVIEW.md](PROJECT_REVIEW.md) for the method, full results and known limitations.

## Project layout

```
backend/    FastAPI app (app/), Alembic migrations, tests, evaluation, smoke-test script
frontend/   React + TypeScript single-page app
docker/     container entrypoint
Dockerfile  single image: builds the UI, serves UI + API from one process
render.yaml free Render Blueprint
```

## Documentation

- [INSTRUCTION.md](INSTRUCTION.md): setup, configuration, deployment and operations
- [PROJECT_REVIEW.md](PROJECT_REVIEW.md): architecture, security audit, evaluation and limitations
- [SECURITY.md](SECURITY.md): security model and how to report issues
- [CHANGELOG.md](CHANGELOG.md)

## License

[MIT](LICENSE)
