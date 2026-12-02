"""End-to-end smoke test against a running deployment, using synthetic data only.

    python scripts/smoke_test.py https://your-app.onrender.com

It registers a throwaway account, creates a knowledge base with the free local embedder, uploads a
small synthetic document, waits for indexing, asks a question, checks citations, security headers,
cross-workspace isolation, and finally deletes the workspace and the account. It never sends API
keys and never triggers paid provider calls.
"""

from __future__ import annotations

import secrets
import sys
import time

import httpx

DOC = (
    "# Travel policy\n\n"
    "Employees must book flights at least 14 days in advance. Economy class is required for flights "
    "under six hours. Hotel costs are reimbursed up to 160 EUR per night.\n\n"
    "## Meals\n\nThe daily meal allowance while travelling is 45 EUR.\n"
)


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def __call__(self, name: str, ok: bool, detail: str = "") -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail and not ok else ''}")
        if not ok:
            self.failures.append(name)


def register(client: httpx.Client, email: str, password: str) -> str:
    r = client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "full_name": "Smoke Test", "workspace_name": "Smoke"},
    )
    r.raise_for_status()
    return str(r.json()["access_token"])


def main(base: str) -> int:
    check = Check()
    headers = {"X-KF-Client": "web"}
    password = "Sm0ke-" + secrets.token_urlsafe(12)
    email = f"smoke-{secrets.token_hex(4)}@example.com"
    with httpx.Client(base_url=base, headers=headers, timeout=90, follow_redirects=False) as c:
        print(f"Smoke test against {base}")
        r = c.get("/api/health/ready")
        check("readiness", r.status_code == 200 and r.json().get("status") == "ok", r.text[:200])
        body = r.json().get("checks", {}) if r.status_code == 200 else {}
        check("pgvector available", bool(body.get("pgvector", {}).get("version")))
        check("worker alive", body.get("worker", {}).get("alive", 0) >= 1, str(body.get("worker")))

        r = c.get("/")
        check("SPA served", r.status_code == 200 and '<div id="root">' in r.text)
        check("CSP header", "default-src 'self'" in r.headers.get("content-security-policy", ""))
        check("nosniff header", r.headers.get("x-content-type-options") == "nosniff")
        r = c.get("/app/knowledge-bases")
        check("SPA deep link", r.status_code == 200 and '<div id="root">' in r.text)

        token = register(c, email, password)
        auth = {"Authorization": f"Bearer {token}"}
        me = c.get("/api/auth/me", headers=auth).json()
        ws = me["workspaces"][0]["id"]
        check("register + me", me["user"]["email"] == email)
        r = c.post("/api/auth/refresh")
        check("refresh cookie rotation", r.status_code == 200, r.text[:200])
        if base.startswith("https://"):
            refresh = [ck for ck in c.cookies.jar if ck.name == "kf_refresh"]
            check("refresh cookie is Secure", bool(refresh) and all(ck.secure for ck in refresh))

        r = c.post(f"/api/workspaces/{ws}/knowledge-bases", headers=auth, json={"name": "Smoke KB"})
        check("create knowledge base", r.status_code == 201, r.text[:200])
        kb = r.json()["id"]
        check("free local embedder by default", r.json()["embedding_provider"] == "local")

        r = c.post(
            f"/api/workspaces/{ws}/knowledge-bases/{kb}/documents",
            headers=auth,
            files=[("files", ("travel.md", DOC.encode(), "text/markdown"))],
        )
        check("upload", r.status_code == 201 and r.json()["accepted"] == 1, r.text[:300])
        doc = r.json()["results"][0]["document"]["id"]
        r = c.post(
            f"/api/workspaces/{ws}/knowledge-bases/{kb}/documents",
            headers=auth,
            files=[("files", ("evil.pdf", b"MZ\x90\x00not a pdf", "application/pdf"))],
        )
        check("spoofed file rejected", r.status_code == 201 and r.json()["rejected"] == 1, r.text[:300])

        status = "queued"
        for _ in range(60):
            status = c.get(f"/api/workspaces/{ws}/documents/{doc}", headers=auth).json()["status"]
            if status in ("indexed", "failed"):
                break
            time.sleep(2)
        check("document indexed", status == "indexed", status)

        r = c.post(f"/api/workspaces/{ws}/conversations", headers=auth, json={"knowledge_base_ids": [kb]})
        conv = r.json()["id"]
        r = c.post(
            f"/api/workspaces/{ws}/conversations/{conv}/messages",
            headers=auth,
            json={"content": "What is the hotel reimbursement limit per night?"},
        )
        ok = r.status_code == 200
        answer = r.json()["assistant_message"] if ok else {}
        check("chat answered", ok, r.text[:300])
        check(
            "answer cites the document", any(ci["document_id"] == doc for ci in answer.get("citations", []))
        )
        check("no paid model used", answer.get("answer_mode") in ("extractive", "insufficient"))
        check(
            "cited text contains the fact", "160 EUR" in " ".join(ci["snippet"] for ci in answer["citations"])
        )

        r = c.post(
            f"/api/workspaces/{ws}/conversations/{conv}/messages",
            headers=auth,
            json={"content": "Who won the football world cup in 1966?"},
        )
        check(
            "off-topic question not answered from docs",
            r.json()["assistant_message"]["answer_mode"] == "insufficient",
        )

        # Isolation: a second account must not see the first workspace.
        with httpx.Client(base_url=base, headers=headers, timeout=60) as other:
            token2 = register(other, f"smoke-{secrets.token_hex(4)}@example.com", password)
            auth2 = {"Authorization": f"Bearer {token2}"}
            r = other.get(f"/api/workspaces/{ws}/documents/{doc}", headers=auth2)
            check("cross-workspace access blocked", r.status_code in (403, 404), str(r.status_code))
            other.request("DELETE", "/api/auth/me", headers=auth2, json={"password": password})

        r = c.get(f"/api/workspaces/{ws}/documents", headers={})
        check("unauthenticated request rejected", r.status_code == 401)

        # Clean up everything this script created.
        r = c.request(
            "DELETE",
            f"/api/workspaces/{ws}",
            headers=auth,
            json={"confirm_name": "Smoke", "password": password},
        )
        check("workspace deleted", r.status_code == 204, r.text[:200])
        r = c.request("DELETE", "/api/auth/me", headers=auth, json={"password": password})
        check("account deleted", r.status_code == 204, r.text[:200])

    if check.failures:
        print(f"\n{len(check.failures)} FAILED: " + ", ".join(check.failures))
        return 1
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1].rstrip("/")))
