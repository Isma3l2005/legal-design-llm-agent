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

INSTRUMENTS = {
    "MAR": ("Règlement (UE) 596/2014 (MAR)", "32014R0596"),
    "R2016/1055": ("Règlement d'exécution (UE) 2016/1055", "32016R1055"),
    "R2016/522": ("Règlement délégué (UE) 2016/522", "32016R0522"),
}
CANONICAL_LABELS = {label for label, _ in INSTRUMENTS.values()}

CANONICAL_LABEL_RE = re.compile(r"^(Règlement|Directive).*\(UE\).*\d{4}/\d+")

ARTICLE_HEADING_RE = re.compile(
    r"^Article\s+(premier|\d+[a-z]{0,2}(?:-\d+)*)\s*$", re.MULTILINE
)
MIN_BODY_LENGTH = 80
MAX_BODY_LENGTH = 8000

BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|tr|td|th|li|h[1-6]|table|section|article|br)\b[^>]*>",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"<[^>]+>")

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

    consolidated = "0" + base_celex[1:]
    q = (
        "SELECT ?ce WHERE { "
        f"?s <{CELEX_PROP}> ?ce . "
        f'FILTER(STRSTARTS(str(?ce), "{consolidated}")) '
        "}"
    )
    return sorted(row["ce"]["value"] for row in sparql(q))


def latest_consolidated(base_celex: str) -> str:
    ids = sparql_consolidations(base_celex)
    return ids[-1] if ids else base_celex


def work_uri_for_celex(celex: str) -> str:
    q = (
        f"SELECT ?s WHERE {{ ?s <{CELEX_PROP}> ?ce . "
        f'FILTER(STR(?ce) = "{celex}") }} LIMIT 1'
    )
    rows = sparql(q)
    if not rows:
        raise RuntimeError(f"No CELLAR work found for CELEX {celex}")
    return rows[0]["s"]["value"]


def french_xhtml_manifestation(work_uri: str) -> str:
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
    text = html.unescape(xhtml)
    text = BLOCK_TAG_RE.sub("\n", text)
    text = TAG_RE.sub("", text)
    text = html.unescape(text)

    text = text.replace(" ", " ").replace(" ", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def cut_at_annex(text: str) -> str:
    m = ANNEX_RE.search(text)
    return text[: m.start()] if m else text


def clean_body(body: str) -> str:
    body = CONSOLIDATION_MARK_RE.sub("", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


def parse_articles(text: str, code: str) -> list[dict]:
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
            print(
                f"  WARNING: {code} Art. {art} has {len(body)} chars "
                f"(> {MAX_BODY_LENGTH}); kept whole, chunking handles it",
                file=sys.stderr,
            )
        articles.append(
            {
                "code": code,
                "article": art,
                "text": body,
                "char_count": len(body),
                "jurisdiction": "EU",
            }
        )

    def _natural_key(rec):

        m = re.match(r"(\d+)([a-z]*)", rec["article"])
        return (int(m.group(1)), m.group(2)) if m else (10**9, rec["article"])

    return sorted(articles, key=_natural_key)


def merge_into_corpus(new_records: list[dict]) -> int:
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
    ap.add_argument(
        "--instrument", help=f"shorthand, comma-separated: {', '.join(INSTRUMENTS)}"
    )
    ap.add_argument("--all", action="store_true", help="all registered instruments")
    ap.add_argument("--code", help="canonical code label (validated)")
    ap.add_argument("--celex", help="base CELEX, e.g. 32014R0596")
    args = ap.parse_args()

    targets = []
    if args.all:
        targets = list(INSTRUMENTS.values())
    elif args.instrument:
        for key in args.instrument.split(","):
            key = key.strip()
            if key not in INSTRUMENTS:
                ap.error(
                    f"unknown instrument '{key}'. Registered: {', '.join(INSTRUMENTS)}"
                )
            targets.append(INSTRUMENTS[key])
    elif args.code and args.celex:
        if args.code not in CANONICAL_LABELS and not CANONICAL_LABEL_RE.match(
            args.code
        ):
            ap.error(
                f'--code must be a canonical label (e.g. "Règlement (UE) 596/2014 (MAR)").\n'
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
