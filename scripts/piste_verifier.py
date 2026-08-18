"""
PISTE Live Article Verifier
============================
Uses the /consult/getArticle endpoint (which works) to verify that an article
in our PDF corpus matches the current text on Légifrance.

Usage:
    from scripts.piste_verifier import verify_article_live
    result = verify_article_live('LEGIARTI000006427073')

Note: This requires a PISTE OAuth token and the article's Légifrance ID (LEGIARTI...).
The search endpoint (/consult/search) returns 403 for most API keys — only
getArticle works. You need the article ID to verify.
"""

import os
import time
import requests
from dotenv import load_dotenv
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

CLIENT_ID = os.environ.get("LEGIFRANCE_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("LEGIFRANCE_CLIENT_SECRET", "").strip()

PISTE_TOKEN_URL = "https://oauth.piste.gouv.fr/api/oauth/token"
PISTE_API_BASE = "https://api.piste.gouv.fr/dila/legifrance/lf-engine-app/consult"

_token_cache = {"token": None, "expires": 0}


def get_access_token() -> str:
    """Get or refresh the PISTE OAuth token (cached for 50 min)."""
    if _token_cache["token"] and time.time() < _token_cache["expires"]:
        return _token_cache["token"]

    if not CLIENT_ID or not CLIENT_SECRET:
        raise RuntimeError("Missing LEGIFRANCE_CLIENT_ID or LEGIFRANCE_CLIENT_SECRET")

    resp = requests.post(
        PISTE_TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
        timeout=30,
    )
    resp.raise_for_status()
    _token_cache["token"] = resp.json()["access_token"]
    _token_cache["expires"] = time.time() + 3000  # 50 min
    return _token_cache["token"]


def verify_article_live(legifrance_id: str) -> dict:
    """
    Fetch an article by its Légifrance ID and return the current text.

    Returns:
        {
            "found": bool,
            "num": str,
            "text": str,
            "etat": str,  # "VIGUEUR", "ABROGE", etc.
            "date_debut": str,
            "date_fin": str,
        }
    """
    token = get_access_token()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {"id": legifrance_id}

    resp = requests.post(
        f"{PISTE_API_BASE}/getArticle",
        headers=headers,
        json=payload,
        timeout=30,
    )

    if resp.status_code != 200:
        return {"found": False, "error": f"HTTP {resp.status_code}"}

    data = resp.json()
    article = data.get("article", {})

    return {
        "found": True,
        "num": article.get("num", ""),
        "text": (article.get("texte") or article.get("text") or "").strip(),
        "etat": article.get("etat", ""),
        "date_debut": article.get("dateDebut", ""),
        "date_fin": article.get("dateFin", ""),
        "id": legifrance_id,
    }


def check_article_in_force(legifrance_id: str) -> bool:
    """Returns True if the article is in force (VIGUEUR), False if abrogé."""
    result = verify_article_live(legifrance_id)
    return result.get("etat", "").upper() in ("VIGUEUR", "VIGUEUR_NON determined")


if __name__ == "__main__":
    # Test with a known article ID
    test_id = "LEGIARTI000006427073"
    print(f"Verifying article {test_id}...")
    result = verify_article_live(test_id)
    print(f"Found: {result.get('found')}")
    print(f"Num: {result.get('num')}")
    print(f"Etat: {result.get('etat')}")
    print(f"Text: {result.get('text', '')[:200]}")