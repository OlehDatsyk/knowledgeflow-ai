"""Workspace isolation, IDOR and RBAC - relational queries *and* vector retrieval."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import ChunkEmbedding
from tests.conftest import Account, add_member, run_jobs
from tests.docs import HANDBOOK, SECURITY_POLICY


def _seed(account: Account, text: str = HANDBOOK, name: str = "handbook.md") -> tuple[str, str]:
    kb = account.create_kb()
    r = account.upload(kb["id"], [(name, text.encode())])
    assert r.status_code == 201, r.text
    run_jobs()
    doc_id = r.json()["results"][0]["document"]["id"]
    return kb["id"], doc_id


def test_cross_workspace_idor_is_blocked(make_account: Callable[..., Account]) -> None:
    alice, mallory = make_account(), make_account()
    kb_id, doc_id = _seed(alice)
    conv = alice.new_conversation([kb_id])
    chunk_id = alice.get(f"/documents/{doc_id}/pages/1").json()["chunks"][0]["id"]

    # Mallory uses her own (valid) workspace with Alice's object ids.
    for path in (
        f"/knowledge-bases/{kb_id}",
        f"/documents/{doc_id}",
        f"/documents/{doc_id}/pages/1",
        f"/chunks/{chunk_id}",
        f"/conversations/{conv}",
    ):
        assert mallory.get(path).status_code == 404, path
    assert mallory.delete(f"/documents/{doc_id}").status_code == 404
    assert mallory.post(f"/documents/{doc_id}/download-url", json={}).status_code == 404
    assert (
        mallory.post(
            f"/knowledge-bases/{kb_id}/documents", files=[("files", ("x.txt", b"hello world", "text/plain"))]
        ).status_code
        == 404
    )
    assert mallory.post("/conversations", json={"knowledge_base_ids": [kb_id]}).status_code == 404

    # Mallory addresses Alice's workspace directly.
    other = Account(mallory.client, mallory.email, mallory.token, alice.workspace_id)
    assert other.get("/knowledge-bases").status_code == 404
    assert other.get("/documents").status_code == 404
    assert other.post("/search", json={"query": "vacation"}).status_code == 404


def test_vector_and_keyword_retrieval_never_cross_workspaces(make_account: Callable[..., Account]) -> None:
    alice, bob = make_account(), make_account()
    _seed(alice, HANDBOOK)
    bob_kb, _ = _seed(bob, SECURITY_POLICY, "security.txt")
    with get_sessionmaker()() as db:
        assert db.scalar(select(func.count()).select_from(ChunkEmbedding)) >= 2

    r = bob.post("/search", json={"query": "How many vacation days do employees get?", "mode": "hybrid"})
    assert r.status_code == 200
    for passage in r.json()["passages"]:
        assert passage["knowledge_base_id"] == bob_kb
        assert "vacation" not in passage["text"].lower()
    # Bob's chat cannot surface Alice's handbook either.
    conv = bob.new_conversation([bob_kb])
    answer = bob.ask(conv, "How many days of paid vacation do employees receive?").json()
    for citation in answer["assistant_message"]["citations"]:
        assert citation["knowledge_base_id"] == bob_kb
    assert "27 days" not in answer["assistant_message"]["content"]


def test_signed_download_url_requires_membership(make_account: Callable[..., Account]) -> None:
    alice, bob = make_account(), make_account()
    _, doc_id = _seed(alice)
    url = alice.post(f"/documents/{doc_id}/download-url", json={"inline": False}).json()["url"]
    ok = alice.client.get(url)
    assert ok.status_code == 200
    assert ok.content == HANDBOOK.encode()
    assert "attachment" in ok.headers["content-disposition"]
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert alice.client.get(url[:-4] + "abcd").status_code == 403  # tampered signature
    # After Bob is added and then removed, links minted for him stop working.
    member_id = add_member(alice, bob, "viewer")
    bob_ws = Account(bob.client, bob.email, bob.token, alice.workspace_id)
    bob_url = bob_ws.post(f"/documents/{doc_id}/download-url", json={}).json()["url"]
    assert bob.client.get(bob_url).status_code == 200
    assert alice.delete(f"/members/{member_id}").status_code == 204
    assert bob.client.get(bob_url).status_code == 403


def test_rbac_roles(make_account: Callable[..., Account]) -> None:
    owner, editor, viewer = make_account(), make_account(), make_account()
    kb_id, doc_id = _seed(owner)
    add_member(owner, editor, "editor")
    add_member(owner, viewer, "viewer")
    as_editor = Account(editor.client, editor.email, editor.token, owner.workspace_id)
    as_viewer = Account(viewer.client, viewer.email, viewer.token, owner.workspace_id)

    assert as_viewer.get("/documents").json()["total"] == 1
    assert as_viewer.post("/knowledge-bases", json={"name": "X"}).status_code == 403
    assert as_viewer.upload(kb_id, [("a.txt", b"some text here")]).status_code == 403
    assert as_viewer.delete(f"/documents/{doc_id}").status_code == 403
    assert (
        as_viewer.put("/ai-settings/credentials/openai", json={"api_key": "sk-test-123456789"}).status_code
        == 403
    )

    assert as_editor.upload(kb_id, [("b.txt", b"editor document text")]).status_code == 201
    assert as_editor.delete(f"/knowledge-bases/{kb_id}").status_code == 403  # admin+
    assert as_editor.post("/members", json={"email": "x@example.com", "role": "viewer"}).status_code == 403
    # Admins cannot promote to owner or manage other admins.
    admin = Account(owner.client, owner.email, owner.token, owner.workspace_id)
    assert admin.post("/members", json={"email": editor.email, "role": "owner"}).status_code in (403, 409)


def test_collection_visibility_applies_to_listing_search_and_retrieval(
    make_account: Callable[..., Account],
) -> None:
    owner, viewer = make_account(), make_account()
    kb = owner.create_kb()
    restricted = owner.post(
        f"/knowledge-bases/{kb['id']}/collections", json={"name": "Board", "visibility": "editors"}
    ).json()
    owner.upload(
        kb["id"],
        [("board.txt", b"The board approved a merger with Contoso for 40 million EUR.")],
        collection_id=restricted["id"],
    )
    owner.upload(kb["id"], [("public.txt", b"The office opens at 8 am and closes at 6 pm.")])
    run_jobs()
    add_member(owner, viewer, "viewer")
    as_viewer = Account(viewer.client, viewer.email, viewer.token, owner.workspace_id)

    titles = [d["title"] for d in as_viewer.get("/documents").json()["items"]]
    assert titles == ["public"]
    search = as_viewer.post("/search", json={"query": "merger Contoso board"}).json()
    assert all("Contoso" not in p["text"] for p in search["passages"])
    conv = as_viewer.new_conversation([kb["id"]])
    answer = as_viewer.ask(conv, "Which company did the board approve a merger with?").json()
    assert "Contoso" not in answer["assistant_message"]["content"]
    assert as_viewer.get(f"/knowledge-bases/{kb['id']}/collections").json() == []
    # The owner sees both.
    assert owner.get("/documents").json()["total"] == 2
