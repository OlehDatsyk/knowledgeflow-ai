from __future__ import annotations

import time

from fastapi.testclient import TestClient

from tests.conftest import STRONG_PASSWORD, Account

CSRF = {"X-KF-Client": "web"}


def test_register_login_me(client: TestClient) -> None:
    r = client.post(
        "/api/auth/register",
        json={"email": "Ada@Example.com", "password": STRONG_PASSWORD, "full_name": "Ada Lovelace"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["user"]["email"] == "ada@example.com"
    assert "password_hash" not in r.text
    assert "kf_refresh" in r.cookies
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}).json()
    assert me["workspaces"][0]["role"] == "owner"
    assert me["workspaces"][0]["name"] == "Ada's workspace"

    login = client.post("/api/auth/login", json={"email": "ada@example.com", "password": STRONG_PASSWORD})
    assert login.status_code == 200
    bad = client.post("/api/auth/login", json={"email": "ada@example.com", "password": "wrong-password-1A"})
    assert bad.status_code == 401
    unknown = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "Whatever-123"})
    assert unknown.status_code == 401
    assert bad.json()["detail"] == unknown.json()["detail"]  # no user enumeration


def test_duplicate_and_weak_passwords(client: TestClient, account: Account) -> None:
    dup = client.post("/api/auth/register", json={"email": account.email, "password": STRONG_PASSWORD})
    assert dup.status_code == 409
    weak = client.post("/api/auth/register", json={"email": "weak@example.com", "password": "password"})
    assert weak.status_code == 422


def test_protected_endpoints_require_valid_token(client: TestClient, account: Account) -> None:
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401
    # A token signed with another key is rejected.
    import jwt

    forged = jwt.encode(
        {"sub": "x", "type": "access", "iat": int(time.time()), "exp": int(time.time()) + 60, "tv": 0},
        "attacker-secret-attacker-secret-attacker",
        algorithm="HS256",
    )
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    # "alg: none" tokens are rejected.
    none_token = jwt.encode({"sub": "x", "type": "access"}, key="", algorithm="none")
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {none_token}"}).status_code == 401
    assert client.get(f"/api/workspaces/{account.workspace_id}/knowledge-bases").status_code == 401


def test_refresh_rotation_and_reuse_detection(client: TestClient) -> None:
    r = client.post("/api/auth/register", json={"email": "rot@example.com", "password": STRONG_PASSWORD})
    first_cookie = r.cookies["kf_refresh"]
    # CSRF header is mandatory for the cookie-authenticated endpoint.
    assert client.post("/api/auth/refresh").status_code == 403
    refreshed = client.post("/api/auth/refresh", headers=CSRF)
    assert refreshed.status_code == 200
    second_cookie = refreshed.cookies["kf_refresh"]
    assert second_cookie != first_cookie
    # Re-using the rotated token revokes the whole family, including the newest token.
    client.cookies.clear()
    client.cookies.set("kf_refresh", first_cookie, path="/api/auth")
    assert client.post("/api/auth/refresh", headers=CSRF).status_code == 401
    client.cookies.clear()
    client.cookies.set("kf_refresh", second_cookie, path="/api/auth")
    assert client.post("/api/auth/refresh", headers=CSRF).status_code == 401


def test_logout_revokes_refresh(client: TestClient) -> None:
    client.post("/api/auth/register", json={"email": "out@example.com", "password": STRONG_PASSWORD})
    assert client.post("/api/auth/logout", headers=CSRF).status_code == 204
    assert client.post("/api/auth/refresh", headers=CSRF).status_code == 401


def test_change_password_invalidates_old_access_tokens(client: TestClient, account: Account) -> None:
    old = account.headers
    r = client.post(
        "/api/auth/change-password",
        headers=old,
        json={"current_password": STRONG_PASSWORD, "new_password": "Another-Strong-77"},
    )
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=old).status_code == 401
    new = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=new).status_code == 200


def test_password_reset_flow(client: TestClient, account: Account, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    sent: list[str] = []
    monkeypatch.setattr("app.routers.auth.send_password_reset", lambda email, url: sent.append(url) or False)
    r = client.post("/api/auth/password-reset/request", json={"email": account.email})
    assert r.status_code == 202
    assert "token" not in r.text.lower().replace("reset link", "")  # token never in the response
    unknown = client.post("/api/auth/password-reset/request", json={"email": "ghost@example.com"})
    assert unknown.json()["message"] == r.json()["message"]
    assert len(sent) == 1
    token = sent[0].split("token=")[1]
    ok = client.post(
        "/api/auth/password-reset/confirm", json={"token": token, "new_password": "Brand-New-Pass-9"}
    )
    assert ok.status_code == 200
    again = client.post(
        "/api/auth/password-reset/confirm", json={"token": token, "new_password": "Brand-New-Pass-9"}
    )
    assert again.status_code == 400  # single use
    assert client.get("/api/auth/me", headers=account.headers).status_code == 401  # sessions revoked
    login = client.post("/api/auth/login", json={"email": account.email, "password": "Brand-New-Pass-9"})
    assert login.status_code == 200


def test_login_rate_limit(client: TestClient, account: Account) -> None:
    codes = [
        client.post(
            "/api/auth/login", json={"email": account.email, "password": "Wrong-Password-1"}
        ).status_code
        for _ in range(10)
    ]
    assert codes[:8] == [401] * 8
    assert 429 in codes[8:]


def test_profile_update_and_account_deletion(client: TestClient, account: Account) -> None:
    r = client.patch("/api/auth/me", headers=account.headers, json={"full_name": "  Grace   Hopper "})
    assert r.json()["full_name"] == "Grace Hopper"
    bad = client.request("DELETE", "/api/auth/me", headers=account.headers, json={"password": "Nope-12345"})
    assert bad.status_code == 400
    ok = client.request("DELETE", "/api/auth/me", headers=account.headers, json={"password": STRONG_PASSWORD})
    assert ok.status_code == 204
    login = client.post("/api/auth/login", json={"email": account.email, "password": STRONG_PASSWORD})
    assert login.status_code == 401
