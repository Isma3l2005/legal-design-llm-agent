"""Unit tests for the article-level chunking and hit-dedupe in phase1_pipeline.

Covers chunk_article_text (line packing + hard split + overlap), the
deterministic article_chunk_records expansion, and dedupe_chunk_hits.
"""
import sys
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase1_pipeline import (
    chunk_article_text,
    article_chunk_records,
    dedupe_chunk_hits,
    ARTICLE_CHUNK_CHARS,
    ARTICLE_CHUNK_OVERLAP,
)

MAX_CHUNK = 2 * ARTICLE_CHUNK_CHARS + 5  # 1805: hard-split bound + slack


# ── chunk_article_text ─────────────────────────────────────────────────────
def test_short_text_returns_single_chunk():
    text = "x" * 500
    assert chunk_article_text(text) == [text]


def test_multiline_text_chunks_bounded_and_overlapping():
    # 50 lines of ~100 chars = ~5000 chars -> multiple chunks.
    lines = [f"ligne{i:03d}" + "x" * 94 for i in range(50)]
    text = "\n".join(lines)
    chunks = chunk_article_text(text)
    assert len(chunks) > 1
    assert all(len(c) <= MAX_CHUNK for c in chunks), \
        f"chunk exceeds bound: {[len(c) for c in chunks if len(c) > MAX_CHUNK]}"
    assert all(c.strip() for c in chunks), "no empty/whitespace-only chunk"
    # Consecutive chunks overlap: the tail of chunk N appears in chunk N+1.
    for i in range(len(chunks) - 1):
        assert chunks[i][-ARTICLE_CHUNK_OVERLAP:] in chunks[i + 1], \
            f"chunk {i} tail not carried into chunk {i+1}"


def test_pathological_single_line_hard_splits():
    # A single 5000-char line (no newlines) must be hard-split into bounded
    # pieces, never returned as one oversized chunk.
    text = "x" * 5000
    chunks = chunk_article_text(text)
    assert len(chunks) > 1
    assert all(len(c) <= MAX_CHUNK for c in chunks)
    assert all(c.strip() for c in chunks)


# ── article_chunk_records ──────────────────────────────────────────────────
def test_article_chunk_records_deterministic():
    corpus = [
        {"code": "Code civil", "article": "1", "text": "x" * 500},
        {"code": "Code civil", "article": "2", "text": "y" * 2000},
    ]
    assert article_chunk_records(corpus) == article_chunk_records(corpus)


def test_article_chunk_records_chunk_idx_sequential():
    corpus = [
        {"code": "Code civil", "article": "1", "text": "x" * 500},
        {"code": "Code civil", "article": "2", "text": "y" * 2000},
    ]
    recs = article_chunk_records(corpus)
    # Article 1 -> one chunk (idx 0); article 2 -> multiple chunks (0, 1, ...).
    assert recs[0]["article"] == "1" and recs[0]["chunk_idx"] == 0
    art2 = [r for r in recs if r["article"] == "2"]
    assert len(art2) > 1
    assert [r["chunk_idx"] for r in art2] == list(range(len(art2)))


def test_article_chunk_records_jurisdiction_default_and_preserved():
    corpus = [
        {"code": "Code civil", "article": "1", "text": "x" * 500},
        {"code": "Règlement (UE) 596/2014 (MAR)", "article": "2",
         "text": "y" * 2000, "jurisdiction": "EU"},
    ]
    recs = article_chunk_records(corpus)
    assert recs[0]["jurisdiction"] == "FR"  # default when absent
    assert all(r["jurisdiction"] == "EU" for r in recs if r["article"] == "2")


# ── dedupe_chunk_hits ───────────────────────────────────────────────────────
def _hit(code, article, score):
    return SimpleNamespace(payload={"code": code, "article": article}, score=score)


def test_dedupe_chunk_hits_best_score_per_article():
    hits = [
        _hit("Code civil", "1", 0.5),
        _hit("Code civil", "1", 0.9),   # best for article 1
        _hit("Code civil", "2", 0.7),
        _hit("Code civil", "3", 0.3),
    ]
    top = dedupe_chunk_hits(hits, top_k=2)
    assert len(top) == 2
    # Best score per article wins, ranked descending.
    assert top[0].payload["article"] == "1" and top[0].score == 0.9
    assert top[1].payload["article"] == "2" and top[1].score == 0.7


def test_dedupe_chunk_hits_respects_top_k():
    hits = [
        _hit("Code civil", "1", 0.9),
        _hit("Code civil", "2", 0.8),
        _hit("Code civil", "3", 0.7),
    ]
    assert len(dedupe_chunk_hits(hits, top_k=1)) == 1
    assert len(dedupe_chunk_hits(hits, top_k=5)) == 3
