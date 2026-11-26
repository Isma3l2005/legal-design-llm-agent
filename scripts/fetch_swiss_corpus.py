#!/usr/bin/env python3
"""Fetch official Swiss Federal Law (Recueil systématique / RS) from Fedlex.

Queries the Swiss Federal Chancellery's open Fedlex SPARQL endpoint
(https://fedlex.data.admin.ch/sparqlendpoint) to resolve the latest in-force
French Akoma Ntoso XML (or HTML fallback) for key Swiss codes:

  - RS 220      Code des obligations (CO)
  - RS 210      Code civil suisse (CC)
  - RS 235.1    Loi fédérale sur la protection des données (LPD / nLPD)
  - RS 221.301  Loi fédérale contre la concurrence déloyale (LCD)
  - RS 950.1    Loi fédérale sur les services financiers (LSFin)

Writes structured articles to data/processed_corpus/swiss_legal_corpus.json.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = PROJECT_ROOT / "data" / "processed_corpus"
OUT_DIR.mkdir(parents=True, exist_ok=True)
SWISS_CORPUS_FILE = OUT_DIR / "swiss_legal_corpus.json"
RAW_XML_DIR = PROJECT_ROOT / "data" / "raw_swiss_xml"

SPARQL_ENDPOINT = "https://fedlex.data.admin.ch/sparqlendpoint"
UA = "Mozilla/5.0 (compatible; legal-design-swiss-corpus/1.0)"

# Canonical Swiss acts relevant to commercial, contract, corporate, data & finance law.
SWISS_ACTS: Dict[str, Dict[str, str]] = {
    "CO": {
        "rs": "220",
        "code": "Code des obligations (CO)",
        "short": "CO",
        "eli_hint": "https://fedlex.data.admin.ch/eli/cc/27/317_321_377",
    },
    "CC": {
        "rs": "210",
        "code": "Code civil suisse (CC)",
        "short": "CC",
        "eli_hint": "https://fedlex.data.admin.ch/eli/cc/24/233_245_233",
    },
    "LPD": {
        "rs": "235.1",
        "code": "Loi fédérale sur la protection des données (LPD)",
        "short": "LPD",
        "eli_hint": "https://fedlex.data.admin.ch/eli/cc/2022/491",
    },
    "LCD": {
        "rs": "221.301",
        "code": "Loi fédérale contre la concurrence déloyale (LCD)",
        "short": "LCD",
        "eli_hint": "https://fedlex.data.admin.ch/eli/cc/1988/223_223_223",
    },
    "LSFin": {
        "rs": "950.1",
        "code": "Loi fédérale sur les services financiers (LSFin)",
        "short": "LSFin",
        "eli_hint": "https://fedlex.data.admin.ch/eli/cc/2019/758",
    },
}

MIN_BODY_LENGTH = 20
MAX_BODY_LENGTH = 8000


def sparql_query(query: str) -> List[Dict[str, Any]]:
    resp = requests.post(
        SPARQL_ENDPOINT,
        data={"query": query},
        headers={
            "Accept": "application/sparql-results+json",
            "User-Agent": UA,
        },
        timeout=90,
    )
    resp.raise_for_status()
    return resp.json().get("results", {}).get("bindings", [])


def resolve_latest_french_xml(rs_number: str, eli_hint: str = "") -> Tuple[str, str, str]:
    """Return (file_url, version_date, consolidation_uri) for the latest French XML of an RS act."""
    # Query Fedlex Jolux graph for the most recent Consolidation of the RS number in French.
    q = f"""PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
SELECT ?consolidation ?dateApp ?fileUrl ?format WHERE {{
  ?act a jolux:ConsolidationAbstract ;
       jolux:classifiedByTaxonomyEntry ?tax .
  ?tax jolux:historicalLegalId "{rs_number}" .
  ?consolidation jolux:isMemberOf ?act ;
                 jolux:dateApplicability ?dateApp ;
                 jolux:isRealizedBy ?expr .
  ?expr jolux:language <http://publications.europa.eu/resource/authority/language/FRA> ;
        jolux:isEmbodiedBy ?manif .
  ?manif jolux:format ?format ;
         jolux:isExemplifiedBy ?fileUrl .
  FILTER(CONTAINS(LCASE(STR(?format)), "xml") || STRENDS(LCASE(STR(?fileUrl)), ".xml"))
}}
ORDER BY DESC(?dateApp)
LIMIT 10"""
    rows = sparql_query(q)

    # Fallback: query directly by ELI URI if taxonomy lookup returned nothing
    if not rows and eli_hint:
        q2 = f"""PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
SELECT ?consolidation ?dateApp ?fileUrl ?format WHERE {{
  ?consolidation jolux:isMemberOf <{eli_hint}> ;
                 jolux:dateApplicability ?dateApp ;
                 jolux:isRealizedBy ?expr .
  ?expr jolux:language <http://publications.europa.eu/resource/authority/language/FRA> ;
        jolux:isEmbodiedBy ?manif .
  ?manif jolux:format ?format ;
         jolux:isExemplifiedBy ?fileUrl .
  FILTER(CONTAINS(LCASE(STR(?format)), "xml") || STRENDS(LCASE(STR(?fileUrl)), ".xml"))
}}
ORDER BY DESC(?dateApp)
LIMIT 10"""
        rows = sparql_query(q2)

    if not rows:
        raise RuntimeError(f"Could not resolve Fedlex French XML for RS {rs_number}")

    # Prefer a consolidation whose dateApp is <= today (avoid future unentered revisions if present)
    from datetime import date

    today = date.today().isoformat()
    chosen = None
    for row in rows:
        d = row.get("dateApp", {}).get("value", "")[:10]
        if d and d <= today:
            chosen = row
            break
    if chosen is None:
        chosen = rows[0]

    file_url = chosen["fileUrl"]["value"]
    version_date = chosen.get("dateApp", {}).get("value", "")[:10]
    consolidation_uri = chosen.get("consolidation", {}).get("value", "")
    return file_url, version_date, consolidation_uri


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _clean_ws(s: str) -> str:
    s = html_lib.unescape(s or "")
    s = s.replace("\u00a0", " ").replace("\u202f", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _extract_text_excluding_footnotes(elem: ET.Element) -> str:
    """Recursively extract clean text from an Akoma Ntoso element, skipping footnote refs."""
    parts: List[str] = []

    def walk(node: ET.Element) -> None:
        tag = _local_tag(node.tag)
        if tag in ("authorialNote", "note", "footnote", "remark"):
            return
        if tag in ("p", "paragraph", "item", "blockList", "listIntroduction", "subparagraph"):
            if parts and not parts[-1].endswith("\n"):
                parts.append("\n")
        if node.text:
            parts.append(node.text)
        for child in node:
            walk(child)
            if child.tail:
                parts.append(child.tail)
        if tag in ("p", "paragraph", "item", "heading", "subheading"):
            if parts and not parts[-1].endswith("\n"):
                parts.append("\n")

    walk(elem)
    raw = "".join(parts)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
    # Join paragraph numbers that got split onto their own line ("1\nLe contrat..." -> "1 Le contrat...")
    merged: List[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln:
            i += 1
            continue
        if re.fullmatch(r"\d+[a-z]?|[a-z]\.|\d+\.", ln) and i + 1 < len(lines) and lines[i + 1]:
            merged.append(f"{ln} {lines[i + 1]}")
            i += 2
        else:
            merged.append(ln)
            i += 1
    return _clean_ws("\n".join(merged))


def normalize_swiss_article_num(raw_num: str) -> str:
    s = _clean_ws(raw_num)
    s = re.sub(r"^\s*Art\.?\s*", "", s, flags=re.I)
    s = re.sub(r"^\s*Article\s*", "", s, flags=re.I)
    # Remove trailing superscript footnote markers attached after a space or punctuation
    s = re.sub(r"\s+\d+$", "", s)
    # Collapse spaces between number and letter/suffix: "321 a" -> "321a", "105 bis" -> "105bis"
    s = re.sub(r"\s+", "", s)
    s = s.rstrip(".")
    return s


def parse_akoma_ntoso_articles(
    xml_bytes: bytes,
    code_name: str,
    rs_number: str,
    version_date: str,
    official_url: str,
) -> List[Dict[str, Any]]:
    root = ET.fromstring(xml_bytes)
    articles: List[Dict[str, Any]] = []
    seen = set()

    for elem in root.iter():
        if _local_tag(elem.tag) != "article":
            continue
        # Extract <num> and <heading> direct children
        num_el = None
        heading_el = None
        body_children: List[ET.Element] = []
        for child in elem:
            ctag = _local_tag(child.tag)
            if ctag == "num" and num_el is None:
                num_el = child
            elif ctag == "heading" and heading_el is None:
                heading_el = child
            elif ctag not in ("authorialNote", "note"):
                body_children.append(child)

        if num_el is None:
            continue
        raw_num = _extract_text_excluding_footnotes(num_el)
        art_num = normalize_swiss_article_num(raw_num)
        if not art_num or not re.search(r"\d", art_num):
            continue

        heading = _extract_text_excluding_footnotes(heading_el) if heading_el is not None else ""
        body_parts = [_extract_text_excluding_footnotes(ch) for ch in body_children]
        body = _clean_ws("\n".join(p for p in body_parts if p))

        # Skip repealed/empty articles ("Abrogé", "…", etc.)
        if not body or re.fullmatch(r"abrog[ée]s?\.?|…+|\.+", body, re.I):
            continue

        full_text = f"{heading}\n{body}".strip() if heading else body
        if len(full_text) < MIN_BODY_LENGTH:
            continue
        if len(full_text) > MAX_BODY_LENGTH:
            full_text = full_text[:MAX_BODY_LENGTH].rsplit(" ", 1)[0] + " […]"

        key = (code_name, art_num)
        if key in seen:
            continue
        seen.add(key)

        articles.append(
            {
                "code": code_name,
                "article": art_num,
                "heading": heading,
                "text": full_text,
                "char_count": len(full_text),
                "jurisdiction": "CH",
                "rs_number": rs_number,
                "version_date": version_date,
                "official_url": official_url,
            }
        )

    return articles


def fetch_all(act_keys: List[str], save_xml: bool = True) -> List[Dict[str, Any]]:
    if save_xml:
        RAW_XML_DIR.mkdir(parents=True, exist_ok=True)
    all_articles: List[Dict[str, Any]] = []
    for key in act_keys:
        meta = SWISS_ACTS[key]
        rs = meta["rs"]
        code_name = meta["code"]
        print(f"Resolving RS {rs} ({code_name}) via Fedlex SPARQL...")
        file_url, version_date, cons_uri = resolve_latest_french_xml(
            rs, eli_hint=meta.get("eli_hint", "")
        )
        official_url = (
            f"https://www.fedlex.admin.ch/eli/cc/{rs}/fr"
            if not cons_uri
            else cons_uri.replace("fedlex.data.admin.ch", "www.fedlex.admin.ch") + "/fr"
        )
        print(f"  -> version {version_date} | {file_url}")
        resp = requests.get(file_url, headers={"User-Agent": UA}, timeout=120)
        resp.raise_for_status()
        xml_bytes = resp.content
        if save_xml:
            (RAW_XML_DIR / f"RS_{rs.replace('.', '_')}_{version_date}.xml").write_bytes(xml_bytes)
        articles = parse_akoma_ntoso_articles(
            xml_bytes=xml_bytes,
            code_name=code_name,
            rs_number=rs,
            version_date=version_date,
            official_url=official_url,
        )
        print(f"  -> extracted {len(articles)} active articles")
        all_articles.extend(articles)
    return all_articles


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch official Swiss Federal Law from Fedlex")
    ap.add_argument(
        "--acts",
        nargs="+",
        choices=list(SWISS_ACTS.keys()),
        default=list(SWISS_ACTS.keys()),
        help="Swiss acts to fetch (default: all)",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=SWISS_CORPUS_FILE,
        help="Output JSON path",
    )
    args = ap.parse_args()

    articles = fetch_all(args.acts)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(articles, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nSaved {len(articles)} Swiss federal articles to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
