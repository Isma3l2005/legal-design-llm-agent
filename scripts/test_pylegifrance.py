"""
Test pylegifrance with real PISTE credentials.
"""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from pylegifrance import recherche_CODE

print("Testing pylegifrance...")
try:
    result = recherche_CODE(
        code_name="Code civil",
        search="1709",
        formatter=True,
    )
    print("SUCCESS")
    print(json.dumps(result, ensure_ascii=False, indent=2)[:1500])
except Exception as e:
    print(f"ERROR: {type(e).__name__}: {e}")
