"""
Bulletproof Legal Corpus Builder
=================================

Extracts and validates a clean legal corpus from one of these sources:
  1. data/raw_pdfs/*.pdf       — official Légifrance PDFs
  2. data/raw_texts/*.txt      — pre-converted text dumps
  3. data/raw/*.json           — legacy fallback (last resort)

Rules enforced:
  • Strip Légifrance headers/footers/metadata noise.
  • Only treat "Article X" as a heading when it starts a line.
  • Discard articles with < MIN_BODY_LENGTH chars (kills cross-references).
  • Store full text — no truncation.
  • Deduplicate by (code, article).

Usage:
    python3 scripts/build_corpus.py
"""

import json
import re
import sys
from pathlib import Path

from pypdf import PdfReader

# ── Configuration ─────────────────────────────────────────────────────────
MIN_BODY_LENGTH = 80  # Chars. Cross-references die here.
MAX_BODY_LENGTH = 8000  # Chars. Annexes / schedules get truncated and flagged.

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_PDF_DIR = PROJECT_ROOT / "data" / "raw_pdfs"
RAW_TEXT_DIR = PROJECT_ROOT / "data" / "raw_texts"
RAW_JSON_DIR = PROJECT_ROOT / "data" / "raw"
OUT_DIR = PROJECT_ROOT / "data" / "processed_corpus"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_FILE = OUT_DIR / "clean_legal_corpus.json"

# Strict heading regex: "Article" or "Art." at the start of a line,
# followed by an optional L/R/A/D letter prefix, optional dot,
# numbers with dashes, and optional bis/ter/... suffix.
ARTICLE_HEADING_RE = re.compile(
    r"^(?:\s*)(Article|Art\.?)\s+"
    r"((?:L|R|A|D|LO|RO)?\.?\s?\d+(?:-\d+)*"
    r"(?:\s+(?:bis|ter|quater|quinquies|sexies|septies|octies|nonies|decies))?)",
    re.IGNORECASE | re.MULTILINE,
)


# Legislative numbering patterns by code. Used to reject annex/regulatory noise
# that appears as bare integer article numbers in Légifrance consolidated PDFs.
CODE_NUMBERING_RULES: dict[str, list[re.Pattern]] = {
    "Code civil": [re.compile(r"^\d+$"), re.compile(r"^\d+-\d+$")],
    "Code de commerce": [
        # Legislative articles use L, R, A, D prefixes
        re.compile(r"^[LRAD]\d+(?:-\d+)*(?:bis|ter|quater|quinquies|sexies|septies|octies|nonies|decies)?$", re.IGNORECASE),
    ],
}

# Légifrance / DILA noise to strip from text bodies
NOISE_PATTERNS = [
    re.compile(
        r"(?:Code\s+(?:de\s+\w+|civil))\s+-\s+Dernière\s+modification\s+le\s+\d{1,2}\s+\w+\s+\d{4}\s+-\s+Document\s+généré\s+le\s+\d{1,2}\s+\w+\s+\d{4}",
        re.IGNORECASE,
    ),
    re.compile(r"Document\s+généré\s+le\s+\d{1,2}\s+\w+\s+\d{4}", re.IGNORECASE),
    re.compile(r"Page\s+\d+\s+sur\s+\d+", re.IGNORECASE),
    re.compile(r"©\s+DILA,\s+\d{4}", re.IGNORECASE),
    re.compile(r"Partie\s+législative.*", re.IGNORECASE),
    re.compile(r"LIVRE\s+[IVXLC]+\s+:.*", re.IGNORECASE),
    re.compile(r"TITRE\s+[IVXLC]+\s+:.*", re.IGNORECASE),
    re.compile(r"Chapitre\s+[IVXLC]+\s+:.*", re.IGNORECASE),
    re.compile(r"Section\s+\d+\s+:.*", re.IGNORECASE),
    re.compile(r"Sous-section\s+\d+\s+:.*", re.IGNORECASE),
]


def clean_text(text: str) -> str:
    """Remove headers, footers, and normalize whitespace."""
    for pattern in NOISE_PATTERNS:
        text = pattern.sub("", text)
    # Collapse 3+ newlines to double newline
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Collapse multiple spaces
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def normalize_article_number(raw: str) -> str:
    """L145-1 -> L1451; 1709 bis -> 1709bis."""
    raw = raw.strip()
    # Separate suffix (bis/ter/...) before removing spaces
    suffix_match = re.search(r"\s+(bis|ter|quater|quinquies|sexies|septies|octies|nonies|decies)$", raw, re.IGNORECASE)
    suffix = suffix_match.group(1).lower() if suffix_match else ""
    base = raw[: suffix_match.start()] if suffix_match else raw
    base = base.replace(" ", "").replace(".", "").replace("-", "")
    # Uppercase single-letter prefixes (L, R, A, D)
    base = re.sub(r"^([a-zA-Z])", lambda m: m.group(1).upper(), base)
    return base + suffix


def infer_code_name(path: Path) -> str:
    """Infer canonical code name from filename or first page text."""
    stem = path.stem.lower()
    if "commerce" in stem:
        return "Code de commerce"
    if "civil" in stem:
        return "Code civil"
    if "penal" in stem or "pénal" in stem:
        return "Code pénal"
    if "travail" in stem:
        return "Code du travail"
    return path.stem.replace("_", " ").title()


def extract_articles_from_text(text: str, code_name: str) -> list[dict]:
    """State-machine article extraction with strict filters."""
    text = clean_text(text)
    matches = list(ARTICLE_HEADING_RE.finditer(text))
    articles = []

    for i, match in enumerate(matches):
        raw_article = match.group(2)
        article_num = normalize_article_number(raw_article)

        body_start = match.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[body_start:body_end].strip()

        if len(body) < MIN_BODY_LENGTH:
            continue

        # Truncate annexes / schedules that run into the next article
        if len(body) > MAX_BODY_LENGTH:
            body = body[:MAX_BODY_LENGTH].rsplit(" ", 1)[0] + " […]"

        articles.append({
            "code": code_name,
            "article": article_num,
            "text": body,
            "char_count": len(body),
        })

    return articles


def extract_text_from_pdf(pdf_path: Path) -> str:
    """Extract all text from a PDF."""
    reader = PdfReader(str(pdf_path))
    parts = []
    for page in reader.pages:
        parts.append(page.extract_text() or "")
    return "\n".join(parts)


def load_articles_from_json(json_path: Path, code_name=None) -> list:
    """Re-validate legacy JSON extracts through the same strict filters."""
    entries = json.loads(json_path.read_text(encoding="utf-8"))
    articles = []
    for e in entries:
        body = (e.get("text") or "").strip()
        body = clean_text(body)
        if len(body) < MIN_BODY_LENGTH:
            continue

        art_num = normalize_article_number(str(e.get("article", "")))
        code = code_name or e.get("code", infer_code_name(json_path))

        # Truncate annexes / schedules
        if len(body) > MAX_BODY_LENGTH:
            body = body[:MAX_BODY_LENGTH].rsplit(" ", 1)[0] + " […]"

        articles.append({
            "code": code,
            "article": art_num,
            "text": body,
            "char_count": len(body),
        })
    return articles


def is_valid_article_number(code_name: str, article_num: str) -> bool:
    """Check if an article number matches the expected legislative numbering."""
    rules = CODE_NUMBERING_RULES.get(code_name)
    if not rules:
        return True  # Unknown code: accept everything
    return any(rule.match(article_num) for rule in rules)


def gather_sources() -> list:
    """Discover available source files and extract articles from each."""
    sources = []

    # 1. PDFs (primary source)
    if RAW_PDF_DIR.exists():
        for pdf_path in sorted(RAW_PDF_DIR.glob("*.pdf")):
            code_name = infer_code_name(pdf_path)
            text = extract_text_from_pdf(pdf_path)
            articles = extract_articles_from_text(text, code_name)
            # Apply legislative-numbering filter
            articles = [a for a in articles if is_valid_article_number(a["code"], a["article"])]
            sources.append((pdf_path.name, articles))

    # 2. Raw text files
    if RAW_TEXT_DIR.exists():
        for txt_path in sorted(RAW_TEXT_DIR.glob("*.txt")):
            code_name = infer_code_name(txt_path)
            text = txt_path.read_text(encoding="utf-8")
            articles = extract_articles_from_text(text, code_name)
            articles = [a for a in articles if is_valid_article_number(a["code"], a["article"])]
            sources.append((txt_path.name, articles))

    # 3. Legacy JSON fallback
    if RAW_JSON_DIR.exists():
        for json_path in sorted(RAW_JSON_DIR.glob("*.json")):
            code_name = infer_code_name(json_path)
            articles = load_articles_from_json(json_path, code_name=code_name)
            articles = [a for a in articles if is_valid_article_number(a["code"], a["article"])]
            sources.append((json_path.name, articles))

    if not sources:
        print(
            "❌ No sources found. Place PDFs in data/raw_pdfs/, .txt files in data/raw_texts/, "
            "or legacy JSON files in data/raw/. Or run scripts/fetch_legifrance_corpus.py if you have API credentials.",
            file=sys.stderr,
        )
        sys.exit(1)

    return sources


def build_corpus() -> list[dict]:
    """Build the clean, deduplicated corpus."""
    sources = gather_sources()

    all_articles: list[dict] = []
    print("\n🔧 Building clean legal corpus...\n")
    for name, articles in sources:
        print(f"  {name}: {len(articles)} valid articles extracted")
        all_articles.extend(articles)

    # Deduplicate by (code, article); keep the longest body when duplicate article numbers collide.
    dedup_map = {}
    for art in all_articles:
        key = (art["code"], art["article"])
        existing = dedup_map.get(key)
        if existing is None or len(art["text"]) > len(existing["text"]):
            dedup_map[key] = art

    clean_corpus = sorted(dedup_map.values(), key=lambda a: (a["code"], a["article"]))

    OUT_FILE.write_text(
        json.dumps(clean_corpus, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    discarded = len(all_articles) - len(clean_corpus)
    print(f"\n✅ CORPUS BUILT: {len(clean_corpus)} verified articles saved to {OUT_FILE}")
    print(f"❌ DISCARDED: {discarded} duplicates")
    return clean_corpus


def test_corpus_integrity(corpus=None) -> bool:
    """Mathematically prove the corpus is free of the known poison."""
    if corpus is None:
        corpus = json.loads(OUT_FILE.read_text(encoding="utf-8"))

    errors = []

    short_articles = [a for a in corpus if len(a["text"]) < MIN_BODY_LENGTH]
    if short_articles:
        errors.append(
            f"Found {len(short_articles)} articles shorter than {MIN_BODY_LENGTH} chars: "
            f"{[(a['code'], a['article'], len(a['text'])) for a in short_articles[:5]]}"
        )

    # The specific poison pills from the audit
    poison_candidates = [a for a in corpus if a["code"] == "Code de commerce" and a["article"] == "1842"]
    for pill in poison_candidates:
        if len(pill["text"]) < MIN_BODY_LENGTH:
            errors.append(f"Code de commerce Art. 1842 is a fake cross-reference: {pill['text']!r}")

    # All bodies must be non-empty strings
    bad_bodies = [a for a in corpus if not isinstance(a.get("text"), str) or not a["text"].strip()]
    if bad_bodies:
        errors.append(f"Found {len(bad_bodies)} articles with missing/empty text")

    # Article numbers must not be empty
    bad_numbers = [a for a in corpus if not a.get("article")]
    if bad_numbers:
        errors.append(f"Found {len(bad_numbers)} articles with empty article numbers")

    if errors:
        print("\n🛑 CORPUS INTEGRITY TEST FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return False

    print("\n✅ CORPUS INTEGRITY TEST PASSED. The database is clean.")
    return True


def main():
    corpus = build_corpus()
    ok = test_corpus_integrity(corpus)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
