"""
Probe OpenLegi API to validate a token and discover available endpoints.

Usage:
    python3 scripts/probe_openlegi.py

Credentials: OPENLEGI_TOKEN from .env
"""
import json
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

TOKEN = os.environ.get("OPENLEGI_TOKEN", "").strip()
if not TOKEN:
    print("Missing OPENLEGI_TOKEN in .env", file=sys.stderr)
    sys.exit(1)

BASE_URL = "https://mcp.openlegi.fr"


def call(path: str, payload: dict | None = None) -> dict:
    url = f"{BASE_URL}{path}"
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Content-Type": "application/json",
    }
    try:
        resp = requests.post(url, headers=headers, json=payload or {}, timeout=30)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"Error calling {path}: {e}", file=sys.stderr)
        return {}


def main():
    # 1. Health check
    try:
        health = requests.get(f"{BASE_URL}/health", timeout=10)
        print("Health check:", health.status_code, health.text[:200])
    except Exception as e:
        print("Health check failed:", e, file=sys.stderr)

    # 2. Try common MCP tool endpoints
    probes = [
        ("/legifrance/mcp/rechercher_code", {"code_name": "Code civil", "search": "1709"}),
        ("/legifrance/mcp/liste_codes", {}),
        ("/legifrance/mcp/rechercher_code", {"code_name": "Code de commerce", "search": "L145-1"}),
    ]

    for path, payload in probes:
        print(f"\n--- Probing {path} ---")
        result = call(path, payload)
        print(json.dumps(result, ensure_ascii=False, indent=2)[:2000])


if __name__ == "__main__":
    main()
