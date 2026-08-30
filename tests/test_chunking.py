"""Tests for the token-based, structure-aware chunker.

The one-chunk fixture can't validate a chunker, so these exercise the paths a
real 200K-char contract hits: packing, hard-split, fallback, and the boundary
invariant (every cut lands on a section delimiter or paragraph break).
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase1_pipeline import chunk_document, parse_sections, estimate_tokens

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mock_contrat_cession.txt"

_HEADER_RE = re.compile(
    r'^\s*(ARTICLE|SECTION|CHAPITRE|TITRE|PARAGRAPHE)\s+[\dIVXLC]',
    re.IGNORECASE,
)


def test_single_chunk_when_fits():
    text = FIXTURE.read_text()
    # At the measured 2.5 chars/token ratio, the fixture is ~10K tokens — it
    # no longer fits in one CHUNK_TOKENS-sized chunk. Use a generous max_tokens
    # to exercise the single-chunk path.
    chunks = chunk_document(text, max_tokens=20000)
    assert len(chunks) == 1, "fixture fits in one chunk with a generous limit"


def test_oversized_doc_packs_sections():
    # Concatenate the mock ~10x to exceed max_tokens -> packing path.
    base = FIXTURE.read_text()
    text = base * 10
    chunks = chunk_document(text, max_tokens=8000)
    assert len(chunks) > 1, "oversized doc must produce multiple chunks"
    assert all(estimate_tokens(c) <= 8000 for c in chunks), \
        f"chunk exceeds max_tokens: {[estimate_tokens(c) for c in chunks if estimate_tokens(c) > 8000]}"


def test_giant_structureless_section_hard_splits():
    # One giant section with no paragraph breaks -> hard-split path.
    text = "ARTICLE 1\n" + ("Mot " * 20000)
    chunks = chunk_document(text, max_tokens=1000)
    assert len(chunks) > 1, "giant section must hard-split"
    assert all(estimate_tokens(c) <= 1000 for c in chunks)
    # Continuation fragments carry the anchor so the model isn't cold.
    assert any("(continued)" in c for c in chunks[1:]), \
        "hard-split continuation fragments need an anchor"


def test_malformed_headers_fall_back():
    # No valid section headers -> fallback to paragraph/sentence split.
    text = "Ceci est un texte sans structure.\n\n" * 500
    chunks = chunk_document(text, max_tokens=1000)
    assert len(chunks) > 1, "structureless text must still split"
    assert all(estimate_tokens(c) <= 1000 for c in chunks)


def test_cuts_land_on_section_boundaries():
    # Every chunk (except the first) must start at a section header or a
    # hard-split anchor — never mid-clause.
    sections = [f"ARTICLE {i}\n\nContenu de l'article {i}.\n\n" for i in range(1, 40)]
    text = "".join(sections)
    chunks = chunk_document(text, max_tokens=100)
    assert len(chunks) > 1
    for c in chunks[1:]:
        head = c[:60]
        assert _HEADER_RE.match(head) or "(continued)" in head, \
            f"cut not at a section boundary: {head!r}"


def test_parse_sections_returns_hierarchy():
    text = "PREAMBULE\n\nARTICLE 1\nContenu.\n\nARTICLE 2\nContenu.\n\n"
    sections = parse_sections(text)
    assert sections[0]["level"] == 0 and sections[0]["header"] == "", "preamble is level 0"
    assert sections[1]["header"] == "ARTICLE 1" and sections[1]["level"] == 3
    assert sections[2]["header"] == "ARTICLE 2" and sections[2]["level"] == 3


def test_estimate_tokens_uses_conservative_ratio():
    # 2.0 chars/token is the measured-conservative value (observed min ~1.68,
    # median 2.45). A 2000-char string is ~1000 tokens at this ratio.
    assert estimate_tokens("x" * 2000) == 1000
    assert estimate_tokens("") == 1


def test_skewed_section_sizes():
    # Real contracts have skewed section sizes: one huge article beside many
    # small ones. This stresses the top-down cut differently than uniform
    # sections do — the huge article must hard-split, not silently merge.
    small = [f"ARTICLE {i}\n\nContenu court.\n\n" for i in range(1, 20)]
    huge = "ARTICLE 20\n\n" + ("Contenu long. " * 3000)  # ~12K tokens
    text = "".join(small) + huge
    chunks = chunk_document(text, max_tokens=8000)
    assert len(chunks) > 1
    assert all(estimate_tokens(c) <= 8000 for c in chunks), \
        f"chunk exceeds max_tokens: {[estimate_tokens(c) for c in chunks if estimate_tokens(c) > 8000]}"
    # The huge article must be hard-split with an anchor, not dropped or merged.
    assert any("(continued)" in c for c in chunks), \
        "huge article must hard-split with an anchor"
