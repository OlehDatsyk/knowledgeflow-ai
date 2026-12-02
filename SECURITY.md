# Security

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's **Report a vulnerability** button under this repository's **Security** tab, which creates a private advisory. Include the steps to reproduce and the impact. You should get an acknowledgement within a week.

## Security model

### Accounts and sessions

- Passwords are hashed with argon2id. A password needs at least 10 characters and 3 character classes. Login responses take the same time whether or not the email exists.
- Access tokens are JWTs (HS256) that expire after 15 minutes and are kept only in memory in the browser.
- Each access token carries a token version. Changing or resetting the password, or using "sign out everywhere", bumps the version and invalidates all existing tokens.
- Refresh tokens are random, opaque values stored only as SHA-256 hashes. They travel in an `httpOnly`, `SameSite=Strict` cookie, which is `Secure` in production and scoped to `/api/auth`.
- Refresh tokens rotate on every use. Reusing an old one revokes its whole token family.
- Cookie-based auth endpoints require the custom `X-KF-Client` header, which other sites cannot send without passing a CORS preflight. CORS only allows the configured frontend origin.
- Password-reset tokens are single-use, stored hashed and expire after 30 minutes. Reset links are never returned in API responses.

### Authorization and isolation

- Every data route is under `/api/workspaces/{id}/…`. A shared dependency checks membership before any query runs, and every query filters on `workspace_id`.
- Requests for another workspace's objects return `404`, so the response does not reveal whether the object exists.
- Roles are owner > admin > editor > viewer, and each route enforces its minimum role. Admins cannot promote anyone to admin, and nobody can change their own role.
- Collection visibility (workspace / editors / private) is applied in listings, search, chat retrieval, analytics and downloads. A collection that still contains documents cannot be deleted, because its documents would silently become visible to everyone.
- Conversations are private to their author.
- File downloads use signed links that expire after 5 minutes. They are checked against current membership and visibility when used.

### Uploaded files

- File type is detected from the file's signature, not its extension or the declared MIME type.
- Size limits apply to every upload. Office files are protected against zip bombs (entry count, total uncompressed size, compression ratio) and macro-enabled files are rejected. PDF pages, extracted characters and spreadsheet rows are capped.
- Filenames are sanitised. Files are stored under random keys and never executed.
- Files are served as attachments with `nosniff`. Inline previews of non-PDF files carry `Content-Security-Policy: sandbox`.

### AI and prompt injection

- Retrieved document text is placed in the prompt as quoted, untrusted data. Characters that could close the data delimiters are neutralised. The system prompt tells the model to ignore instructions found inside documents.
- Passages that look like instructions to an AI are flagged in the UI.
- Model output is rendered as Markdown without raw HTML. Citation labels that don't match a retrieved passage are removed.
- AI provider keys are encrypted with Fernet, using a key derived via HKDF from `ENCRYPTION_KEY`. They are never logged or returned; only a `…last4` hint is shown. Provider error messages are scrubbed of keys.

### Platform

- Strict Content Security Policy (`default-src 'self'`), `X-Frame-Options`, `Referrer-Policy` and `Permissions-Policy` headers.
- API responses use `Cache-Control: no-store`.
- In-process rate limits on login, registration, password reset, uploads, search and chat.
- Request body size limits.
- Production refuses to start with the development JWT secret or a short one.
- Audit log of security-relevant actions.
- The container runs as a non-root user.
- CI uses `permissions: contents: read` and runs `pip-audit` and `npm audit`.

## Known limitations

- Rate limits are kept in memory per process. With several replicas, use a shared store or limit at the edge.
- There is no multi-factor authentication or SSO.
- There is no malware scanning or OCR of uploaded files.
- Prompt injection can be reduced but not ruled out. A model may still follow instructions that appear in a retrieved document, so check the citations for anything important.
- With `STORAGE_BACKEND=database`, files live in PostgreSQL. Protect and back up the database accordingly.
