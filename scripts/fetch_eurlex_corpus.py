"""
Fetch EU law (MAR and its implementing acts) into the RAG corpus.

Discovery and download both go through CELLAR:
1. SPARQL finds the newest consolidated CELEX under each base (no hardcoded
   dates that go stale).
2. SPARQL resolves that consolidated CELEX to its work URI, then to the
   French expression's xhtml manifestation URL.
3. GET on the manifestation URL content-negotiates to the document.

eur-lex.europa.eu/legal-content/... is deliberately NOT used: it bounces
automated clients (302 to the TodayOJ index) even for valid CELEX ids.

Corpus-label discipline: retrieval filters and the citation alias table both
key on the payload `code` string, so this script refuses labels that are not
the canonical registered ones. Use --instrument shorthands, or pass the exact
canonical label with --code.

Parsing notes (validated against the real MAR consolidation):
- French acts number their first article "Article premier" (mapped to "1").
- Consolidation markers (▼M5, ▼B, ◄) are stripped from bodies.
- Non-breaking spaces are normalized to plain spaces.
- Everything from the first ANNEXE line on is dropped: annex correlation
  tables repeat "Article NN" rows and pollute the split. Annexes are not
  articles; if one is ever needed, ingest it as its own record.

Usage:
    python3 scripts/fetch_eurlex_corpus.py --instrument MAR
    python3 scripts/fetch_eurlex_corpus.py --all
"""

import argparse
import html
import json
import re
import sys
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CORPUS_FILE = PROJECT_ROOT / "data" / "processed_corpus" / "clean_legal_corpus.json"

SPARQL_ENDPOINT = "https://publications.europa.eu/webapi/rdf/sparql"
CDM = "http://publications.europa.eu/ontology/cdm"
CELEX_PROP = CDM + "#resource_legal_id_celex"
UA = "Mozilla/5.0 (compatible; legal-design-eu-corpus/1.0)"

# Instruments: shorthand -> (canonical corpus code label, base CELEX).
# The canonical label is the single source of truth: _CODE_ALIASES in
# phase1_pipeline.py normalizes LLM citations to exactly these strings, and
# retrieval filter_codes matches them verbatim in Qdrant payloads.
INSTRUMENTS = {
    "MAR": ("Règlement (UE) 596/2014 (MAR)", "32014R0596"),
    "R2016/1055": ("Règlement d'exécution (UE) 2016/1055", "32016R1055"),
    "R2016/522": ("Règlement délégué (UE) 2016/522", "32016R0522"),
}
CANONICAL_LABELS = {label for label, _ in INSTRUMENTS.values()}

# Canonical custom labels must look like an EU act ("Règlement (UE) 1234/56",
# "Directive (UE) ..."): enforced so a typo cannot fork the label namespace.
CANONICAL_LABEL_RE = re.compile(r"^(Règlement|Directive).*\(UE\).*\d{4}/\d+")

# Article heading on its own line in flattened text. "Article premier" is the
# French numbering of article 1; amending acts insert lettered numbers
# ("Article 5a"); hyphenated ranges occur in some acts.
ARTICLE_HEADING_RE = re.compile(r"^Article\s+(premier|\d+[a-z]{0,2}(?:-\d+)*)\s*$", re.MULTILINE)
MIN_BODY_LENGTH = 80
MAX_BODY_LENGTH = 8000

# Block-level tags become newlines before tag stripping, so headings survive
# on their own line regardless of the surrounding markup.
BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|tr|td|th|li|h[1-6]|table|section|article|br)\b[^>]*>",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"<[^>]+>")

# Consolidation markers: ▼B (base act), ▼M5 (amendment n), ◄ (end of amended
# block). They are editorial artifacts, not law.
CONSOLIDATION_MARK_RE = re.compile(r"▼[A-Z]{1,2}\d*|◄")

ANNEX_RE = re.compile(r"^ANNEXE\b", re.MULTILINE)


def sparql(query: str) -> list[dict]:
    r = requests.post(
        SPARQL_ENDPOINT,
        data={"query": query},
        headers={"Accept": "application/sparql-results+json", "User-Agent": UA},
        timeout=90,
    )
    r.raise_for_status()
    return r.json()["results"]["bindings"]


def sparql_consolidations(base_celex: str) -> list[str]:
    """Return every consolidated CELEX id under a base (e.g. 02014R0596-*).
    Empty when the act was never amended (no consolidated version exists)."""
    # The original act is 32014R0596; consolidated ids are 02014R0596-<date>.
    consolidated = "0" + base_celex[1:]
    q = (
        "SELECT ?ce WHERE { "
        f"?s <{CELEX_PROP}> ?ce . "
        f'FILTER(STRSTARTS(str(?ce), "{consolidated}")) '
        "}"
    )
    return sorted(row["ce"]["value"] for row in sparql(q))


def latest_consolidated(base_celex: str) -> str:
    """Newest consolidation: zero-padded YYYYMMDD sorts lexicographically.
    Falls back to the base act when no consolidation exists (never amended)."""
    ids = sparql_consolidations(base_celex)
    return ids[-1] if ids else base_celex


def work_uri_for_celex(celex: str) -> str:
    """Resolve a CELEX id to its CELLAR work URI. Comparison goes through
    STR(): CELEX literals are typed xsd:string and an untyped exact match
    silently returns zero rows."""
    q = (
        f"SELECT ?s WHERE {{ ?s <{CELEX_PROP}> ?ce . "
        f'FILTER(STR(?ce) = "{celex}") }} LIMIT 1'
    )
    rows = sparql(q)
    if not rows:
        raise RuntimeError(f"No CELLAR work found for CELEX {celex}")
    return rows[0]["s"]["value"]


def french_xhtml_manifestation(work_uri: str) -> str:
    """French expression -> xhtml manifestation URL of a CELLAR work."""
    q = f"""PREFIX cdm: <{CDM}#>
SELECT ?manif ?type WHERE {{
  ?expr cdm:expression_belongs_to_work <{work_uri}> ;
        cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/FRA> .
  ?manif cdm:manifestation_manifests_expression ?expr ;
         cdm:manifestation_type ?type .
  FILTER(STRENDS(LCASE(STR(?type)), "xhtml"))
}} LIMIT 1"""
    rows = sparql(q)
    if not rows:
        raise RuntimeError(f"No French XHTML manifestation for {work_uri}")
    return rows[0]["manif"]["value"]


def fetch_act_text(celex: str) -> str:
    """Download the French XHTML of a CELEX id through the CELLAR chain."""
    manif = french_xhtml_manifestation(work_uri_for_celex(celex))
    print(f"  → manifestation {manif.rsplit('/', 1)[-1]}")
    r = requests.get(
        manif,
        headers={"User-Agent": UA, "Accept": "application/xhtml+xml"},
        timeout=180,
    )
    r.raise_for_status()
    return r.text


def strip_to_text(xhtml: str) -> str:
    """Flatten XHTML to text, keeping block-level elements as line breaks so
    article headings land on their own line whatever the source markup."""
    text = html.unescape(xhtml)
    text = BLOCK_TAG_RE.sub("\n", text)
    text = TAG_RE.sub("", text)
    text = html.unescape(text)
    # Non-breaking spaces are real characters in EUR-Lex markup; normalize so
    # headings and embeddings see plain spaces.
    text = text.replace(" ", " ").replace(" ", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def cut_at_annex(text: str) -> str:
    """Drop everything from the first ANNEXE line: annex correlation tables
    repeat 'Article NN' rows and would create phantom articles."""
    m = ANNEX_RE.search(text)
    return text[:m.start()] if m else text


def clean_body(body: str) -> str:
    """Remove consolidation markers and re-collapse blank lines."""
    body = CONSOLIDATION_MARK_RE.sub("", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


def parse_articles(text: str, code: str) -> list[dict]:
    """Split flattened text on article headings into corpus records.

    An article number can surface several times (TOC stub, annex row, real
    body). Policy: keep the LONGEST body seen for each number. Combined with
    the annex cut, that leaves the real body.
    """
    matches = list(ARTICLE_HEADING_RE.finditer(text))
    by_number: dict[str, str] = {}
    for i, m in enumerate(matches):
        art = "1" if m.group(1) == "premier" else m.group(1)
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = clean_body(text[body_start:body_end])
        if len(body) > len(by_number.get(art, "")):
            by_number[art] = body

    articles = []
    for art, body in by_number.items():
        if len(body) < MIN_BODY_LENGTH:
            continue
        if len(body) > MAX_BODY_LENGTH:
            print(f"  WARNING: {code} Art. {art} has {len(body)} chars "
                  f"(> {MAX_BODY_LENGTH}); kept whole, chunking handles it",
                  file=sys.stderr)
        articles.append({
            "code": code,
            "article": art,
            "text": body,
            "char_count": len(body),
            "jurisdiction": "EU",
        })

    def _natural_key(rec):
        # Numeric-aware ordering: Art. 2 sorts before Art. 10.
        m = re.match(r"(\d+)([a-z]*)", rec["article"])
        return (int(m.group(1)), m.group(2)) if m else (10**9, rec["article"])

    return sorted(articles, key=_natural_key)


def merge_into_corpus(new_records: list[dict]) -> int:
    """Append EU records to clean_legal_corpus.json, replacing same-key rows
    (re-fetching an instrument refreshes it instead of duplicating it)."""
    existing = []
    if CORPUS_FILE.exists():
        existing = json.loads(CORPUS_FILE.read_text(encoding="utf-8"))

    merged = {(e.get("code"), e.get("article")): e for e in existing}
    added = 0
    for rec in new_records:
        key = (rec["code"], rec["article"])
        if key not in merged:
            added += 1
        merged[key] = rec

    def _order(r):
        c = r.get("code", "")
        a = r.get("article", "")
        m = re.match(r"(\d+)", a)
        akey = (0, int(m.group(1)), a) if m else (1, 0, a)
        # French codes first, then EU law, natural article order inside each.
        return (0 if c.startswith("Code") else 1, c, akey)

    ordered = sorted(merged.values(), key=_order)
    CORPUS_FILE.write_text(
        json.dumps(ordered, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return added


def build_instrument(code: str, base_celex: str) -> list[dict]:
    print(f"Finding latest consolidated version of {base_celex} ...")
    celex = latest_consolidated(base_celex)
    print(f"  → {celex}")
    print("Downloading French XHTML ...")
    xhtml = fetch_act_text(celex)
    text = cut_at_annex(strip_to_text(xhtml))
    articles = parse_articles(text, code)
    print(f"  → {len(articles)} articles parsed")
    return articles


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instrument",
                    help=f"shorthand, comma-separated: {', '.join(INSTRUMENTS)}")
    ap.add_argument("--all", action="store_true", help="all registered instruments")
    ap.add_argument("--code", help="canonical code label (validated)")
    ap.add_argument("--celex", help="base CELEX, e.g. 32014R0596")
    args = ap.parse_args()

    targets = []  # list of (canonical_code, base_celex)
    if args.all:
        targets = list(INSTRUMENTS.values())
    elif args.instrument:
        for key in args.instrument.split(","):
            key = key.strip()
            if key not in INSTRUMENTS:
                ap.error(f"unknown instrument '{key}'. Registered: {', '.join(INSTRUMENTS)}")
            targets.append(INSTRUMENTS[key])
    elif args.code and args.celex:
        if args.code not in CANONICAL_LABELS and not CANONICAL_LABEL_RE.match(args.code):
            ap.error(
                f"--code must be a canonical label (e.g. \"Règlement (UE) 596/2014 (MAR)\").\n"
                f"Registered: {sorted(CANONICAL_LABELS)}\n"
                "A freeform label forks the namespace that retrieval filters and "
                "citation aliases key on."
            )
        targets = [(args.code, args.celex)]
    else:
        ap.error("pass --instrument, --all, or --code + --celex")

    all_records = []
    for code, base in targets:
        try:
            all_records.extend(build_instrument(code, base))
        except Exception as e:
            print(f"⚠️  {code}: {e}", file=sys.stderr)

    if not all_records:
        print("No records fetched. Check network and CELEX ids.", file=sys.stderr)
        sys.exit(1)

    added = merge_into_corpus(all_records)
    print(f"✅ Injected {len(all_records)} articles ({added} new) → {CORPUS_FILE}")
    print("Next: python3 scripts/build_embeddings.py  (offline reindex)")


if __name__ == "__main__":
    main()
