"""
Folio vision QA — delegate the visual checking of RENDERED deliverables to a
vision LLM (default glm-5.3-flash via the project's configured endpoint).

Text metrics cannot see what a client sees: text clipped at page edges,
overlapping labels, unreadable diagram scales, a missing honesty footnote.
This replays each saved pipeline result through the deterministic renderer,
rasterizes every A4 page to PNG, and asks the vision model for a structured
visual QA, then a synthesis verdict per folio.

Usage:
    .venv/bin/python scripts/folio_vision_check.py <result.json> [<result2.json> ...] \
        [--out-dir evals/iterations/<label>/vision] [--model glm-5.3-flash]

Artifacts per case (under --out-dir/<case_id>/):
    folio_p1.png..       — the rasterized pages
    vision.json          — per-page QA + synthesis verdict
"""
import argparse
import base64
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase1_pipeline import LLM_HOST, LLM_API_KEY, _llm_model  # noqa: F401
from openai import OpenAI

# Rasterization needs cairo on macOS Homebrew (same fix as the runner).
import os
if sys.platform == "darwin" and not os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"):
    for _p in ("/opt/homebrew/lib", "/usr/local/lib"):
        if (Path(_p) / "libcairo.2.dylib").exists():
            os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = _p
            os.execv(sys.executable, [sys.executable] + sys.argv)

import cairosvg  # noqa: E402
from svg_renderer import render_folio  # noqa: E402

PAGE_PROMPT = """Tu es directeur de la publication juridique. Voici la page {n} sur {total} d'un livrable « folio » A4 (une analyse de contrat destinée au CLIENT non-juriste), rendu par un pipeline puis rasterisé. Contrôle qualité visuel : juge UNIQUEMENT ce que tu vois sur l'image.

Réponds UNIQUEMENT en JSON valide avec ces clés :
- "page": {n},
- "zones": liste des zones visibles (titre, résumé, sections, chips de risque, diagrammes, footnote « Fondements ») avec une lisibilité 0-10 chacune,
- "texte_tronque": tout texte coupé, débordant, superposé ou illisible (recopie l'extrait concerné),
- "diagrammes": pour chaque visuel : type, lisibilité 0-10, cohérence (échelle, libellés, légende, chiffres visibles),
- "chiffres_visibles": les montants/durées/dates lisibles sur la page,
- "charges_cognitives": ce qu'un client non-juriste retient en 10 secondes sur cette page,
- "defauts": défauts visuels concrets (chevauchements, alignements, débordements, contrastes, tailles de police),
- "verdict_page": "ok" ou "a_corriger", suivi d'une phrase de justification.
JSON uniquement, aucun autre texte."""

SYNTH_PROMPT = """Voici les contrôles qualité visuels (JSON) de chaque page d'un même folio :

{pages}

Synthétise en JSON avec ces clés :
- "verdict_folio": "presentable" | "a_corriger" | "inacceptable",
- "defauts_majeurs": les défauts qui gênent la lecture client (classés),
- "chiffres_verifies": les chiffres visibles d'un bout à l'autre du folio et leur cohérence entre pages,
- "ce_que_le_client_retient": les 3 messages qui sautent aux yeux,
- "action_unique": LA correction prioritaire si une seule était possible.
JSON uniquement."""


def _png_b64(path: Path) -> str:
    import io
    from PIL import Image
    img = Image.open(path)
    if img.mode != "RGB":
        img = img.convert("RGB")
    if max(img.size) > 1600:
        r = 1600 / max(img.size)
        img = img.resize((int(img.width * r), int(img.height * r)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _extract_json(text: str):
    t = (text or "").strip()
    if not t:
        return None
    if "```" in t:
        for block in t.split("```")[1::2]:
            cand = block.removeprefix("json").strip()
            try:
                return json.loads(cand)
            except json.JSONDecodeError:
                continue
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(t[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("results", nargs="+", help="pipeline result JSON path(s)")
    ap.add_argument("--out-dir", default="evals/iterations/vision")
    ap.add_argument("--model", default="glm-5.3-flash")
    args = ap.parse_args()

    out_base = Path(args.out_dir)
    out_base.mkdir(parents=True, exist_ok=True)
    client = OpenAI(base_url=f"{LLM_HOST}/v1", api_key=LLM_API_KEY)

    overall = {}
    for res_path in args.results:
        res_path = Path(res_path)
        case_id = res_path.stem
        case_dir = out_base / case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        result = json.loads(res_path.read_text(encoding="utf-8"))
        result.pop("_pages", None)
        pages, dropped, _ = render_folio(result)
        pngs = []
        for i, svg in enumerate(pages, 1):
            png = case_dir / f"folio_p{i}.png"
            cairosvg.svg2png(bytestring=svg.encode("utf-8"),
                             write_to=str(png), scale=1.6)
            pngs.append(png)
        print(f"[{case_id}] {len(pages)} pages rendues"
              + (f" ({dropped} sections élaguées)" if dropped else ""))

        page_analyses = []
        for n, png in enumerate(pngs, 1):
            content = ""
            for attempt in (1, 2):
                r = client.chat.completions.create(
                    model=args.model,
                    messages=[{"role": "user", "content": [
                        {"type": "text",
                         "text": PAGE_PROMPT.format(n=n, total=len(pngs))},
                        {"type": "image_url",
                         "image_url": {"url": _png_b64(png)}},
                    ]}],
                    max_tokens=16000, temperature=0.1,
                )
                content = (r.choices[0].message.content or "").strip()
                if content:
                    break
                time.sleep(2)
            data = _extract_json(content)
            if data is None:
                data = {"page": n, "error": "réponse non parsable",
                        "raw": (content or "")[:300]}
            page_analyses.append(data)
            verdict = data.get("verdict_page", "?")
            print(f"  p{n}: {verdict}")

        pages_json = json.dumps(page_analyses, ensure_ascii=False)
        synth = None
        # Same starvation fix as the pages: 8k burned on hidden reasoning
        # left an empty content channel; 16k + one retry is robust.
        for attempt in (1, 2):
            try:
                r = client.chat.completions.create(
                    model=args.model,
                    messages=[{"role": "user", "content": SYNTH_PROMPT.format(
                        pages=pages_json[:30000])}],
                    max_tokens=16000, temperature=0.1,
                )
                synth = _extract_json((r.choices[0].message.content or "").strip())
                if synth:
                    break
                time.sleep(2)
            except Exception as e:
                synth = {"error": str(e)}

        out = {"case": case_id, "pages": page_analyses, "synthesis": synth,
               "render": {"pages": len(pages), "dropped_sections": dropped}}
        (case_dir / "vision.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        overall[case_id] = {
            "verdict": (synth or {}).get("verdict_folio"),
            "action": (synth or {}).get("action_unique"),
        }
        print(f"  → verdict: {(synth or {}).get('verdict_folio')} | "
              f"action: {(synth or {}).get('action_unique')}")

    (out_base / "SUMMARY.json").write_text(
        json.dumps(overall, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n→ {out_base / 'SUMMARY.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())