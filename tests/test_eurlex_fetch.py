"""Parse-level unit tests for scripts/fetch_eurlex_corpus.py.

These cover the pure parsing chain (strip_to_text -> cut_at_annex ->
clean_body -> parse_articles) and the corpus merge, all with inline fixtures
so nothing touches the network or the real data/processed_corpus file.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fetch_eurlex_corpus as fx


# ── strip_to_text ──────────────────────────────────────────────────────────
def test_strip_to_text_block_tags_become_newlines():
    xhtml = "<p>Article premier</p><p>Texte de l'article.</p>"
    text = fx.strip_to_text(xhtml)
    assert "Article premier" in text
    assert "Texte de l'article." in text
    # Block tags became line breaks, so the two paragraphs are on separate lines.
    assert "\n" in text


def test_strip_to_text_normalizes_non_breaking_spaces():
    # \xa0 (nbsp) and \u202f (narrow nbsp) are real characters in EUR-Lex markup.
    xhtml = "<p>Article\xa0premier\u202fdeux</p>"
    text = fx.strip_to_text(xhtml)
    assert "\xa0" not in text
    assert "\u202f" not in text
    assert "Article premier deux" in text


def test_clean_body_strips_consolidation_markers():
    # ▼M5 / ▼B / ◄ are editorial artifacts stripped by clean_body (the step in
    # the parse chain that runs after strip_to_text).
    body = "Texte ▼M5 avec ▼B marqueurs ◄ et\n\n\nlignes."
    cleaned = fx.clean_body(body)
    assert "▼" not in cleaned
    assert "◄" not in cleaned
    assert "Texte  avec  marqueurs  et" in cleaned
    # 3+ blank lines collapse to a single blank line.
    assert "\n\n\n" not in cleaned


# ── ARTICLE_HEADING_RE / parse_articles ────────────────────────────────────
def test_parse_articles_maps_premier_to_one():
    text = "Article premier\n" + "x" * 100
    articles = fx.parse_articles(text, "Code civil")
    assert len(articles) == 1
    assert articles[0]["article"] == "1"


def test_parse_articles_handles_nbsp_in_heading():
    # "Article\xa029" must parse as article "29" (\s matches \xa0).
    text = "Article\xa029\n" + "y" * 100
    articles = fx.parse_articles(text, "Code civil")
    assert len(articles) == 1
    assert articles[0]["article"] == "29"


def test_cut_at_annex_drops_annex_tables():
    text = "Article 1\ncorps de l'article\nANNEXE\nArticle 2\nligne de table"
    cut = fx.cut_at_annex(text)
    assert "ANNEXE" not in cut
    assert "Article 1" in cut
    assert "corps de l'article" in cut


def test_parse_articles_longest_body_wins_on_duplicate_number():
    # Same article number surfaces twice (TOC stub + real body): longest wins.
    text = "Article 1\n" + "a" * 100 + "\nArticle 1\n" + "b" * 200
    articles = fx.parse_articles(text, "Code civil")
    assert len(articles) == 1
    assert articles[0]["article"] == "1"
    assert articles[0]["text"] == "b" * 200


def test_parse_articles_drops_bodies_below_min_length():
    text = "Article 1\nshort\nArticle 2\n" + "x" * 100
    articles = fx.parse_articles(text, "Code civil")
    assert len(articles) == 1
    assert articles[0]["article"] == "2"


def test_parse_articles_keeps_oversized_body_whole():
    # Bodies longer than MAX_BODY_LENGTH are kept whole (warning only, no
    # truncation) — chunking downstream handles the size.
    text = "Article 1\n" + "x" * 9000
    articles = fx.parse_articles(text, "Code civil")
    assert len(articles) == 1
    assert articles[0]["text"] == "x" * 9000
    assert articles[0]["char_count"] == 9000


# ── merge_into_corpus ───────────────────────────────────────────────────────
def test_merge_into_corpus_appends_eu_after_french(monkeypatch, tmp_path):
    corpus_file = tmp_path / "clean_legal_corpus.json"
    corpus_file.write_text(json.dumps([
        {"code": "Code civil", "article": "1", "text": "fr1"},
        {"code": "Code civil", "article": "2", "text": "fr2"},
    ], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(fx, "CORPUS_FILE", corpus_file)

    eu = [
        {"code": "Règlement (UE) 596/2014 (MAR)", "article": "1", "text": "eu1"},
        {"code": "Règlement (UE) 596/2014 (MAR)", "article": "2", "text": "eu2"},
    ]
    added = fx.merge_into_corpus(eu)
    assert added == 2

    merged = json.loads(corpus_file.read_text(encoding="utf-8"))
    assert len(merged) == 4
    # French codes sort first, EU law after.
    assert [r["code"] for r in merged[:2]] == ["Code civil", "Code civil"]
    assert [r["code"] for r in merged[2:]] == [
        "Règlement (UE) 596/2014 (MAR)", "Règlement (UE) 596/2014 (MAR)",
    ]


def test_merge_into_corpus_replaces_same_key(monkeypatch, tmp_path):
    corpus_file = tmp_path / "clean_legal_corpus.json"
    corpus_file.write_text(json.dumps([
        {"code": "Règlement (UE) 596/2014 (MAR)", "article": "1", "text": "old"},
    ], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(fx, "CORPUS_FILE", corpus_file)

    added = fx.merge_into_corpus([
        {"code": "Règlement (UE) 596/2014 (MAR)", "article": "1", "text": "new"},
    ])
    assert added == 0  # same (code, article) key already present -> no new row

    merged = json.loads(corpus_file.read_text(encoding="utf-8"))
    assert len(merged) == 1
    assert merged[0]["text"] == "new"
