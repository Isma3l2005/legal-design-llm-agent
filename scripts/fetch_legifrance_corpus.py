"""
Fetch authoritative legal corpus from Légifrance via the PISTE API.

This script uses the official PISTE API (https://piste.gouv.fr) and/or
OpenLegi as a convenience gateway. Credentials are read from the .env file:
    LEGIFRANCE_CLIENT_ID
    LEGIFRANCE_CLIENT_SECRET

Usage:
    python3 scripts/fetch_legifrance_corpus.py
"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = PROJECT_ROOT / "data" / "processed_corpus"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_FILE = OUT_DIR / "clean_legal_corpus.json"

load_dotenv(PROJECT_ROOT / ".env")

CLIENT_ID = os.environ.get("LEGIFRANCE_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("LEGIFRANCE_CLIENT_SECRET", "").strip()

PISTE_TOKEN_URL = "https://oauth.piste.gouv.fr/api/oauth/token"
PISTE_API_BASE = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app/consult"

# Codes to fetch (canonical names accepted by the PISTE /consult/code endpoint)
TARGET_CODES = [
    "Code civil",
    "Code de commerce",
]


def get_access_token() -> str:
    """Obtain an OAuth2 access token from PISTE."""
    if not CLIENT_ID or not CLIENT_SECRET:
        raise RuntimeError(
            "Missing LEGIFRANCE_CLIENT_ID or LEGIFRANCE_CLIENT_SECRET in .env"
        )

    resp = requests.post(
        PISTE_TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "scope": "openid",
        },
        timeout=30,
    )
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("No access_token in PISTE response")
    return token


def fetch_code_articles(code_name: str, token: str) -> list[dict]:
    """Fetch all articles for a given code using the /code endpoint."""
    # 1. First call: get the code structure and article list
    url = f"{PISTE_API_BASE}/code"
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "textId": code_name,
        "date": time.strftime("%Y-%m-%d"),
    }

    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    resp.raise_for_status()
    data = resp.json()

    # The PISTE response is deeply nested. We recursively collect article IDs.
    article_ids = []

    def collect_articles(node):
        if not isinstance(node, dict):
            return
        if node.get("type") == "ARTICLE" and node.get("id"):
            article_ids.append(node["id"])
        for child in node.get("children", []):
            collect_articles(child)
        # Some endpoints return articles under different keys
        for key in ("articles", "articleIds"):
            for item in node.get(key, []):
                if isinstance(item, dict) and item.get("id"):
                    article_ids.append(item["id"])
                elif isinstance(item, str):
                    article_ids.append(item)

    collect_articles(data)
    print(f"  {code_name}: found {len(article_ids)} article IDs")

    # 2. Fetch each article by ID
    articles = []
    for i, article_id in enumerate(article_ids):
        try:
            article = fetch_article_by_id(article_id, token)
            if article:
                articles.append(article)
        except Exception as e:
            print(f"    ⚠️ Failed to fetch {article_id}: {e}")

        if (i + 1) % 50 == 0:
            print(f"    Fetched {i + 1}/{len(article_ids)} articles")
            # Be polite to the API
            time.sleep(0.5)

    return articles


def fetch_article_by_id(article_id: str, token: str) -> Optional[dict]:
    """Fetch a single article by its Légifrance article ID (LEGIARTI...)."""
    url = f"{PISTE_API_BASE}/article"
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"id": article_id}

    resp = requests.post(url, headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    article = data.get("article", {})
    if not article:
        return None

    text = article.get("texte", "") or article.get("text", "")
    if not text or len(text.strip()) < 80:
        return None

    # Determine article number and code
    article_num = article.get("num", "")
    code_name = article.get("code", "")
    if not article_num or not code_name:
        # Try to parse from article title / context
        title = article.get("title", "")
        # Format is often "Code civil - Article 1709"
        if " - Article " in title:
            code_name, article_num = title.split(" - Article ", 1)

    return {
        "code": code_name.strip(),
        "article": str(article_num).strip(),
        "text": text.strip(),
        "article_id": article_id,
        "date_debut": article.get("dateDebut", ""),
        "date_fin": article.get("dateFin", ""),
        "etat": article.get("etat", ""),
        "source": "Légifrance API (PISTE)",
    }


def build_corpus_from_api() -> list[dict]:
    """Fetch all target codes and build the clean corpus."""
    token = get_access_token()
    print("✅ Authenticated with PISTE\n")

    all_articles = []
    for code_name in TARGET_CODES:
        print(f"🔍 Fetching {code_name}...")
        articles = fetch_code_articles(code_name, token)
        print(f"  -> {len(articles)} valid articles\n")
        all_articles.extend(articles)

    # Deduplicate by (code, article)
    dedup_map: dict[tuple[str, str], dict] = {}
    for art in all_articles:
        key = (art["code"], art["article"])
        existing = dedup_map.get(key)
        if existing is None or len(art["text"]) > len(existing["text"]):
            dedup_map[key] = art

    corpus = sorted(dedup_map.values(), key=lambda a: (a["code"], a["article"]))
    OUT_FILE.write_text(
        json.dumps(corpus, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"✅ CORPUS BUILT: {len(corpus)} articles from API → {OUT_FILE}")
    return corpus


def main():
    try:
        build_corpus_from_api()
    except RuntimeError as e:
        print(f"\n🛑 {e}", file=sys.stderr)
        print(
            "\nTo use the Légifrance API source:"
            "\n  1. Create an application on https://piste.gouv.fr"
            "\n  2. Subscribe to the 'Légifrance' API"
            "\n  3. Copy the OAuth Client ID and Client Secret to .env"
            "\n  4. Re-run this script.\n",
            file=sys.stderr,
        )
        sys.exit(1)
    except Exception as e:
        print(f"\n🛑 Unexpected error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
