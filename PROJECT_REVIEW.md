# Project review: KnowledgeFlow AI 1.0.0

Review date: 2026-12-02. This document records the architecture, the security and functional audit, how each part was verified, the retrieval evaluation, and the known limitations. It describes what was tested; it does not claim the system is free of defects or that answers are always correct.

## 1. Architecture

```
Browser (React SPA) ──HTTPS──▶ FastAPI (one process)
                                 ├─ /api/auth        accounts, sessions
                                 ├─ /api/workspaces/{id}/…   every data route, membership-checked
                                 ├─ /api/files/{signed-token}  short-lived downloads
                                 ├─ embedded job worker (or `python -m app.worker`)
                                 └─ static SPA (FRONTEND_DIST)
                                        │
                                        ▼
                    PostgreSQL 17 + pgvector
                    ├─ relational data, jobs (SKIP LOCKED), audit, usage
                    ├─ document_chunks + generated tsvector (GIN) for full-text search
                    ├─ chunk_embeddings: vector column, partial HNSW index per dimension
                    └─ file_blobs (default storage; local disk / S3 optional)
```

### Ingestion

Upload → signature validation → stored blob → job → extract (per-type parser) → normalise → chunk (paragraph, then sentence, then hard split, with overlap and exact offsets) → embed in batches → write new chunks and embeddings → atomically swap them for the old ones.

### Retrieval

- **Query side:** query terms with light stemming. One embedding per distinct (provider, model, dimensions) among the selected knowledge bases.
- **Vector search:** filtered by dimension and model, cast to `vector(D)` so the matching HNSW index is used, with a similarity threshold.
- **Full-text search:** PostgreSQL FTS with an OR query.
- **Fusion:** Reciprocal Rank Fusion with k = 60.
- **Filtering:**
  - Keyword-only hits need enough of the query's terms.
  - Local-embedder hits with no shared terms are dropped as hash collisions.
- **Final pass:** rerank (0.7 × normalised RRF + 0.3 × term coverage), near-duplicate removal, then a context budget.

### Answering

- **No evidence:** if retrieval found nothing usable, the app answers "insufficient evidence" without calling a model.
- **Generation:**
  - The model gets an untrusted-excerpt prompt and must answer with `[S#]` citations.
  - Citation labels that don't match a retrieved passage are removed.
  - If no model is configured, or the provider fails, the app falls back to quoting the top passages.
- **Follow-up questions:** short follow-ups are expanded with the previous user question before retrieval.

## 2. Audit findings and fixes

Severity reflects the impact before the fix. Everything below is fixed and covered by a test or a reproducible check.
Items 1–5 were found during the backend audit; items 6–13 during the frontend, browser, packaging and deployment pass.

| # | Area | Finding | Severity | Fix / verification |
|---|---|---|---|---|
| 1 | Authorization | Deleting a non-empty **private** collection would have moved its documents into "no collection", making them visible to every member. | High | Deleting a non-empty collection now returns `409`. Test in `test_isolation.py`. |
| 2 | File serving | Uploaded files are served from the app's own origin, so an inline Markdown/TXT/CSV preview must not be able to run active content. A blanket sandbox also broke the browser's PDF viewer. | Medium | Non-PDF responses carry `CSP: sandbox; default-src 'none'` plus `nosniff`. PDFs are previewed without the sandbox; browsers render them in their own viewer. Previews use 5-minute signed links. Checked in tests and the live browser test. |
| 3 | Limits | An operator-precedence bug in the knowledge-base count limit meant the limit was never enforced. | Medium | Rewritten as `(count or 0) >= 100`; tested. |
| 4 | Retrieval | Off-topic questions could return a heading-only Markdown chunk because of a local-hash collision. | Medium | Heading-only sections are merged into the following section (Markdown and DOCX), and local-embedder hits with zero term overlap are dropped. Off-topic test added. |
| 5 | Retrieval | Singular and plural forms did not match ("dog" vs "dogs"). | Low | A shared light stemmer is used for embedding and term coverage; eval re-run. |
| 6 | Frontend auth | A finished token refresh stayed cached for one more event-loop tick, so a second `401` right after could reuse it instead of signing out. | Medium | The cache is cleared when the promise settles; unit test added. |
| 7 | Frontend upload | Chosen and dropped files were read lazily after the browser had emptied the `FileList`, so uploads from the file picker or drag-and-drop silently added nothing. Found during the live browser test. | High (feature broken) | Files are copied synchronously; regression test added. |
| 8 | Sessions | The refresh cookie was cleared without the same `Secure`/`SameSite` attributes it was set with. | Low | Attributes now match. `COOKIE_SECURE` override added for plain-http self-hosting. |
| 9 | Dependencies | `cryptography` 46.0.7 had 7 published advisories (pip-audit). | High | Upgraded to 51.0.0; `pip-audit` reports no known vulnerabilities. |
| 10 | Dependencies (dev) | `vitest` 3 pulled in `tinypool` and `@vitest/mocker` with critical and moderate advisories. | Medium (development only) | Upgraded to vitest 5.1.2; `npm audit` reports 0 vulnerabilities, including dev dependencies. |
| 11 | Packaging | `readme = "../README.md"` in `pyproject.toml` made `pip install -e backend` fail once the README existed, which would have broken CI. | Medium | Removed; editable install verified. |
| 12 | Deployment | On Render, `FRONTEND_URL` and `BACKEND_URL` had to be set by hand, otherwise CORS and reset links pointed at localhost. | Low | Derived from `RENDER_EXTERNAL_URL` unless set explicitly; tested. |
| 13 | Analytics UI | The daily-queries bar chart rendered zero-height bars. | Low | Layout fixed and checked in the browser. |

Reviewed with no issue found: workspace scoping on every router (IDOR tests per resource type), role checks (including that admins can't promote to admin and nobody can change their own role), refresh-token reuse detection, timing-safe login, password-reset token handling, signed download expiry and re-authorization, encrypted key storage and redaction, prompt sanitisation, SQL built only from constants with bound parameters (the one f-string query in analytics is reviewed and annotated), CORS and the CSRF header, and security headers.

## 3. Verification performed

| Check | Result |
|---|---|
| Backend `ruff check`, `ruff format --check`, `mypy app` | Clean (33 source files) |
| Backend `pytest` against PostgreSQL 17 + pgvector 0.8 | **74 passed**. No network calls; AI providers mocked at the HTTP transport. |
| Alembic upgrade → downgrade → upgrade | Passes |
| Frontend `eslint`, `tsc`, `vitest`, `vite build` | Clean; **22 tests passed**; build succeeds |
| `pip-audit` / `npm audit` | 0 known vulnerabilities after the upgrades above |
| Docker image build | Succeeds (≈470 MB) |
| `docker compose` stack in production mode + `scripts/smoke_test.py` | **23/23 checks passed**: readiness, pgvector, worker, SPA and deep links, CSP and nosniff, register/refresh, KB creation, upload, spoofed-file rejection, indexing, cited answer containing the fact, off-topic rejection, cross-workspace block, unauthenticated block, clean-up |
| Live browser walk-through (dev servers) | Registration, dashboard, KB creation, upload (client-side rejection of `.exe`), indexing, chat with citations, citation → highlighted passage, signed original-file preview, search, analytics, AI settings and usage pages all worked. Bugs #7 and #13 were found and fixed during this pass. |

Not verified: real calls to OpenAI, Anthropic or Gemini. These are paid; their request and response handling is covered only by mocked-transport tests. SMTP delivery and the S3 storage backend were not exercised against real services.

## 4. Retrieval evaluation

### Method

`backend/tests/test_retrieval_eval.py` runs inside the test suite.

- **Data:** six synthetic Markdown documents (travel policy, IT security, benefits, product FAQ, onboarding, office handbook), with 28 questions whose answer chunk is known. 4 out-of-scope questions test whether the system declines.
- **Embedder:** the free `local-hash-384` embedder. This is the default deployment and makes no paid calls.
- **Metrics:**
  - *recall@k*: share of questions whose answer-bearing chunk is in the top k.
  - *precision@k*: share of the top-k results that come from the expected document, averaged.
  - *MRR*: mean reciprocal rank.
  - *negative rejection*: share of out-of-scope questions for which no passage survives filtering.
- **Report:** `EVAL_REPORT=evaluation/retrieval_report.json pytest tests/test_retrieval_eval.py` writes `backend/evaluation/retrieval_report.json`.

### Results (local-hash-384)

| Mode | recall@1 | recall@3 | recall@5 | P@1 | P@3 | P@5 | MRR | Negative rejection |
|---|---|---|---|---|---|---|---|---|
| Vector only | 0.857 | 0.893 | 0.893 | 0.893 | 0.369 | 0.236 | 0.875 | 0.75 |
| Keyword only | 0.857 | 0.857 | 0.857 | 0.857 | 0.286 | 0.171 | 0.857 | 0.75 |
| Hybrid | 0.857 | 0.893 | 0.893 | 0.893 | 0.381 | 0.236 | 0.875 | 0.75 |
| Hybrid + rerank | 0.857 | 0.893 | 0.893 | 0.893 | 0.381 | 0.236 | 0.875 | 0.75 |

### Interpretation

- **Misses:** all three misses are paraphrases that share no words with the source ("login secret" for *password*, "retirement savings" for *pension*, "animal" for *dog*). A hashing embedder is lexical, so this is the expected failure. A semantic embedder (OpenAI or Gemini) should close most of this gap, but that was **not measured** because it requires paid API calls.
- **Precision@3 and @5 are low by construction.** Most questions have one relevant document, so even perfect retrieval cannot fill all 3 or 5 slots from it.
- **Hybrid matches vector-only here** because the local embedder is itself lexical. The fusion is expected to matter more with semantic embeddings.
- **One out-of-scope question in four still returned passages.** That is why answers carry citations and an "insufficient evidence" path exists.
- **Small sample:** this is a small synthetic set. The numbers are a regression guard (CI fails if recall@5 < 0.8, MRR < 0.6 or rejection < 0.75), not a prediction of accuracy on your documents.

## 5. Known limitations

- **Scanned documents:** no OCR, so scanned PDFs produce no text.
- **Parsing:** tables inside PDFs are extracted as plain text. Images and charts are ignored.
- **Local embedder:** lexical, not semantic. For paraphrased questions, configure OpenAI or Gemini embeddings (paid).
- **Answer quality:** generated answers can still be wrong or incomplete even with citations. Prompt injection from document text is reduced, not eliminated.
- **Scaling:** rate limiting is in-memory per process. The job queue is PostgreSQL-based; it suits small and medium workloads, not high throughput.
- **Billing:** not implemented. Usage is tracked and quotas enforced; billing is shown as a future integration.
- **Render free tier:** the service sleeps after 15 minutes idle, has 512 MB RAM, and the free database expires after 30 days with a 1 GB cap. Use an external PostgreSQL for anything you want to keep.
- **Accounts:** no email invitations (members must register first), no MFA, no SSO.
