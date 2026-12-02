"""Retrieval-quality evaluation on a synthetic dataset with known answers.

Metrics (k = 1, 3, 5):
* recall@k  - share of questions whose answer-bearing chunk is in the top-k results
* precision@k - share of top-k results that come from the expected document (averaged)
* MRR       - mean reciprocal rank of the first answer-bearing chunk
* negative rejection - share of out-of-scope questions that return no passages

The numbers measure the *local lexical* embedder shipped as the zero-cost default. Semantic
provider embeddings (OpenAI/Gemini) are not evaluated here because the suite never makes paid calls.
Set EVAL_REPORT=path.json to write the full report.
"""

from __future__ import annotations

import json
import os
from typing import Any

from tests.conftest import Account, run_jobs
from tests.eval_dataset import DOCUMENTS, NEGATIVE_QUESTIONS, QUESTIONS

CONFIGS: dict[str, dict[str, Any]] = {
    "vector_only": {"hybrid_search": False, "rerank": False},
    "keyword_only": {"mode": "keyword"},
    "hybrid": {"hybrid_search": True, "rerank": False},
    "hybrid_rerank": {"hybrid_search": True, "rerank": True},
}


def _evaluate(account: Account, kb_id: str, doc_titles: dict[str, str], mode: str) -> dict[str, Any]:
    recall = {1: 0, 3: 0, 5: 0}
    precision = {1: 0.0, 3: 0.0, 5: 0.0}
    rr_total = 0.0
    misses = []
    for question, expected_doc, phrase in QUESTIONS:
        passages = account.post(
            "/search", json={"query": question, "top_k": 5, "mode": mode, "knowledge_base_ids": [kb_id]}
        ).json()["passages"]
        rank = next((i for i, p in enumerate(passages, start=1) if phrase in p["text"]), None)
        for k in recall:
            if rank is not None and rank <= k:
                recall[k] += 1
            top = passages[:k]
            precision[k] += sum(1 for p in top if p["document_title"] == doc_titles[expected_doc]) / k
        rr_total += 1.0 / rank if rank else 0.0
        if rank is None or rank > 3:
            misses.append({"question": question, "rank": rank})
    n = len(QUESTIONS)
    negatives = 0
    for question in NEGATIVE_QUESTIONS:
        if not account.post(
            "/search", json={"query": question, "mode": mode, "knowledge_base_ids": [kb_id]}
        ).json()["passages"]:
            negatives += 1
    return {
        "recall@1": round(recall[1] / n, 3),
        "recall@3": round(recall[3] / n, 3),
        "recall@5": round(recall[5] / n, 3),
        "precision@1": round(precision[1] / n, 3),
        "precision@3": round(precision[3] / n, 3),
        "precision@5": round(precision[5] / n, 3),
        "mrr": round(rr_total / n, 3),
        "negative_rejection": round(negatives / len(NEGATIVE_QUESTIONS), 3),
        "misses_beyond_top3": misses,
    }


def test_retrieval_quality(account: Account, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "rate_limit_enabled", False)  # ~130 searches in a few seconds
    report: dict[str, Any] = {
        "questions": len(QUESTIONS),
        "negative_questions": len(NEGATIVE_QUESTIONS),
        "documents": len(DOCUMENTS),
        "embedding": "local-hash-384",
        "results": {},
    }
    for name, config in CONFIGS.items():
        kb_settings = {k: v for k, v in config.items() if k != "mode"}
        kb = account.create_kb(name=f"eval-{name}", chunk_size=600, chunk_overlap=100, **kb_settings)
        account.upload(kb["id"], [(fname, text.encode()) for fname, text in list(DOCUMENTS.items())[:5]])
        account.upload(kb["id"], [(fname, text.encode()) for fname, text in list(DOCUMENTS.items())[5:]])
        run_jobs()
        titles = {fname: fname.rsplit(".", 1)[0] for fname in DOCUMENTS}
        mode = config.get("mode", "hybrid" if config.get("hybrid_search") else "semantic")
        report["results"][name] = _evaluate(account, kb["id"], titles, mode)

    out = os.environ.get("EVAL_REPORT")
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
    best = report["results"]["hybrid_rerank"]
    # Conservative floors that guard against regressions; they are not accuracy claims.
    assert best["recall@5"] >= 0.8, report
    assert best["mrr"] >= 0.6, report
    assert best["negative_rejection"] >= 0.75, report
    assert best["recall@5"] >= report["results"]["vector_only"]["recall@5"]
