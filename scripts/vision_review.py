"""
Delegate the image analysis of contract PDF pages to a vision LLM
(default: glm-5.3-flash) through the project's configured generation
endpoint (LDA_LLM_HOST / LDA_API_KEY — see the phase1_pipeline config).
The API key is never printed or stored.

Per page: one structured call — legal content, exact printed structure,
visual artifacts (signatures, tables, stamps), transcription quality, and
what a pure text-layer extraction would miss. Then one synthesis call
across all pages.

Usage:
    .venv/bin/python scripts/vision_review.py <pages-dir> <out.json> \
        [--model glm-5.3-flash]
"""
import base64
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phase1_pipeline import LLM_HOST, LLM_API_KEY  # noqa: E402
from openai import OpenAI  # noqa: E402

MAX_IMAGE_W = 1100  # downscale for payload + vision-model budget


def _encode(path: Path) -> str:
    """JPEG data-URI, downscaled — vision models need frames, not pixels."""
    from PIL import Image
    img = Image.open(path).convert("RGB")
    if img.width > MAX_IMAGE_W:
        img = img.resize((MAX_IMAGE_W, int(img.height * MAX_IMAGE_W / img.width)))
    import io
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


PAGE_PROMPT = """Tu es juriste analyste. Voici l'image de la page {n} sur {total} d'un contrat reçu en PDF. Analyse-la comme si tu ne disposais QUE de cette image (aucune extraction texte).

Réponds UNIQUEMENT en JSON valide avec ces clés :
- "page": {n},
- "structure": titres et numéros d'articles EXACTEMENT tels qu'imprimés (recopie la ponctuation — note précisément comment les tirets séparateurs d'articles sont imprimés),
- "contenu_juridique": points clés vus sur la page (obligations, montants, durées, conditions, garanties, sanctions, clauses types),
- "elements_visuels": éléments non textuels (tableaux, cases à cocher, lignes de signature, paraphes, tampons, annotations manuscrites, logos, en-têtes/pieds de page, pagination),
- "qualite_texte": anomalies typographiques visibles (caractères, tirets, accents, alignements, corps du texte),
- "champs_non_remplis": champs vides, crochets ou espaces à compléter visibles sur la page,
- "anomalies_extraction": ce qu'une extraction AUTOMATIQUE DE TEXTE (sans vision) risquerait de rater ou de mal lire sur cette page.
JSON uniquement, aucun autre texte."""

SYNTH_PROMPT = """Voici les analyses (JSON) de chaque page d'un même contrat, faites en ne voyant que les images des pages :

{pages}

Synthétise en JSON avec ces clés :
- "nature_document": type exact de document et son état (modèle à remplir ? contrat signé ?),
- "structure_globale": plan du document,
- "mecanismes_contractuels": les mécanismes juridiques clés (prix, garanties, conditions suspensives, earn-out, non-concurrence, etc.) et leur articulation,
- "necessite_vision": les informations qui NÉCESSITENT l'analyse d'image (éléments visuels, mise en page, champs vides) et qu'une extraction texte raterait,
- "points_attention_client": les points qu'un client non-juriste doit absolument comprendre avant de signer.
JSON uniquement."""


def main() -> int:
    argv = list(sys.argv[1:])
    model = "glm-5.3-flash"
    if "--model" in argv:
        i = argv.index("--model")
        model = argv[i + 1]
        del argv[i:i + 2]
    if len(argv) != 2:
        print(__doc__)
        return 2
    pages_dir, out_path = Path(argv[0]), Path(argv[1])
    images = sorted(pages_dir.glob("*.png"))
    if not images:
        print(f"no .png pages in {pages_dir}")
        return 1

    client = OpenAI(base_url=f"{LLM_HOST}/v1", api_key=LLM_API_KEY)

    def _extract_json(text: str):
        """Best-effort JSON recovery: ``` fences, leading prose, thinking
        noise around the object. None when nothing parses."""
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

    def one_page(n_path):
        n, path = n_path
        t0 = time.time()
        content = ""
        # Two attempts: thinking models occasionally burn the whole budget
        # on reasoning and return an EMPTY content channel (observed on 5/7
        # pages with a 6k budget; 16k + one retry makes it robust).
        for attempt in (1, 2):
            r = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": [
                    {"type": "text",
                     "text": PAGE_PROMPT.format(n=n, total=len(images))},
                    {"type": "image_url",
                     "image_url": {"url": _encode(path)}},
                ]}],
                max_tokens=16000,
                temperature=0.1,
            )
            content = (r.choices[0].message.content or "").strip()
            parsed = _extract_json(content)
            if parsed is not None:
                parsed.setdefault("page", n)
                print(f"[vision] page {n}/{len(images)} ok in "
                      f"{time.time()-t0:.0f}s (attempt {attempt}, "
                      f"{len(content)} chars)")
                return parsed
        print(f"[vision] page {n}/{len(images)} FAILED after 2 attempts "
              f"({len(content)} chars)")
        return {"page": n, "parse_error": True, "raw": content[:4000]}

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        page_analyses = list(ex.map(one_page, enumerate(images, 1)))

    print(f"[vision] synthesis over {len(page_analyses)} pages…")
    synthesis = None
    for _attempt in (1, 2):
        synth = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": SYNTH_PROMPT.format(
                pages=json.dumps(page_analyses, ensure_ascii=False))}],
            max_tokens=16000,
            temperature=0.1,
        )
        synthesis = _extract_json(
            (synth.choices[0].message.content or "").strip())
        if synthesis is not None:
            break
    if synthesis is None:
        synthesis = {"parse_error": True, "raw": ""}

    out = {"model": model, "endpoint": LLM_HOST, "pages": page_analyses,
           "synthesis": synthesis, "seconds": round(time.time() - t0, 1)}
    Path(out_path).write_text(json.dumps(out, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    print(f"[vision] done in {out['seconds']}s -> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())