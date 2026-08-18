"""
OpenLegi Live Article Verifier
==============================
Queries the OpenLegi MCP gateway to verify that a cited article:
  1. Exists in the official Légifrance database
  2. Is in force (VIGUEUR, not ABROGE)
  3. Returns the current text + Légifrance link

This is the "live verification layer" — used AFTER the firewall passes,
to confirm cited articles haven't been repealed or modified since the
PDF corpus was built.

Usage:
    from scripts.openlegi_verifier import verify_article_live, verify_citations_live

    # Single article
    result = verify_article_live("1709", "Code civil")
    # → {"found": True, "etat": "VIGUEUR", "text": "...", "url": "..."}

    # Batch (for all citations in an LLM response)
    results = verify_citations_live([
        {"code": "Code civil", "article": "1709"},
        {"code": "Code de commerce", "article": "L145-1"},
    ])

Requires: OPENLEGI_TOKEN in .env (get yours at https://auth.openlegi.fr/users/dashboard/)
"""

import json
import os
import time
from dotenv import load_dotenv
from pathlib import Path
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

OPENLEGI_TOKEN = os.environ.get("OPENLEGI_TOKEN", "").strip()
OPENLEGI_BASE = "https://mcp.openlegi.fr/legifrance/mcp"

_session_cache = {"id": None, "expires": 0}


def _init_session() -> str:
    """Initialize or reuse an MCP session (cached for 45 min)."""
    if _session_cache["id"] and time.time() < _session_cache["expires"]:
        return _session_cache["id"]

    headers = {
        "Authorization": f"Bearer {OPENLEGI_TOKEN}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    payload = {
        "jsonrpc": "2.0",
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "legal-design-agent", "version": "0.1.0"},
        },
        "id": 1,
    }
    r = requests.post(OPENLEGI_BASE, headers=headers, json=payload, timeout=15)
    r.raise_for_status()
    sid = r.headers.get("Mcp-Session-Id", "")
    if not sid:
        raise RuntimeError("OpenLegi did not return a session ID")
    _session_cache["id"] = sid
    _session_cache["expires"] = time.time() + 2700  # 45 min
    return sid


def _call_tool(tool_name: str, arguments: dict) -> dict:
    """Call an MCP tool and return the parsed result."""
    if not OPENLEGI_TOKEN:
        raise RuntimeError("Missing OPENLEGI_TOKEN in .env")

    sid = _init_session()
    headers = {
        "Authorization": f"Bearer {OPENLEGI_TOKEN}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Mcp-Session-Id": sid,
    }
    payload = {
        "jsonrpc": "2.0",
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
        "id": int(time.time() * 1000) % 100000,
    }
    r = requests.post(OPENLEGI_BASE, headers=headers, json=payload, timeout=30)
    r.raise_for_status()

    # Parse SSE response
    for line in r.text.split("\n"):
        if line.startswith("data: "):
            data = json.loads(line[6:])
            if "error" in data:
                raise RuntimeError(f"OpenLegi error: {data['error']}")
            if "result" in data:
                return data["result"]
    raise RuntimeError("OpenLegi returned no result")


def verify_article_live(article: str, code_name: str = "Code civil") -> dict:
    """
    Verify a single article against live Légifrance via OpenLegi.

    Returns:
        {
            "found": bool,
            "article_num": str,
            "etat": str,          # "VIGUEUR", "ABROGE", etc.
            "text": str,          # current official text
            "url": str,           # Légifrance link
            "version": str,       # article version
            "date_debut": str,
        }
    """
    try:
        result = _call_tool("rechercher_code", {
            "search": str(article),
            "code_name": code_name,
            "champ": "NUM_ARTICLE",
            "page_size": 1,
        })

        content = result.get("content", [])
        if not content:
            return {"found": False, "error": "no content returned"}

        text_block = content[0].get("text", "")

        # Parse the structured response
        # Look for "Article XXXX - (STATE) -"
        if "Article" not in text_block or "VIGUEUR" not in text_block and "ABROGE" not in text_block and "MODIFIE" not in text_block:
            return {"found": False, "error": "article not found in response"}

        # Extract state
        etat = "UNKNOWN"
        for state in ["VIGUEUR", "ABROGE", "MODIFIE", "PERIME"]:
            if f"({state})" in text_block:
                etat = state
                break

        # Extract Légifrance link
        url = ""
        for line in text_block.split("\n"):
            if "legifrance.gouv.fr" in line:
                url = line.split("Lien article Légifrance: ")[-1].strip() if "Lien article" in line else line.strip()
                break

        # Extract article text (between "Texte de l'article:" and "ARTICLES CITÉS:")
        article_text = ""
        if "Texte de l'article:" in text_block:
            start = text_block.index("Texte de l'article:") + len("Texte de l'article:")
            end = text_block.find("ARTICLES CITÉS:", start)
            if end == -1:
                end = len(text_block)
            article_text = text_block[start:end].strip()

        # Extract article ID
        art_id = ""
        for line in text_block.split("\n"):
            if "Identifiant article:" in line:
                art_id = line.split("Identifiant article:")[-1].strip()
                break

        # Extract version
        version = ""
        for line in text_block.split("\n"):
            if "Version article:" in line:
                version = line.split("Version article:")[-1].strip()
                break

        # Extract date début
        date_debut = ""
        for line in text_block.split("\n"):
            if "Date début vigueur:" in line:
                date_debut = line.split("Date début vigueur:")[-1].strip()
                break

        return {
            "found": True,
            "article_num": str(article),
            "code": code_name,
            "etat": etat,
            "text": article_text,
            "url": url,
            "article_id": art_id,
            "version": version,
            "date_debut": date_debut,
        }

    except Exception as e:
        return {"found": False, "error": str(e)}


def verify_citations_live(citations: list, max_verify: int = 5) -> list:
    """
    Verify a batch of citations against live Légifrance.
    Only verifies up to max_verify articles (to avoid rate limits).

    Args:
        citations: [{"code": "Code civil", "article": "1709"}, ...]
        max_verify: max articles to check (default 5)

    Returns:
        [
            {
                "code": "Code civil",
                "article": "1709",
                "live_found": True,
                "live_etat": "VIGUEUR",
                "live_url": "https://...",
                "live_text": "...",
            }
        ]
    """
    results = []
    for i, cit in enumerate(citations[:max_verify]):
        code = cit.get("code", "Code civil")
        article = cit.get("article", "")
        if not article:
            results.append({"code": code, "article": article, "live_found": False, "error": "no article number"})
            continue

        live = verify_article_live(article, code)
        results.append({
            "code": code,
            "article": article,
            "live_found": live.get("found", False),
            "live_etat": live.get("etat", "UNKNOWN"),
            "live_url": live.get("url", ""),
            "live_text": live.get("text", ""),
            "live_error": live.get("error", ""),
        })

        # Be polite to the API
        if i < min(len(citations), max_verify) - 1:
            time.sleep(0.5)

    return results


def is_article_in_force(article: str, code_name: str = "Code civil") -> bool:
    """Quick check: is this article currently in force?"""
    result = verify_article_live(article, code_name)
    return result.get("found", False) and result.get("etat", "").upper() == "VIGUEUR"


if __name__ == "__main__":
    # Test
    print("=== Verifying Code civil Art. 1709 ===")
    r = verify_article_live("1709", "Code civil")
    print(json.dumps(r, indent=2, ensure_ascii=False)[:1000])

    print("\n=== Verifying Code de commerce Art. L145-1 ===")
    r2 = verify_article_live("L145-1", "Code de commerce")
    print(json.dumps(r2, indent=2, ensure_ascii=False)[:1000])

    print("\n=== Batch test ===")
    r3 = verify_citations_live([
        {"code": "Code civil", "article": "1101"},
        {"code": "Code civil", "article": "8888"},  # fake
    ])
    for r in r3:
        print(f"  {r['code']} Art. {r['article']}: found={r['live_found']}, etat={r.get('live_etat','?')}")