#!/usr/bin/env python3
"""
Density measurement run — sends the 10× fixture through the chunked path on
the cloud model (deepseek-v4-flash:0731-cloud) and captures raw API stats.

What it measures (all at the API-call layer, BEFORE the retry handler):
  1. Per-chunk: prompt_tokens, completion_tokens, finish_reason (first attempt).
  2. Ceiling probe: one call with max_tokens=16000 demanding exhaustive output.
  3. Real chars/token: compare estimate_tokens(chunk) vs usage.prompt_tokens.

This is PROXY data (deepseek-flash, NOT mistral). Mistral's density will differ.
The mistral numbers arrive via production instrumentation, not this run.
"""
import os, sys, json, time, statistics
sys.path.insert(0, str(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from phase1_pipeline import (
    chunk_document, estimate_tokens, build_corpus, retrieve,
    CHUNK_TOKENS, MODEL, OLLAMA_HOST, LLM_HOST, LLM_API_KEY, _llm_model,
    LEGAL_DESIGN_CONTRACT_CHUNK_PROMPT, detect_language, _LANG_DIRECTIVE,
    extract_global_context, CHUNK_SIMPLIFY_PROMPT,
)
from openai import OpenAI

# Raw OpenAI client (not instructor) — captures usage + finish_reason directly.
# Follows the generation endpoint config (local daemon, or remote ollama.com
# key via LDA_LLM_HOST/LDA_API_KEY) so density is measured on the model that
# actually generates.
_client = OpenAI(base_url=f"{LLM_HOST}/v1", api_key=LLM_API_KEY)

def measure():
    text = open("tests/fixtures/mock_contrat_cession.txt").read() * 10
    in_tokens = estimate_tokens(text)
    print(f"document: {len(text):,} chars, ~{in_tokens:,} tokens (estimate)")
    print(f"model: {_llm_model()}  chunk_tokens: {CHUNK_TOKENS}")
    print()

    # Chunk the document.
    chunks = chunk_document(text, max_tokens=CHUNK_TOKENS)
    print(f"chunks: {len(chunks)}")
    print()

    # Build global glossary (same as pipeline).
    glossary = extract_global_context(text)
    lang = detect_language(text[:2000])

    # Open isolated Qdrant for RAG.
    qd = build_corpus()
    from ollama import Client as OllamaClient
    ollama_emb = OllamaClient(host=OLLAMA_HOST)

    # ── Per-chunk measurement (first attempt, no retry) ──
    print("=== per-chunk stats (first attempt, raw API) ===")
    stats = []
    for i, chunk in enumerate(chunks):
        # RAG retrieve (same as pipeline).
        retrieved = retrieve(ollama_emb, qd, chunk[:1000], top_k=3)
        context = ""
        for r in retrieved:
            context += f"[{r['code']} Art. {r['article']}]\n{r['text'][:1200]}\n\n"
        if not context:
            context = "Aucun article pertinent trouvé."

        # Build prompt (same as pipeline's chunk mode).
        system = LEGAL_DESIGN_CONTRACT_CHUNK_PROMPT.replace("{context}", context)
        system = _LANG_DIRECTIVE[lang] + "\n\n" + system
        user = f"FRAGMENT A ANALYSER:\n{glossary}\n\n{chunk}"

        # Raw API call (first attempt, high max_tokens to see natural stop).
        resp = _client.chat.completions.create(
            model=_llm_model(),
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=16000,
            temperature=0.1,
        )
        u = resp.usage
        fr = resp.choices[0].finish_reason
        prompt_tok = u.prompt_tokens
        compl_tok = u.completion_tokens
        density = compl_tok / prompt_tok if prompt_tok else 0
        est_tok = estimate_tokens(chunk)
        chars_per_tok = len(chunk) / prompt_tok if prompt_tok else 0

        stats.append({
            "chunk": i + 1, "prompt_tokens": prompt_tok,
            "completion_tokens": compl_tok, "finish_reason": fr,
            "density": round(density, 4), "estimated_tokens": est_tok,
            "chars_per_token": round(chars_per_tok, 2),
        })
        flag = " ⚠ TRUNCATED" if fr == "length" else ""
        print(f"  chunk {i+1:2d}: in={prompt_tok:>6}  out={compl_tok:>5}  "
              f"density={density:.3f}  c/t={chars_per_tok:.2f}  fr={fr}{flag}")

    # ── Summary ──
    print()
    print("=== summary ===")
    outs = [s["completion_tokens"] for s in stats]
    denses = [s["density"] for s in stats]
    cpt = [s["chars_per_token"] for s in stats]
    truncs = [s for s in stats if s["finish_reason"] == "length"]
    print(f"completion_tokens: min={min(outs)} median={int(statistics.median(outs))} max={max(outs)}")
    print(f"density:          min={min(denses):.3f} median={statistics.median(denses):.3f} max={max(denses):.3f}")
    print(f"chars/token:      min={min(cpt):.2f} median={statistics.median(cpt):.2f} max={max(cpt):.2f}  (estimate used 3.5)")
    print(f"truncated chunks: {len(truncs)}/{len(stats)}")
    if truncs:
        print(f"  ⚠ truncated at: {[s['chunk'] for s in truncs]}")

    # ── Ceiling probe ──
    print()
    print("=== ceiling probe (max_tokens=16000, exhaustive output demand) ===")
    probe_prompt = (
        "Analyse CE fragment en EXHAUSTIF. Liste CHAQUE obligation, chaque "
        "délai, chaque montant, chaque condition suspensive, chaque garantie. "
        "Sois le plus détaillé possible — ne résume pas.\n\n"
        "FRAGMENT:\n" + chunks[0][:3000]
    )
    resp = _client.chat.completions.create(
        model=_llm_model(),
        messages=[{"role": "user", "content": probe_prompt}],
        max_tokens=16000,
        temperature=0.1,
    )
    u = resp.usage
    fr = resp.choices[0].finish_reason
    print(f"  prompt_tokens={u.prompt_tokens}  completion_tokens={u.completion_tokens}  finish_reason={fr}")
    if fr == "stop":
        print(f"  → model stopped NATURALLY at {u.completion_tokens} tokens")
        print(f"  → if < ~2000, the ceiling is a QUALITY limit (model can't produce more)")
        print(f"  → if > ~2000, the ceiling is a CONFIG limit (we were limiting it)")
    elif fr == "length":
        print(f"  → model hit max_tokens at {u.completion_tokens} — could produce more")

if __name__ == "__main__":
    measure()