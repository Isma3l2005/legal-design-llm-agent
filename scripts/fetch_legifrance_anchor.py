"""
P4a anchor pull — real French contract templates from Légifrance via the
OpenLegi MCP gateway (mcp.openlegi.fr).

Anchors ground the eval corpus against generator bias: real paper from the
Journal officiel, with the MCP server's metadata (état juridique, version,
Légifrance link) kept as provenance.

Current anchor:
  - CONTRAT TYPE DE LOCATION OU DE COLOCATION DE LOGEMENT NU
    (annexe 1 du décret n° 2015-587 du 29 mai 2015, version consolidée) —
    a real blank template: 40 bracketed placeholder fields, regime
    loi du 6 juillet 1989 (absent from the local corpus → regime-gap case).

Usage:
    .venv/bin/python scripts/fetch_legifrance_anchor.py
"""
import json
import os
import re
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

TOKEN = os.environ.get("OPENLEGI_TOKEN", "").strip()
BASE = "https://mcp.openlegi.fr/legifrance/mcp"
OUT_DIR = ROOT / "evals" / "golden_dataset" / "anchors"

ANCHORS = [
    {
        "key": "contrat_type_bail_nu",
        "tool": "rechercher_dans_texte_legal",
        "args": {"search": "Annexe 1", "text_id": "2015-587",
                 "champ": "NUM_ARTICLE", "page_size": 1},
        "match": "CONTRAT TYPE DE LOCATION OU DE COLOCATION DE LOGEMENT NU",
    },
]


def _init(headers):
    r = requests.post(BASE, headers=headers, json={
        "jsonrpc": "2.0", "method": "initialize", "id": 1,
        "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                   "clientInfo": {"name": "legal-design-agent", "version": "0.1.0"}},
    }, timeout=20)
    r.raise_for_status()
    sid = r.headers.get("Mcp-Session-Id", "")
    if not sid:
        raise RuntimeError("OpenLegi returned no session id")
    h2 = dict(headers, **{"Mcp-Session-Id": sid})
    requests.post(BASE, headers=h2, timeout=10,
                  json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    return h2


def _call_tool(headers, tool, args):
    r = requests.post(BASE, headers=headers, json={
        "jsonrpc": "2.0", "method": "tools/call",
        "params": {"name": tool, "arguments": args}, "id": 7,
    }, timeout=90)
    for line in r.text.split("\n"):
        if line.startswith("data: "):
            data = json.loads(line[6:])
            if "error" in data:
                raise RuntimeError(f"MCP error: {data['error']}")
            if "result" in data:
                content = data["result"].get("content", [])
                return content[0].get("text", "") if content else ""
    raise RuntimeError("no result in MCP response")


def extract_body(raw: str) -> str:
    """Pull the article text out of the MCP response envelope."""
    marker = "Texte de l'article:"
    i = raw.find(marker)
    if i == -1:
        raise RuntimeError("no 'Texte de l'article:' in response")
    body = raw[i + len(marker):]
    for stop in ("ARTICLES CITÉS:", "Articles cités:"):
        j = body.find(stop)
        if j != -1:
            body = body[:j]
    return body.strip()


def main() -> int:
    if not TOKEN:
        print("Missing OPENLEGI_TOKEN in .env", file=sys.stderr)
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    headers = _init(headers)
    ok = True
    for anchor in ANCHORS:
        print(f"→ fetching {anchor['key']} ...")
        try:
            raw = _call_tool(headers, anchor["tool"], anchor["args"])
            body = extract_body(raw)
            if anchor["match"] not in body[:400]:
                raise RuntimeError(
                    f"unexpected article (match {anchor['match']!r} not in head)")
            meta = {
                "key": anchor["key"],
                "source": "Légifrance via OpenLegi MCP (mcp.openlegi.fr)",
                "tool": anchor["tool"], "args": anchor["args"],
                "title": re.search(r"Titre du texte: (.+)", raw).group(1).strip()
                         if re.search(r"Titre du texte: (.+)", raw) else "",
                "article_id": re.search(r"Identifiant article: (\S+)", raw).group(1)
                              if re.search(r"Identifiant article: (\S+)", raw) else "",
                "etat": re.search(r"État juridique: (\S+)", raw).group(1)
                        if re.search(r"État juridique: (\S+)", raw) else "",
                "version": re.search(r"Version article: (\S+)", raw).group(1)
                           if re.search(r"Version article: (\S+)", raw) else "",
                "legifrance_url": re.search(r"Lien article Légifrance: (\S+)", raw).group(1)
                                  if re.search(r"Lien article Légifrance: (\S+)", raw) else "",
                "body_chars": len(body),
            }
            (OUT_DIR / f"{anchor['key']}.txt").write_text(body, encoding="utf-8")
            (OUT_DIR / f"{anchor['key']}.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  ✓ {meta['title'][:80]}")
            print(f"    état={meta['etat']} version={meta['version']} "
                  f"chars={meta['body_chars']}")
            print(f"    {meta['legifrance_url']}")
        except Exception as e:
            print(f"  ✗ {e}", file=sys.stderr)
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())