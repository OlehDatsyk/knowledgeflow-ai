# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.0.0] - 2026-12-02

### Added
- **Backend.** FastAPI backend with workspaces, roles (owner, admin, editor, viewer), knowledge bases, collections with visibility levels, documents and versions.
- **Ingestion.**
  - Pipeline for PDF, DOCX, TXT, Markdown, CSV and XLSX.
  - Signature-based validation and zip-bomb and macro checks.
  - Chunking with exact character offsets.
  - A PostgreSQL job queue (`SKIP LOCKED`) with retries, stale-job recovery and an embedded or standalone worker.
- **Embeddings and retrieval.**
  - Embeddings in pgvector with per-dimension HNSW indexes.
  - Free local hashing embedder, plus OpenAI and Gemini embedding models.
  - Hybrid retrieval: vector search plus full-text search, fused with Reciprocal Rank Fusion, reranked, de-duplicated and kept within a context budget. Diagnostics and retrieval records are stored.
- **Answers.**
  - Generation with OpenAI, Anthropic or Gemini, with `[S#]` citations.
  - An insufficient-evidence response, and a cited-passages fallback when no model is configured.
  - Prompt-injection hardening.
- **Auth.** Argon2 passwords, short-lived access tokens, rotating refresh-token cookies with reuse detection, password reset, account deletion.
- **Settings, usage and auditing.** Encrypted per-workspace AI keys with connection tests; per-workspace usage tracking and quotas; audit log; analytics computed from real records.
- **Frontend.** React + TypeScript app with these pages: landing, sign-in and registration, password reset, dashboard, knowledge bases, knowledge base detail (documents, upload, collections, settings, re-index), document viewer with passage highlighting and original-file preview, chat with citations, feedback and diagnostics, search, analytics, AI settings, workspace settings (members, usage, audit log) and profile.
- **Tests and evaluation.** 74 backend tests (with a real PostgreSQL + pgvector database and mocked AI providers) and 22 frontend tests. A synthetic retrieval evaluation with precision@k, recall@k and MRR.
- **Deployment.** Single Docker image, Docker Compose stack, a free-tier Render Blueprint, double-click start scripts, GitHub Actions CI, and an end-to-end smoke-test script.
