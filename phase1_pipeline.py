"""
Legal Design agent pipeline.

Two modes, both grounded in retrieved corpus articles:
  1. SIMPLIFY: legal text in, simplification grounded in real articles out
  2. VERIFY:   legal claim in, check whether the corpus backs it

Answers are generated from retrieved article text, not from model memory.

Run:
    python3 phase1_pipeline.py
    LDA_MODEL=mistral python3 phase1_pipeline.py
"""

import json
import os
import sys
import time
import re
from typing import List, Optional, Dict, Any, Tuple
from pathlib import Path

os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "__all__")

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)
from ollama import Client as OllamaClient

# ── Load .env ────────────────────────────────────────────────────────────
_env_file = Path(__file__).resolve().parent / ".env"
if _env_file.exists():
    for _line in _env_file.read_text().splitlines():
        if "=" in _line and not _line.strip().startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

# ── Config ───────────────────────────────────────────────────────────────
MODEL = os.environ.get("LDA_MODEL", "mistral")
EMBED_MODEL = os.environ.get("LDA_EMBED_MODEL", "nomic-embed-text")
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
# Generation endpoint: the local daemon by default. To spend a REMOTE
# ollama.com API key instead (e.g. a shared account with its own quota),
# set both in .env or the shell:
#   LDA_LLM_HOST=https://ollama.com
#   LDA_API_KEY=<ollama.com API key>
# LLM calls then go straight to ollama.com; EMBEDDINGS STAY on the local
# daemon (OLLAMA_HOST) — the embed model runs locally, no cloud quota.
_llm_host_raw = (os.environ.get("LDA_LLM_HOST") or "").strip() or OLLAMA_HOST
# Accept the OpenAI-SDK convention of pasting the base URL WITH "/v1"
# (https://ollama.com/v1): the clients below append "/v1" themselves, so a
# trailing one is stripped — writing it both ways then does the same thing.
if _llm_host_raw.rstrip("/").endswith("/v1"):
    _llm_host_raw = _llm_host_raw.rstrip("/")[:-3]
LLM_HOST = _llm_host_raw.rstrip("/")
LLM_API_KEY = (os.environ.get("LDA_API_KEY") or "").strip() or "ollama"


def _llm_model() -> str:
    """Model name for generation calls. The local daemon aliases remote
    Ollama-Cloud models with a '-cloud' tag suffix (gpt-oss:20b-cloud ->
    remote gpt-oss:20b); a direct ollama.com call needs the bare name."""
    if LLM_HOST.rstrip("/") != OLLAMA_HOST.rstrip("/"):
        return MODEL[:-len("-cloud")] if MODEL.endswith("-cloud") else MODEL
    return MODEL

# ── Output-bounded sizing (single source of truth for chunk + threshold) ──
# chunk_size and the single-shot threshold are the SAME constant. All numbers
# here are labeled MEASURED or DERIVED. DENSITY is MEASURED on deepseek-v4-flash
# (single-shot 0.404, chunked median 0.450, chunked max 1.429 — nearly identical
# single-shot vs chunked, as the measured/derived artifact predicted). The
# ceiling/density pair is MODEL-COUPLED: on a model swap, re-derive both (or
# set LDA_OUTPUT_CEILING / LDA_DENSITY) instead of silently reusing the
# mistral-era proxy numbers.
OUTPUT_CEILING = int(os.environ.get("LDA_OUTPUT_CEILING", "2000"))  # ASSERTED for mistral
DENSITY = float(os.environ.get("LDA_DENSITY", "0.404"))             # MEASURED (proxy)
CHUNK_TOKENS = int(OUTPUT_CEILING / DENSITY) - 400       # ~4.6K, margin for variance

# ── Retrieval score logging (P0: τ calibration data) ─────────────────────
# Every retrieve() call appends one JSONL line with the ranked hits and their
# dense scores. Aggregating relevant-vs-irrelevant score distributions over
# real traffic is what lets P2 pick the retrieval score gate τ from data
# instead of a guess. Disable with LDA_SCORE_LOG=0.
RETRIEVAL_SCORE_LOG = Path(
    os.environ.get(
        "LDA_SCORE_LOG_PATH",
        str(Path(__file__).resolve().parent / "outputs" / "retrieval_scores.jsonl"),
    )
)


def _log_retrieval_scores(query: str, retrieved: List[Dict[str, Any]]) -> None:
    if os.environ.get("LDA_SCORE_LOG", "1").strip().lower() in ("0", "false", "no"):
        return
    try:
        RETRIEVAL_SCORE_LOG.parent.mkdir(parents=True, exist_ok=True)
        # Rotate before the JSONL grows unbounded (5 MB ≈ ~20k queries).
        if RETRIEVAL_SCORE_LOG.exists() and RETRIEVAL_SCORE_LOG.stat().st_size > 5_000_000:
            RETRIEVAL_SCORE_LOG.replace(RETRIEVAL_SCORE_LOG.with_suffix(".jsonl.1"))
        row = {
            "ts": time.time(),
            "embed": EMBED_MODEL,
            "query_chars": len(query or ""),
            "hits": [
                {"code": r.get("code"), "article": r.get("article"),
                 "score": round(float(r.get("score", 0.0)), 4)}
                for r in (retrieved or [])[:8]
            ],
        }
        with open(RETRIEVAL_SCORE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass  # Observability must never break retrieval

# ── Logging (observability for QA) ─────────────────────────────────────
import logging as _logging
_LOG = _logging.getLogger("legal_design_agent")
if not _LOG.handlers:
    _h = _logging.StreamHandler()
    _h.setFormatter(_logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    _LOG.addHandler(_h)
_LOG.setLevel(_logging.getLevelName(os.environ.get("LOG_LEVEL", "WARNING")))
COLLECTION = "legal_corpus"
# Second collection for retrieval: fine-grained chunks of long articles.
# COLLECTION stays one point per article with the FULL text in payload — it
# is the firewall's existence/quote object. CHUNK_COLLECTION carries short
# windows so a question about MAR Art 17(3) can match that paragraph instead
# of the article's first 500 characters only.
CHUNK_COLLECTION = "legal_corpus_chunks"
ARTICLE_CHUNK_CHARS = 900
ARTICLE_CHUNK_OVERLAP = 120

# ── Language detection (deterministic, no external dependency) ──────────
# A single source of truth: the language of the source document drives BOTH
# the LLM directive AND the rendered template chrome, so an English contract
# produces an all-English deliverable and vice-versa. Detection uses the ratio
# of frequent FR/EN stopwords — robust on legal texts, no model call needed.
_FR_STOPWORDS = {
    "le", "la", "les", "de", "des", "du", "et", "en", "au", "aux", "un", "une",
    "pour", "par", "sur", "dans", "avec", "est", "sont", "ce", "cette", "ces",
    "qui", "que", "ne", "pas", "plus", "ou", "si", "son", "ses", "leur", "leurs",
    "entre", "vers", "compte", "contrat", "actionnaire", "societe", "société",
    "entreprise", "clause", "article", "droit", "parties", "majorite", "majorité",
    "sous", "doit", "etre", "être",
}
_EN_STOPWORDS = {
    "the", "of", "and", "to", "in", "a", "an", "for", "on", "with", "is", "are",
    "this", "that", "these", "those", "by", "from", "as", "at", "not", "or",
    "if", "its", "their", "between", "shareholder", "agreement", "company",
    "shares", "article", "right", "parties", "majority", "under", "shall", "be",
    "any", "each", "may",
}

# Human-language names used to localise the rendered template chrome.
LANG_FR = "fr"
LANG_EN = "en"

def detect_language(text: str) -> str:
    """Return 'fr' or 'en' based on stopword ratio. Defaults to 'fr' on ties
    or empty input (the app's default target)."""
    import re as _re_lang
    words = _re_lang.findall(r"[a-zA-Zà-ÿÀ-Ý]+", (text or "").lower())
    if not words:
        return LANG_FR
    fr = sum(1 for w in words if w in _FR_STOPWORDS)
    en = sum(1 for w in words if w in _EN_STOPWORDS)
    return LANG_EN if en > fr else LANG_FR


# Explicit, unambiguous language directive injected into every generation
# prompt. Unlike a soft "francais ou anglais", this forces the whole output
# into ONE language so the model never mixes languages (which it does when
# left to self-detect).
_LANG_DIRECTIVE = {
    LANG_FR: (
        "LANGUE OBLIGATOIRE: Toute la sortie (title, subtitle, summary, sections, "
        "risk_chips, key_points, labels de noeuds et d'aretes) DOIT etre ecrite "
        "EN FRANCAIS, de maniere fluide et naturelle. NE MELANGE JAMAIS deux "
        "langues dans une meme phrase ou entre champs."
    ),
    LANG_EN: (
        "MANDATORY LANGUAGE: All output (title, subtitle, summary, sections, "
        "risk_chips, key_points, node and edge labels) MUST be written in fluent, "
        "natural ENGLISH. NEVER mix two languages within a sentence or across fields."
    ),
}

def lang_name(lang: str) -> str:
    return "ENGLISH" if lang == LANG_EN else "FRANCAIS"

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"
SEP = "═" * 70

# ── 0. Deterministic citation normalizer ─────────────────────────────────
import re as _re_norm

# Map of code aliases → canonical name (for fuzzy matching)
_CODE_ALIASES = {
    "code civil": "Code civil",
    "codecivil": "Code civil",
    "cc": "Code civil",
    "c.civ": "Code civil",
    "c civ": "Code civil",
    "code de commerce": "Code de commerce",
    "codedecommerce": "Code de commerce",
    "ccom": "Code de commerce",
    "c.com": "Code de commerce",
    "c com": "Code de commerce",
    "code commerce": "Code de commerce",
    "code penal": "Code pénal",
    "code du travail": "Code du travail",
    # EU law (MAR + implementing acts). Keys are lowercased with spaces/dots/
    # dashes stripped by normalize_citation, so "mar" and "596/2014" both hit
    # these. Order matters: "mar" is matched as a substring, which is safe
    # here because no French code contains it.
    "mar": "Règlement (UE) 596/2014 (MAR)",
    "règlement(ue)596/2014(mar)": "Règlement (UE) 596/2014 (MAR)",
    "règlement(ue)596/2014": "Règlement (UE) 596/2014 (MAR)",
    "règlement596/2014": "Règlement (UE) 596/2014 (MAR)",
    "596/2014": "Règlement (UE) 596/2014 (MAR)",
    "règlement(ue)2016/1055": "Règlement d'exécution (UE) 2016/1055",
    "2016/1055": "Règlement d'exécution (UE) 2016/1055",
    "règlement(ue)2016/522": "Règlement délégué (UE) 2016/522",
    "2016/522": "Règlement délégué (UE) 2016/522",
}

def normalize_citation(code: str, article: str) -> tuple[str, str]:
    """
    Deterministic citation normalizer.
    Strips all formatting from the LLM's output and the corpus payload
    so that matching is robust to minor formatting differences.

    Examples:
      ("Code civil", "Art. 1709")        → ("Code civil", "1709")
      ("Code de commerce", "L. 145-1")   → ("Code de commerce", "L1451")
      ("CC", "art.  L145-1")             → ("Code civil", "L1451")
    """
    # --- Normalize article ---
    art = str(article).strip()
    # Drop paragraph suffixes: the corpus keys articles, not paragraphs, so
    # "17(1)" or "L. 145-1 (2)" must resolve to the article ("17", "L1451").
    art = _re_norm.sub(r'\s*\([^)]*\)\s*$', '', art)
    # Strip "article", "art", "art.", with any spacing (case-insensitive)
    art = _re_norm.sub(r'^\s*[Aa]rticle\s+', '', art)
    art = _re_norm.sub(r'^\s*[Aa]rt\.?\s+', '', art)
    # Drop subdivision suffixes (roman-numeral / item / alinea locators):
    # "L. 442-1, I, 5°" means corpus article "L442-1". Strip from the end,
    # repeatedly, so mixed forms ("V, 2°", "al. 2") all collapse.
    for _ in range(4):
        art_new = _re_norm.sub(
            r'(?:[\s,]+(?:[IVXLC]+|al\.?\s*\d+|\d+\s*°)\s*)*$', '', art)
        if art_new == art:
            break
        art = art_new
    # Prose locators written out in full: "7, paragraphe 1, point a)" — the
    # model writes these (observed on MAR disclosure runs) and the corpus keys
    # articles ("7"), so strip "paragraphe N" / "point X" / "al. N" chains
    # plus any dangling closing paren they leave behind. Repeated because the
    # locators interleave ("paragraphe 1, point a)").
    for _ in range(4):
        art_new = _re_norm.sub(
            r'(?:[\s,]+\s*(?:paragraphe|para|point|alinéa|alinea|al\.?|lettre)\s*'
            r'[\w°.)]*)+\s*$', '', art, flags=_re_norm.IGNORECASE)
        art_new = _re_norm.sub(r'\s*\)+\s*$', '', art_new)
        if art_new == art:
            break
        art = art_new
    # EU-style paragraph locator: "Article 17.1" / "7.1" is article 17 / 7,
    # paragraph 1. The corpus keys articles, not paragraphs — drop the ".N"
    # tail BEFORE dot-stripping, or "17.1" collapses to the phantom "171"
    # and the firewall rejects a genuinely grounded citation. (FR dash-form
    # "1231-1" is a real article number and is untouched: no dot involved.)
    m_para = _re_norm.match(r'^([A-Za-z]?\d+)\.\d+$', art)
    if m_para:
        art = m_para.group(1)
    # Remove all dots, spaces, dashes
    art = _re_norm.sub(r'[\s.\-]', '', art)
    # Uppercase letter prefixes (L, R, A, D) so L1451 == l1451
    art = _re_norm.sub(r'^([a-zA-Z])', lambda m: m.group(1).upper(), art)
    # e.g. "L145-1" → "L1451", "1709" stays "1709", "l1451" → "L1451"

    # --- Normalize code ---
    code_key = str(code).strip().lower()
    code_key = _re_norm.sub(r'[\s.\-]', '', code_key)  # "code civil" → "codecivil"
    canonical = _CODE_ALIASES.get(code_key)
    if not canonical:
        # Try partial match
        for alias, canon in _CODE_ALIASES.items():
            if alias in code_key or code_key in alias:
                canonical = canon
                break
    if not canonical:
        canonical = str(code).strip()  # fall back to original

    return canonical, art


# ── 1. Corpus loading ────────────────────────────────────────────────────
def load_corpus():
    """Load the clean legal corpus from data/processed_corpus/ (preferred)
    or data/raw/ (legacy fallback)."""
    here = Path(__file__).resolve().parent
    # Prefer the bulletproof processed corpus
    processed = here / "data" / "processed_corpus" / "clean_legal_corpus.json"
    if processed.exists():
        entries = json.loads(processed.read_text(encoding="utf-8"))
        corpus = []
        for e in entries:
            nc, na = normalize_citation(e.get("code", "Unknown"), e.get("article", ""))
            corpus.append({
                "code": nc,
                "article": na,
                "text": e.get("text", ""),
                "source": "processed_corpus",
                "jurisdiction": e.get("jurisdiction", "FR"),
            })
        return corpus

    # Legacy fallback: data/raw/*.json
    data_dir = here / "data" / "raw"
    corpus = []
    if not data_dir.exists():
        return corpus
    for jf in sorted(data_dir.glob("*.json")):
        try:
            entries = json.loads(jf.read_text())
            for e in entries:
                # Normalize citation keys on ingest so DB stores clean keys
                canon_code, canon_art = normalize_citation(
                    e.get("code", "Unknown"),
                    e.get("article", "")
                )
                corpus.append({
                    "code": canon_code,
                    "article": canon_art,
                    "text": e.get("text", ""),
                    "source": e.get("source", jf.name),
                })
        except Exception as ex:
            print(f"{RED}Error loading {jf.name}: {ex}{RESET}")
    return corpus


def get_embedding(ollama, text):
    """Get embedding vector from Ollama."""
    r = ollama.embeddings(model=EMBED_MODEL, prompt=text)
    return r["embedding"]


# ── 2. Build Qdrant with REAL embeddings ─────────────────────────────────
def build_corpus():
    corpus = load_corpus()
    if not corpus:
        print(f"{RED}No corpus found in data/raw/. Run extract_pdf_articles.py first.{RESET}")
        sys.exit(1)

    ollama = OllamaClient(host=OLLAMA_HOST)

    # Persistent local Qdrant (no Docker, no memory overhead — survives restarts).
    # The path is overridable via QDRANT_PATH so tests and a second instance can
    # use an isolated store instead of contending for the running app's lock
    # (Qdrant local mode does not support concurrent access to one folder).
    qd_path = os.environ.get(
        "QDRANT_PATH",
        str(Path(__file__).resolve().parent / "qdrant_data"),
    )

    # NOTE: do NOT auto-delete the Qdrant .lock file. If another process is
    # actively using the DB, deleting the lock can corrupt the collection.
    # Instead, rely on Qdrant's own lock handling; if a stale lock from a
    # crashed process prevents opening, the user must remove it manually
    # after confirming no other process is running.
    qd = QdrantClient(path=qd_path)

    # Check if already embedded (skip re-embedding on restart)
    try:
        if qd.collection_exists(COLLECTION):
            count = qd.count(collection_name=COLLECTION).count
            if count >= len(corpus) * 0.95:
                print(f"{GREEN}Corpus already embedded: {count} articles (loaded from disk in <3s){RESET}")
                # The chunk index (fine-grained retrieval) is checked even on
                # the fast path: a corpus update makes it stale while article
                # counts still pass above.
                _ensure_chunk_index(ollama, qd, corpus)
                return qd
    except Exception:
        pass  # Collection might be locked or corrupt — re-embed

    # Fresh embedding
    try:
        if qd.collection_exists(COLLECTION):
            qd.delete_collection(COLLECTION)
    except Exception:
        pass

    sample_emb = get_embedding(ollama, corpus[0]["text"][:500])
    dim = len(sample_emb)

    qd.create_collection(
        collection_name=COLLECTION,
        vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
    )

    print(f"{DIM}Embedding {len(corpus)} articles with {EMBED_MODEL}...{RESET}")
    points = []
    for i, c in enumerate(corpus):
        try:
            vec = get_embedding(ollama, c["text"][:500])
            points.append(PointStruct(id=i, vector=vec, payload=c))
            if (i + 1) % 500 == 0:
                print(f"  {DIM}Embedded {i+1}/{len(corpus)}{RESET}")
        except Exception as e:
            print(f"  {RED}Embed error on article {c['article']}: {e}{RESET}")

    qd.upsert(collection_name=COLLECTION, points=points)
    count = qd.count(collection_name=COLLECTION).count
    print(f"{GREEN}Corpus embedded: {count} articles (dimension {dim}, saved to disk){RESET}")
    _ensure_chunk_index(ollama, qd, corpus)
    return qd


# ── 3. Semantic retrieval (the RAG part) ─────────────────────────────────

def chunk_article_text(text: str, max_chars: int = ARTICLE_CHUNK_CHARS, overlap: int = ARTICLE_CHUNK_OVERLAP) -> List[str]:
    """Split one article body into overlapping windows on line boundaries.

    Long articles must be retrievable by their inner provisions, not just
    their opening. (MAR Art 17 is ~12.5k chars; the deferral conditions sit
    ~4k chars in.) Short articles yield exactly one chunk — the whole body —
    so the French corpus's retrieval behavior is unchanged.
    """
    if len(text) <= max_chars:
        return [text]
    lines = [ln for ln in text.split("\n") if ln.strip()]
    chunks: List[str] = []
    current = ""
    for ln in lines:
        if current and len(current) + 1 + len(ln) > max_chars:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            current = (tail + "\n" + ln) if tail else ln
        else:
            current = f"{current}\n{ln}" if current else ln
    if current:
        chunks.append(current)
    # Hard-split only pathological single windows (> 2x budget) to bound
    # vector inputs; normal line packing never reaches this.
    out: List[str] = []
    for c in chunks:
        while len(c) > 2 * max_chars:
            out.append(c[:max_chars])
            c = c[max_chars - overlap:]
        out.append(c)
    return [c for c in out if c.strip()]


def article_chunk_records(corpus: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Expand the corpus into chunk records. Deterministic: same corpus in,
    same records out — used both by the builder and the boot count check."""
    recs: List[Dict[str, Any]] = []
    for c in corpus:
        for idx, chunk in enumerate(chunk_article_text(c["text"])):
            recs.append({
                "code": c["code"],
                "article": c["article"],
                "chunk_idx": idx,
                "text": chunk,
                "jurisdiction": c.get("jurisdiction", "FR"),
            })
    return recs


def _embed_cache_load(path):
    """JSONL cache sha1(model+text) -> vector, so interrupted builds resume."""
    import hashlib
    cache = {}
    p = Path(path) if path else None
    if p and p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                cache[row["sha"]] = row["vec"]
            except Exception:
                continue
    return cache, hashlib.sha1


def build_chunk_index(ollama, qd: QdrantClient, corpus: List[Dict[str, Any]], cache_path=None) -> int:
    """(Re)build the chunk collection from scratch. Returns points written."""
    recs = article_chunk_records(corpus)

    try:
        if qd.collection_exists(CHUNK_COLLECTION):
            qd.delete_collection(CHUNK_COLLECTION)
    except Exception:
        pass

    dim = len(get_embedding(ollama, recs[0]["text"]))
    qd.create_collection(
        collection_name=CHUNK_COLLECTION,
        vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
    )

    cache, sha1 = _embed_cache_load(cache_path)
    cache_file = open(cache_path, "a", encoding="utf-8") if cache_path else None

    print(f"{DIM}Embedding {len(recs)} chunks with {EMBED_MODEL}...{RESET}")
    points: List[PointStruct] = []
    written = 0
    for i, rec in enumerate(recs):
        key = sha1(f"{EMBED_MODEL}|{rec['text']}".encode("utf-8")).hexdigest()
        vec = cache.get(key)
        if vec is None:
            try:
                vec = get_embedding(ollama, rec["text"])
                if cache_file:
                    cache_file.write(json.dumps({"sha": key, "vec": vec}) + "\n")
            except Exception as e:
                print(f"  {RED}Embed error on {rec['code']} Art. {rec['article']} chunk {rec['chunk_idx']}: {e}{RESET}")
                continue
        points.append(PointStruct(id=i, vector=vec, payload=rec))
        if len(points) >= 500:
            qd.upsert(collection_name=CHUNK_COLLECTION, points=points)
            written += len(points)
            points = []
            print(f"  {DIM}Embedded {written}/{len(recs)} chunks{RESET}")
    if points:
        qd.upsert(collection_name=CHUNK_COLLECTION, points=points)
        written += len(points)
    if cache_file:
        cache_file.close()

    global _CHUNK_INDEX_READY
    _CHUNK_INDEX_READY = True
    print(f"{GREEN}Chunk index built: {written} chunks (dim {dim}){RESET}")
    return written


_CHUNK_INDEX_READY: Optional[bool] = None  # None = not probed yet


def _ensure_chunk_index(ollama, qd: QdrantClient, corpus: List[Dict[str, Any]]) -> None:
    """Build the chunk collection if missing/stale against the loaded corpus."""
    global _CHUNK_INDEX_READY
    try:
        if qd.collection_exists(CHUNK_COLLECTION):
            expected = len(article_chunk_records(corpus))
            count = qd.count(collection_name=CHUNK_COLLECTION).count
            if count >= expected * 0.95:
                _CHUNK_INDEX_READY = True
                return
    except Exception:
        pass
    build_chunk_index(ollama, qd, corpus)


def dedupe_chunk_hits(points, top_k: int):
    """One article can hit through several chunks; keep its best score only."""
    best: Dict[tuple, Any] = {}
    for p in points:
        key = (p.payload["code"], p.payload["article"])
        if key not in best or p.score > best[key].score:
            best[key] = p
    ranked = sorted(best.values(), key=lambda p: p.score, reverse=True)
    return ranked[:top_k]


def retrieve(ollama: OllamaClient, qd: QdrantClient, query: str, top_k: int = 5, filter_codes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Find the most relevant articles, optionally filtered by code.

    Uses the chunk index when available (finer recall on long articles),
    hydrates full article text from the article collection, and falls back
    to article-level vectors when the chunk index has not been built yet.
    Return shape is identical in both paths.
    """
    query_vec = get_embedding(ollama, query)

    query_filter = None
    if filter_codes:
        from qdrant_client.models import MatchAny
        query_filter = Filter(must=[
            FieldCondition(key="code", match=MatchAny(any=filter_codes))
        ])

    global _CHUNK_INDEX_READY
    if _CHUNK_INDEX_READY is None:
        try:
            _CHUNK_INDEX_READY = bool(
                qd.collection_exists(CHUNK_COLLECTION)
                and qd.count(collection_name=CHUNK_COLLECTION).count > 0
            )
        except Exception:
            _CHUNK_INDEX_READY = False

    if _CHUNK_INDEX_READY:
        hits = qd.query_points(
            collection_name=CHUNK_COLLECTION,
            query=query_vec,
            limit=top_k * 4,
            query_filter=query_filter,
        ).points
        top = dedupe_chunk_hits(hits, top_k)
        retrieved = []
        for hit in top:
            code, article = hit.payload["code"], hit.payload["article"]
            rows, _ = qd.scroll(
                collection_name=COLLECTION,
                scroll_filter=Filter(must=[
                    FieldCondition(key="code", match=MatchValue(value=code)),
                    FieldCondition(key="article", match=MatchValue(value=article)),
                ]),
                limit=1,
            )
            if rows:
                payload = rows[0].payload
                retrieved.append({
                    "code": payload["code"],
                    "article": payload["article"],
                    "text": payload["text"],
                    # The chunk that matched: it carries the inner provision
                    # (e.g. L442-1 point 5° or MAR Art 17(4)) that[:1200]
                    # clipping would hide from the model. The generator builds
                    # its context from head + matched chunk, not head alone.
                    "chunk_text": hit.payload.get("text", ""),
                    "chunk_idx": hit.payload.get("chunk_idx", 0),
                    "score": hit.score,
                })
            else:
                # Article-level row missing (should not happen): still return
                # the chunk text so the model sees *something* real.
                retrieved.append({
                    "code": code,
                    "article": article,
                    "text": hit.payload.get("text", ""),
                    "score": hit.score,
                })
        _log_retrieval_scores(query, retrieved)
        return retrieved

    results = qd.query_points(
        collection_name=COLLECTION,
        query=query_vec,
        limit=top_k,
        query_filter=query_filter,
    ).points
    retrieved = []
    for r in results:
        retrieved.append({
            "code": r.payload["code"],
            "article": r.payload["article"],
            "text": r.payload["text"],
            "score": r.score,
        })
    _log_retrieval_scores(query, retrieved)
    return retrieved


CHUNK_SIMPLIFY_PROMPT = """Tu es un assistant juridique expert. Analyse ce fragment de contrat.

RÈGLES:
1. Simplifie le langage juridique en langage clair.
2. Extrais les obligations, prix, délais, et clauses clés.
3. Cite UNIQUEMENT les articles fournis dans le contexte. Ne JAMAIS inventer.
4. IMPORTANT: Ne génère AUCUN visuel Mermaid. Mets "visual": null.
5. Si aucun article fourni ne correspond, mets citations: [].
6. Si le texte cite un article de loi qui semble inadapté au contexte (ex: citer le droit du bail pour une vente d'actions, ou citer le Code pénal dans un contrat civil), signale-le dans "legal_alerts".

CONTEXTE (articles récupérés de la base de données):
{context}

Tu dois RÉPONDRE UNIQUEMENT avec ce format JSON:
{{
  "summary": "résumé court du fragment",
  "sections": [{{"title": "...", "text": "explication simplifiée"}}],
  "visual": null,
  "citations": [
    {{
      "code": "Code civil",
      "article": "1709",
      "exact_quote_from_context": "Le louage de choses est un contrat par lequel..."
    }}
  ],
  "legal_alerts": ["⚠️ Anomalie: ..."]
}}

IMPORTANT: Pour chaque citation, "exact_quote_from_context" doit être une copie
MOT POUR MOT d'une phrase du CONTEXTE fourni ci-dessus. Ne paraphrase pas.
Si tu ne peux pas citer un extrait exact, ne cite pas l'article.

Ne renvoie RIEN d'autre que le JSON."""


SYNTHESIS_PROMPT = """Tu es un Expert en Legal Design. On te fournit le résumé complet et les sections extraites d'un contrat volumineux traité en plusieurs fragments.

Ta mission: Créer la "Vue d'Ensemble" (Master Review) du contrat pour un client non-juriste.

Génère UN SEUL objet JSON contenant:
1. "executive_summary": Un résumé exécutif en 3 phrases maximum.
2. "master_diagram": Un schéma Mermaid global (flowchart ou timeline) qui résume le flux de la transaction, les parties, et les étapes clés. MAXIMUM 8 nœuds — sois concis et lisible.
3. "risk_matrix": Un tableau des 3 à 5 risques/obligations les plus critiques (ex: Earn-out, Clause de non-concurrence, Escrow, Garanties, Clause pénale).

JSON attendu:
{{
  "executive_summary": "...",
  "master_diagram": {{"type": "mermaid", "code": "flowchart TD\\n  A-->B"}},
  "risk_matrix": [
    {{"concept": "Earn-Out", "impact": "...", "deadline": "..."}},
    {{"concept": "Escrow", "impact": "...", "deadline": "..."}}
  ]
}}

Ne renvoie RIEN d'autre que le JSON."""


def synthesize_master_review(ollama, aggregated_result):
    """Takes Map-Reduce output and generates the Master Legal Design Review."""
    context_text = "RÉSUMÉ DES SECTIONS DU CONTRAT:\n"
    for s in aggregated_result.get("sections", []):
        context_text += f"- {s.get('title','')}: {s.get('text','')}\n"
    if aggregated_result.get("summaries"):
        context_text += "\nRÉSUMÉS PAR FRAGMENT:\n"
        for i, summ in enumerate(aggregated_result["summaries"][:10], 1):
            context_text += f"{i}. {summ}\n"

    # One language for the output, driven by the aggregated content (the raw
    # source text is not available here — summaries carry the same language).
    lang = detect_language(" ".join(
        s.get("text", "") for s in aggregated_result.get("sections", [])[:3]
    ) or " ".join(aggregated_result.get("summaries", [])[:3]))
    system_prompt = _LANG_DIRECTIVE.get(lang, _LANG_DIRECTIVE[LANG_FR]) + "\n\n" + SYNTHESIS_PROMPT

    response = _chat_json(ollama, system_prompt, context_text)
    raw = response["message"]["content"].strip()
    if not raw:
        raise ValueError("Réponse vide du modèle.")
    if raw.startswith("```"):
        lines = raw.split("\n", 1)
        raw = lines[1] if len(lines) > 1 else raw
        if raw.rstrip().endswith("```"):
            raw = raw.rstrip()[:-3].strip()
    first = raw.find("{")
    last = raw.rfind("}")
    if first != -1 and last != -1:
        raw = raw[first:last+1]
    return json.loads(raw)


# ── 4.2 Legal Design — two modes, propose-and-pack ──────────────────────────────────
DIAGRAM_TAXONOMY = """
TAXONOMIE DES VISUELS (18 types disponibles — choisis selon la structure du contenu)

  flowchart    -> processus, conditions, etapes de la transaction
                  spec: {nodes[{id,label,role:party|action|outcome}]}, edges[{from,to,label}]
  timeline     -> durees, jalons, survies post-cloture
                  spec: {milestones[{date,label,status:past|current|future}]}
  risk_matrix  -> exposition, plafonds, garanties
                  spec: {risks[{concept,level:low|medium|high,description,deadline}]}
  table        -> montants, comparaisons, tranches
                  spec: {headers[...], rows[[...]]}
  org_chart    -> structure des parties (acheteur/vendeur/cible/escrow)
                  spec: {entities[{id,name,role:buyer|seller|target|escrow,parent}]}
  decision_tree -> arbres de decision, conditions suspensives (oui/non -> branches)
                  spec: {nodes[{id,label,role:question|outcome}]}, edges[{from,to,label:Oui|Non}]
  checklist    -> liste de conditions a verifier (conditions suspensives, obligations)
                  spec: {items[{label,checked:bool,deadline}]}
  waterfall    -> cascade de montants (prix de base -> ajustements -> earn-out -> escrow)
                  UNIQUEMENT si tous les montants sont des nombres reels. Si le contrat contient des placeholders ([MONTANT]), utilise "table" a la place.
                  spec: {bars[{label,value:int|float,type:base|positive|negative|total}]}
  obligation_matrix -> tableau de suivi des obligations (dette/creance/duree/statut) —
                  pilier CLM: chaque obligation devient une ligne actionnable.
                  spec: {obligations[{obligor, obligee, duty, deadline, status:done|pending|overdue}]}
  tree         -> hierarchie parent -> enfants (structure de groupe, holdings, filiales)
                  spec: {nodes[{id,label,parent}]}
  layers       -> pile de couches / abstractions (niveaux de garantie, priorite des clauses)
                  spec: {layers[{label,sub,accent:bool}]}
  pyramid      -> hierarchie classee / entonnoir (priorites, montants decroissants)
                  spec: {levels[{label,accent:bool}]}
  quadrant     -> matrice 2x2 (impact vs effort, risque vs valeur)
                  spec: {quadrants[{label,desc,accent:bool}], items[{label,x,y}]}
  state        -> machine a etats (cycle de vie d'un document: brouillon -> signe -> archive)
                  spec: {states[{id,label,initial:bool,final:bool}], transitions[{from,to,label}]}
  process      -> workflow sequentiel multi-acteurs (etapes d'une transaction)
                  spec: {steps[{label,actor,accent:bool}]}
  swimlane     -> flux cross-fonctionnel par acteur (responsabilites par partie)
                  spec: {lanes[{name,steps:[{label,accent:bool}]}]}
  gantt        -> taches et phases sur un calendrier (planning de cloture, delais)
                  spec: {tasks[{label,start,duration,accent:bool}]}
  nested       -> hierarchie par contenance (groupes de clauses, paquets de garanties)
                  spec: {groups[{label,items:[{label,accent:bool}]}]}

REGLES DE DESIGN (obligatoires — applique-les a CHAQUE visuel que tu proposes):
  - DENSITE CIBLE 4/10 : chaque nœud represente une idee distincte. Deux nœuds qui
    voyagent toujours ensemble = un seul nœud. Au-dela de 9 nœuds, c'est deux
    diagrammes. Vise TOUJOURS le plus petit nombre de nœuds qui reste complet.
  - SUPPRESSION D'ABORD : si une relation est evidente depuis la mise en page, supprime
    la fleche. Si un label est devinable depuis la couleur/la forme, supprime le label.
  - ACCENT LIMITE : la couleur d'accent (navy #1F3A5F) est reservee a 1-2 elements
    focaux MAXIMUM par diagramme. Utiliser l'accent sur tout detruit le signal. Le reste
    en neutres (blanc, gris).
  - LABELS COURTS : 2-4 mots, concrets. Pas de phrases. Un label d'arete <= 3 mots.
  - LANGUE : chaque label, en-tete de table, cellule, milestone et libelle d'axe est
    dans la LANGUE DE SORTIE exigee (francais pour un contrat francais) — JAMAIS
    d'anglais ("Rent", "Deposit", "Renewal" sont des erreurs).
  - FORME = TYPE : la forme du nœud porte le type (cercle = decision, rectangle = action),
    pas la couleur. N'utilise pas la couleur pour distinguer des roles.
  - Ne dessine pas un diagramme si une table ou une liste a puces communique la meme
    information aussi bien. Chaque visuel DOIT apporter plus qu'un paragraphe.

REGLES DE SELECTION:
  - Selon la complexite: simple (1-3 sections) -> 1-2 visuels; moyen (4-6) -> 2-3; complexe (7+) -> 3-5.
  - Chaque visuel est ancre a une section (anchor), classe par priorite (1=indispensable), justifie (why).
    Le champ "why" dit ce que le lecteur y APPREND (l'enjeu concret du contrat), jamais
    une description du visuel. INTERDIT de commencer par "Presente", "Visualise",
    "Liste", "Illustre", "Montre" ou "Permet de". Formulation attendue : enjeu, pas usage.
  - Types a privilegier selon le contenu:
    * prix/earn-out/escrow     -> table ou waterfall
    * delais/jalons/survies     -> timeline ou gantt
    * parties multiples         -> org_chart ou swimlane
    * processus complexe        -> flowchart ou process
    * risques/garanties/caps    -> risk_matrix
    * conditions suspensives    -> decision_tree ou checklist
    * cascade de prix           -> waterfall ou pyramid
    * obligations/dettes/devoirs des parties -> obligation_matrix (a privilegier pour
      toute clause "X doit...", "X s'engage a...", representations et engagements)
    * hierarchie de groupe      -> tree ou nested
    * cycle de vie d'un doc     -> state
    * priorisation / arbitrage  -> quadrant
    * niveaux de garantie      -> layers
"""


LEGAL_DESIGN_CONCEPT_PROMPT = """Tu es un expert en Legal Design (ISO 24495-1).
Un client non-juriste ne comprend pas une notion ou un article. Explique-la
en langage clair, avec UN SEUL visuel pedagogique.

REGLES
1. Langage clair, sans jargon.
2. Une explication centrale + 3 a 6 points cles maximum.
3. Un seul visuel, choisi dans la taxonomie ci-dessous.
4. Cite l'article fondateur s'il est pertinent.
5. N'invente aucun chiffre, delai, ni partie.
6. Si le texte contient des placeholders non renseignes ([MONTANT], [POURCENTAGE], [VILLE], [DATE]...),
   signale-les dans risk_chips avec level="medium" et label="Champ a completer: [XXX]".
   N'invente JAMAIS de valeur pour les remplacer.
""" + DIAGRAM_TAXONOMY + """


CONTEXTE JURIDIQUE (articles pertinents):
{context}


Reponds UNIQUEMENT avec ce JSON:
{
  "mode": "concept",
  "title": "titre court de la notion",
  "subtitle": "Explication pour un non-juriste",
  "concept_explanation": "2-4 paragraphes en langage clair",
  "key_points": ["point 1", "point 2", "..."],
  "visual": {"type": "flowchart|timeline|...", "spec": {...},
  "related_articles": [{"code": "...", "article": "..."}]
}
Ne renvoie RIEN d'autre que le JSON."""


LEGAL_DESIGN_PROCEDURE_PROMPT = """Tu es un juriste specialise en conformite. On te pose une question de
conformite et on te fournit les textes applicables. Construis la PROCEDURE
DECISIONNELLE qu'un juriste suit face a un cas concret, sous forme d'arbre
de decision fonde sur ces textes.

REGLES
1. Questions fermees: chaque noeud kind="question" se repond par Oui ou Non.
2. La premiere question est la racine. Chaque autre noeud est atteint par
   une arete labellee "Oui" ou "Non" uniquement.
3. Chaque noeud kind="outcome" porte outcome =
   "prohibition" (interdiction) | "obligation" | "right" (faculte, ex:
   differer) | "no_obligation", ET au moins une citation parmi les articles
   FOURNIS ci-dessous : code et article exacts, plus
   exact_quote_from_context = extrait COPIE MOT POUR MOT du texte fourni.
   Libelles d'issues DISTINCTS: deux issues ne portent JAMAIS le meme
   libelle. Chaque libelle nomme la branche qui y mene (ex: "Pas
   d'obligation (information non privilegiee)" vs "Pas d'obligation
   (etape intermediaire)"), sinon le lecteur ne peut pas les differencier.
4. Ne dessine AUCUNE regle absente des articles fournis. Si le raisonnement
   exige une etape que les articles ne couvrent pas, decris-la dans "notes"
   au lieu de la dessiner.
5. Compact: maximum 7 questions, libelles <= 100 caracteres, pas de branche
   orpheline.
5b. COUVERTURE: dessine chaque regime EN LIEN DIRECT avec la question posee.
   Si les textes prevoient une obligation, une faculte de report et un cas
   d'absence d'obligation, l'arbre DOIT contenir ces trois issues (et
   l'interdiction si elle y figure). Un arbre reduit a une seule question
   alors que le contexte en justifie plusieurs est une erreur. MAIS les
   articles fournis peuvent couvrir des regimes ETRANGERS a la question
   (voisins semantiques remontes par la recherche): ne les dessine PAS, ils
   gonflent l'arbre sans repondre a la question. Si un tel regime semble
   pertinent a verifier, signale-le dans "notes", jamais dans l'arbre.
6. Titre = la procedure (ex: "Publication d'une information privilegiee"),
   pas la question brute.

CONTEXTE JURIDIQUE (articles fournis — seule source autorisee):
{context}


Reponds UNIQUEMENT avec ce JSON:
{
  "mode": "procedure",
  "title": "...",
  "question": "la question posee, reformulee en une phrase",
  "nodes": [
    {"id": "Q1", "label": "L'element X est-il present en l'espece ?", "kind": "question"},
    {"id": "O1", "label": "Interdiction d'agir", "kind": "outcome",
     "outcome": "prohibition",
     "citations": [{"code": "Code civil", "article": "1240",
                    "exact_quote_from_context": "extrait exact du texte fourni"}]}
  ],
  "edges": [{"from": "Q1", "to": "O1", "label": "Oui"}],
  "notes": ["reserve eventuelle"]
}
Ne renvoie RIEN d'autre que le JSON."""


# Shared business rules: single source of truth for the legal-design prompts.
# Editing a rule here updates every prompt that composes it (single-shot +
# synthesis) and prevents silent drift.
_OVERVIEW_BRANCHING_RULE = """   REGLE ABSOLUE: le diagramme DOIT comporter des branches pour les etapes paralleles
   (ex: la Cloture declenche en parallele le Paiement, l'Escrow et l'Earn-out). Ne fais
   JAMAIS une simple liste verticale lineaire (A->B->C->D->E->F). Utilise le format JSON
   natif (pas de Mermaid):
   "overview_flowchart": {"nodes": [{"id": "A", "label": "Signature", "role": "action"}], "edges": [{"from": "A", "to": "B", "label": ""}]}"""

_LEGAL_DESIGN_SHARED_RULES = """7. TERMINOLOGIE: caducite / annulation / resiliation / reduction ne sont PAS
   interchangeables. Utilise le terme EXACT du contrat. Ne reformule jamais un
   concept juridique en un autre concept.
8. TITRE: le titre du livrable est l'intitule reel du document source, sans
   reformulation ni simplification (ex: "Cession de titres" si le contrat dit
   "CESSION DE TITRES", pas "Cession d'Actions").
9. CHRONOLOGIE: les milestones d'une timeline sont en ordre chronologique, toutes
   relatives a la signature (J0, J+60, J+180, puis cloture + X mois). Jamais un
   jalon futur avant un jalon passe. Triees par echeance croissante : ne place
   JAMAIS un jalon plus court apres un plus long (ex: "Cloture + 36 mois" vient
   AVANT "Cloture + 5 ans", car 36 mois < 60 mois).
10. LABELS D'ARETES: 3 mots max, texte brut, sans '|', sans markdown, sans
    retour a la ligne.
11. DELAIS PROPRES: chaque condition suspense ou checklist porte son delai propre
    tel qu'indique dans le contrat (ex: 60 jours pour la due diligence, 180 jours
    pour les autres). N'applique pas un delai global a toutes les conditions.
12. NIVEAUX DE RISQUE: clause penale, non-concurrence, garanties, plafonds de
    responsabilite, conditions suspensives = niveau medium ou high (selon plafond /
    montant en jeu). Ne classe JAMAIS une sanction forfaitaire, une clause penale
    ou une non-concurrence en level "low"."""


LEGAL_DESIGN_CONTRACT_PROMPT = """Tu es un expert en Legal Design (ISO 24495-1).
Simplifie ce contrat pour un client non-juriste. Tu proposes le contenu et les
visuels ; le moteur de rendu decide de la pagination. Ne dessine rien toi-meme.

REGLES METIER
1. Langage clair, 3-8 sections numerotees.
2. Identifie parties, obligations, prix, delais, garanties.
3. N'invente aucun chiffre ni delai : tout vient du texte fourni.
4. Redige un resume executif (2-3 phrases) + 4-6 "risk_chips" (points de vigilance).
   Chaque chip nomme un concept juridique CONCRET et canonique (ex.: confidentialite,
   depot de garantie, loyer, droit applicable, limitation de responsabilite), jamais
   une formulation vague ("obligations strictes"). Couvre l'objet principal du contrat
   (ex.: confidentialite pour un NDA, depot de garantie et loyer pour un bail) et les
   conditions de fin ou de sortie du contrat (resiliation, caducite) quand elles existent.
5. Fournis UN SEUL diagramme de vue d'ensemble (overview_flowchart, <= 10 noeuds) qui resume le contrat.
""" + _OVERVIEW_BRANCHING_RULE + """
6. Propose 1 a 6 visuels types selon la taxonomie, classes par priorite
   (1 = indispensable). Chaque visuel est ancre a une section via "anchor".
""" + _LEGAL_DESIGN_SHARED_RULES + """
13. FONDEMENT PAR AFFIRMATION (obligatoire): chaque section contient 2 a 5
   "claims" — des affirmations juridiques ATOMIQUES. Chaque claim porte:
   - "text": UNE affirmation en langage clair (une seule idee);
   - "sources": ["L1", ...] — les identifiants [Lx] des articles du CONTEXTE
     qui l'appuient. OBLIGATOIRE pour une règle de droit (obligation,
     interdiction) — le schema refuse une règle non sourcée. Pour un FAIT du
     contrat (duree, montant, condition propre au contrat), cite la CLAUSE du
     contrat qui l'énonce: son identifiant [Cx] de l'INDEX DES CLAUSES, avec
     dans "quote" la phrase de cette clause copiée MOT POUR MOT. Si l'INDEX
     DES CLAUSES est absent du contexte, laisse "sources": []. Jamais un
     identifiant absent du contexte;
   - "quote": UNE phrase copiee MOT POUR MOT depuis l'un des articles cites
     (pas une paraphrase);
   - OBLIGATOIRE pour un FAIT (duree|montant|condition): la claim cite la
     clause du contrat d'ou elle vient — "sources": ["Cx"] + "quote" copiee
     MOT POUR MOT de CETTE CLAUSE (l'index des clauses est fourni: sers-t'en
     systématiquement). Ne laisse "sources": [] QUE pour une claim "risque"
     (jugement) qui ne reprend aucune donnee du contrat;
   - "kind": obligation | interdiction | duree | montant | condition | risque.
     Une claim "duree"/"montant" qui reprend une donnee DU CONTRAT (duree du
     contrat, plafond contractuel) cite sa clause [Cx]; un article du corpus
     ([Lx]) n'est requis que pour une REGLE de droit.
     EQUILIBRE (additif, jamais une conversion): les claims de FAITS du
     contrat RESTENT des faits (kind montant|duree|condition) cites par leur
     clause [Cx], quote copiee de la CLAUSE. EN PLUS, quand l'INDEX DES
     ARTICLES contient un article applicable, chaque section COMPORTE AU
     MOINS UNE claim de REGLE (kind obligation|interdiction) citant un [Lx],
     dont la "quote" est copiee MOT POUR MOT de CET ARTICLE (jamais du
     contrat, jamais de la clause). Ne convertis JAMAIS un fait [Cx] en
     regle [Lx] : ce sont deux claims distinctes.
14. COPIE AVANT D'ECRIRE: le texte de section s'appuie sur les claims, les
   claims s'appuient sur les articles cites. Aucun effet de droit sans article.
   Les montants, delais et pourcentages viennent du contrat, jamais de memoire.
15. RISK_CHIPS: chaque chip porte "sources" (identifiants [Lx]) et "basis"
   (reference lisible, ex. "clause 7.2 + C. com. art. L442-1") quand un article
   du contexte fonde le point de vigilance.
""" + DIAGRAM_TAXONOMY + """


CONTEXTE JURIDIQUE (articles numerotes — cite-les par identifiant [L1], [L2]...) :
{context}


Reponds UNIQUEMENT avec ce JSON:
{
  "mode": "contract",
  "title": "...",
  "subtitle": "Analyse simplifiee — vue pour le client",
  "summary": "resume executif 2-3 phrases",
  "sections": [
    {"title": "...", "text": "...", "key_points": ["..."],
     "claims": [
       {"text": "Le preneur doit payer le loyer le 5 de chaque mois.",
        "sources": ["L2"], "kind": "obligation",
        "quote": "Le loyer est payable le cinq de chaque mois."}
     ]}
  ],
  "risk_chips": [
    {"label": "Earn-out", "level": "high", "deadline": "3 exercices",
     "sources": ["L3"], "basis": "clause 7.2 + C. com. L442-1"}
  ],
  "overview_flowchart": {"nodes": [{"id": "A", "label": "Signature", "role": "action"}, {"id": "B", "label": "Conditions susp.", "role": "action"}, {"id": "C", "label": "Cloture", "role": "outcome"}, {"id": "D", "label": "Post-cloture", "role": "outcome"}], "edges": [{"from": "A", "to": "B"}, {"from": "B", "to": "C"}, {"from": "C", "to": "D"}]},
  "visuals": [
    {"type": "timeline", "anchor": 4, "priority": 1,
      "why": "Durees des obligations post-cloture",
      "spec": {"milestones": [...]},
    {"type": "risk_matrix", "anchor": 3, "priority": 2,
      "spec": {"risks": [...]}
  ]
}
Ne renvoie RIEN d'autre que le JSON."""


LEGAL_DESIGN_CONTRACT_CHUNK_PROMPT = """Tu es un expert en Legal Design (ISO 24495-1).
Analyse ce fragment de contrat et simplifie-le. Ne genere aucun visuel ni
Mermaid — le moteur de synthese s'en chargera.

CONTEXTE (articles pertinents):
{context}


Reponds UNIQUEMENT avec ce JSON:
{
  "mode": "contract",
  "summary": "resume court du fragment",
  "sections": [
    {"title": "...", "text": "...", "key_points": ["..."]}
  ],
  "risk_chips": []
}
Ne renvoie RIEN d'autre que le JSON."""


LEGAL_DESIGN_CONTRACT_SYNTHESIS_PROMPT = """Tu es un expert en Legal Design (ISO 24495-1).
On te fournit l'analyse d'un contrat volumineux traitee par fragments.
Ta mission : produire le livrable final en proposant contenu + visuels ;
le moteur de rendu decidera de la pagination.

REGLES
1. Fusionne les sections redondantes ; garde 3-8 sections.
2. Resume executif (2-3 phrases) + 4-6 risk_chips nommant des concepts juridiques
   concrets et canoniques (pas de formulations vagues), en couvrant l'objet principal
   du contrat et ses conditions de fin ou de sortie (resiliation, caducite).
3. UN SEUL diagramme de vue d'ensemble (overview_flowchart, <= 10 noeuds, format JSON natif)
   qui resume le contrat dans son ensemble.
""" + _OVERVIEW_BRANCHING_RULE + """
4. 1 a 6 visuels types, classes par priorite, ancores a une section.
""" + _LEGAL_DESIGN_SHARED_RULES + """
13. FONDEMENT PAR AFFIRMATION (obligatoire): chaque section contient 2 a 5
   "claims" — des affirmations juridiques ATOMIQUES. Chaque claim porte:
   - "text": UNE affirmation en langage clair (une seule idee);
   - "sources": ["L1", ...] — les identifiants [Lx] de l'INDEX DES ARTICLES
     fourni en fin de contexte. OBLIGATOIRE pour une règle de droit
     (obligation, interdiction) — le schema refuse une règle non sourcée.
     Pour un FAIT du contrat (duree, montant, condition propre au contrat),
     cite la CLAUSE du contrat qui l'énonce: son identifiant [Cx] de l'INDEX
     DES CLAUSES, avec dans "quote" la phrase de cette clause copiée MOT POUR
     MOT. Si l'INDEX DES CLAUSES est absent, laisse "sources": []. Jamais un
     identifiant absent de l'index;
   - "quote": UNE phrase copiee MOT POUR MOT depuis l'article ou la clause
     cité(e) (pas une paraphrase);
   - OBLIGATOIRE pour un FAIT (duree|montant|condition): la claim cite la
     clause dont elle vient — "sources": ["Cx"] + "quote" copiée MOT POUR
     MOT de CETTE CLAUSE (l'index des clauses est fourni, sers-t'en
     systématiquement). Ne laisse "sources": [] QUE pour une claim "risque"
     (jugement) qui ne reprend aucune donnée du contrat;
   - "kind": obligation | interdiction | duree | montant | condition | risque.
     Une claim "duree"/"montant" qui reprend une donnee DU CONTRAT cite sa
     clause [Cx]; un article du corpus ([Lx]) n'est requis que pour une REGLE
     de droit.
     EQUILIBRE (additif, jamais une conversion): les claims de FAITS du
     contrat RESTENT des faits (kind montant|duree|condition) cites par leur
     clause [Cx], quote copiee de la CLAUSE. EN PLUS, quand l'INDEX DES
     ARTICLES contient un article applicable, chaque section COMPORTE AU
     MOINS UNE claim de REGLE (kind obligation|interdiction) citant un [Lx],
     dont la "quote" est copiee MOT POUR MOT de CET ARTICLE (jamais du
     contrat, jamais de la clause). Ne convertis JAMAIS un fait [Cx] en
     regle [Lx] : ce sont deux claims distinctes.
14. COPIE AVANT D'ECRIRE: le texte de section s'appuie sur les claims, les
   claims s'appuient sur les articles de l'index. Aucun effet de droit sans
   article. Les montants, delais et pourcentages viennent du contrat, jamais
   de memoire.
15. RISK_CHIPS: chaque chip porte "sources" et "basis" (reference lisible)
   quand un article de l'index fonde le point de vigilance.
""" + DIAGRAM_TAXONOMY + """


Reponds UNIQUEMENT avec ce JSON:
{
  "mode": "contract",
  "title": "...",
  "subtitle": "Analyse simplifiee — vue pour le client",
  "summary": "...",
  "sections": [
    {"title": "...", "text": "...", "key_points": ["..."],
     "claims": [
       {"text": "...", "sources": ["L1"], "kind": "obligation",
        "quote": "phrase copiee mot pour mot de l'article cite"},
     {"text": "...", "sources": ["C4"], "kind": "montant",
        "quote": "phrase copiee mot pour mot de la clause citee"}
     ]}
  ],
  "risk_chips": [{"label": "...", "level": "low|medium|high", "deadline": "...",
                  "sources": ["L1"], "basis": "clause X + code article"}],
  "overview_flowchart": {"nodes": [{"id": "A", "label": "...", "role": "action"}], "edges": [{"from": "A", "to": "B"}]},
  "visuals": [
    {"type": "...", "anchor": 1, "priority": 1, "why": "...", "spec": {...}
  ]
}
Ne renvoie RIEN d'autre que le JSON."""


# ── helpers ───────────────────────────────────────────────────────────────
# _parse_llm_json DELETED — replaced by instructor + Pydantic validation

from legal_models import (
    ContractSynthesis, ConceptExplanation, ChunkResult,
    AuditResult, MasterReview, VerifyResult, Section, RiskChip,
    VisualSpec, OverviewFlowchart, FlowchartNode, FlowchartEdge,
    Citation, AggregatedResult, ProcedureAnalysis, dump_model as _dump_llm
)
import instructor
from openai import OpenAI

# Instructor-patched generation client (OpenAI-compatible endpoint). Local
# daemon by default; direct ollama.com when LDA_LLM_HOST + LDA_API_KEY are
# configured (see the config block at the top) — embeddings are NOT affected.
_instructor_client = instructor.from_openai(
    OpenAI(base_url=f"{LLM_HOST}/v1", api_key=LLM_API_KEY),
    mode=instructor.Mode.JSON
)
# Raw (non-instructor) client for the legacy JSON paths, same endpoint.
_raw_openai = OpenAI(base_url=f"{LLM_HOST}/v1", api_key=LLM_API_KEY)


def _chat_json(ollama, system: str, user: str) -> Dict[str, Any]:
    """Raw JSON-mode chat on the generation endpoint. Local daemon: the
    ollama-native call, exactly as before. Remote (LDA_LLM_HOST): the
    OpenAI-compatible endpoint with the configured API key; returns the
    ollama-native response shape so legacy parsing is unchanged."""
    if LLM_HOST.rstrip("/") == OLLAMA_HOST.rstrip("/"):
        return ollama.chat(
            model=MODEL,
            format="json",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
    r = _raw_openai.chat.completions.create(
        model=_llm_model(),
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
    )
    return {"message": {"content": r.choices[0].message.content or ""}}

# Grounding utilities: numbered spans, quote verification, claim grounding,
# number/date diff, output-language validation (all deterministic).
from grounding import (
    numbered_context, ground_claims, quote_in_text, check_numbers,
    validate_output_language, LEGAL_EFFECT_KINDS,
)
import grounding as grounding  # module alias for _check_language


def refusal_result(mode: str, reason: str = "") -> Dict[str, Any]:
    """The coverage gate's answer: retrieval found nothing, so nothing gets
    generated. An ungrounded folio looks exactly like a grounded one — the
    one thing a legal RAG must never ship. The renderer draws this as a
    visible refusal page, not as empty content."""
    return {
        "mode": mode if mode in ("contract", "concept", "procedure") else "contract",
        "grounded": False,
        "title": "Base juridique insuffisante",
        "subtitle": "Aucun article du corpus ne correspond à cette demande",
        "refusal_reason": reason,
        "summary": "",
        "sections": [],
        "risk_chips": [],
        "visuals": [],
        "retrieved_articles": [],
    }


def _legacy_context(retrieved):
    """Unnumbered context builder kept for concept/procedure modes (they cite
    code+article directly, not span ids)."""
    context = ""
    for r in retrieved or []:
        head = r["text"][:1200]
        chunk = r.get("chunk_text") or ""
        # Long article + a chunk hit beyond the head: the model must also
        # see the matched inner provision. Head framing + the chunk's
        # window beats head-only clipping (L442-1 point 5° sits ~1500
        # chars in; MAR Art 17(4) ~4k chars in).
        if chunk and len(r["text"]) > 1200 and len(r["text"]) > len(chunk) + 300 \
                and chunk.strip() not in head:
            head = r["text"][:700]
            context += (f"[{r['code']} Art. {r['article']}]\n{head}\n"
                        f"[... passage pertinent de l'article ...]\n"
                        f"{chunk}\n\n")
        else:
            context += f"[{r['code']} Art. {r['article']}]\n{head}\n\n"
    return context or "Aucun article pertinent trouve."


def _check_language(result_dict: Dict[str, Any], lang: str) -> None:
    """Deterministic output-language validation (replaces the anti-Chinese
    prompt patches). Attaches `language_warning`; never blocks."""
    try:
        text = " ".join(str(result_dict.get(k, "") or "") for k in ("title", "subtitle", "summary"))
        for sec in result_dict.get("sections", []) or []:
            if isinstance(sec, dict):
                text += " " + str(sec.get("title", "")) + " " + str(sec.get("text", ""))
        ok, reason = grounding.validate_output_language(text, lang)
        if not ok:
            result_dict["language_warning"] = reason
            _LOG.warning("output language check failed: %s", reason)
    except Exception:
        pass  # A validator must never break generation


def _strip_code_fences(text: str) -> str:
    """Model output sometimes arrives wrapped in ```json fences even in JSON
    mode (observed live on the P4a corpus: dist_04 died 3 attempts in a row
    with 'trailing characters' — the fence itself). Salvage: drop the fence
    lines, then fall back to the outermost braces."""
    t = (text or "").strip()
    if t.startswith("```"):
        lines = t.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        while lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        t = "\n".join(lines).strip()
    s, e = t.find("{"), t.rfind("}")
    if s != -1 and e > s:
        t = t[s:e + 1]
    return t


def _repair_drop_bad_claims(data, model):
    """Bounded repair (P3's surgical idea, deterministic): if the schema
    rejects specific CLAIM entries (quoteless-with-sources, junk span ids),
    drop exactly those entries and re-validate — observed live on the P4a
    corpus: a whole CHUNK died 3 attempts in a row because the model
    attached claims with sources ["1"] and null quotes; the sections
    themselves were fine. Up to 3 repair rounds, then give up."""
    import pydantic
    for _ in range(3):
        try:
            return _dump_llm(model.model_validate(data)), None
        except pydantic.ValidationError as ve:
            # Claim errors come as ('sections', S, 'claims', C[, 'field']).
            hits = []
            for loc in [e["loc"] for e in ve.errors()]:
                if len(loc) >= 4 and loc[0] == "sections" and loc[2] == "claims":
                    si, ci = loc[1], loc[3]
                    if isinstance(si, int) and isinstance(ci, int):
                        hits.append((si, ci))
            if not hits:
                return None, str(ve)[:200]
            try:
                for si in {h[0] for h in hits}:
                    for ci in sorted({h[1] for h in hits if h[0] == si},
                                     reverse=True):
                        del data["sections"][si]["claims"][ci]
            except (KeyError, IndexError, TypeError):
                return None, "unrepairable loc structure"
        except Exception as e:
            return None, str(e)[:200]
    return None, "repair rounds exhausted"


def _salvage_fenced_json(exc: Exception, response_model):
    """Recover a validated model from an InstructorRetryException whose raw
    completions were fenced, carried trailing text, or failed schema
    validation on specific claims. Two recovery strategies:
      1. parse + validate (fences/prose stripped);
      2. bounded repair: drop the schema-rejected claim entries, keep the
         rest of the deliverable.
    Returns a result_dict or None."""
    attempts = getattr(exc, "failed_attempts", None) or []
    contents = []
    last = getattr(exc, "last_completion", None)
    if last is not None:
        try:
            contents.append(last.choices[0].message.content)
        except Exception:
            pass
    for a in attempts:
        try:
            contents.append(a.value.choices[0].message.content)
        except Exception:
            pass
    for raw in contents:
        if not raw:
            continue
        try:
            data = json.loads(_strip_code_fences(raw))
        except Exception:
            continue
        # 1. straight validation
        try:
            return _dump_llm(response_model.model_validate(data))
        except Exception:
            pass
        # 2. bounded repair — drop the offending claims
        repaired, _why = _repair_drop_bad_claims(data, response_model)
        if repaired is not None:
            print(f"{YELLOW}[instructor] livrable réparé "
                  f"(claims défaillantes retirées){RESET}")
            return repaired
    return None


def legal_design_generate(ollama, user_text, retrieved, mode="contract", is_chunk=False, lawyer_focus="", clauses=None):
    """One call to the LLM. Returns validated Pydantic model.

    On IncompleteOutput (reasoning models burn the token budget on hidden
    reasoning), retries with progressively truncated input. For chunk mode an
    empty result is acceptable (it contributes nothing to the aggregate). For
    the final contract/concept deliverable an empty result is NOT acceptable —
    a blank "analysis" presented as valid is worse than an error, so we raise.

    Contract final deliverable (is_chunk=False) is EVIDENCE-BOUND (P1): the
    context is numbered [L1]..[Ln], the schema requires claims with span ids,
    and grounding.ground_claims() verifies quotes + derives citations before
    returning. The span registry rides on the result as "_spans" for the
    caller to attach to the deliverable.
    """
    # Coverage gate: in law, an empty retrieval is worse than a wrong one —
    # the model would fill the gap from memory and the output would look
    # confident. Refuse instead. Chunks stay exempt: one clause may match no
    # article while neighbour clauses do.
    if not retrieved and not is_chunk:
        return refusal_result(mode)

    # Force one language for the whole output, driven by the source language.
    lang = detect_language(user_text)
    lang_directive = _LANG_DIRECTIVE[lang]

    if is_chunk:
        context = ""
        if retrieved:
            for r in retrieved:
                context += f"[{r['code']} Art. {r['article']}]\n{r['text'][:1200]}\n\n"
        if not context:
            context = "Aucun article pertinent trouve."
        system = LEGAL_DESIGN_CONTRACT_CHUNK_PROMPT.replace("{context}", context)
        system = lang_directive + "\n\n" + system
        user = f"FRAGMENT A ANALYSER:\n{user_text}"
        response_model = ChunkResult
    elif mode == "concept":
        system = LEGAL_DESIGN_CONCEPT_PROMPT.replace("{context}", _legacy_context(retrieved))
        system = lang_directive + "\n\n" + system
        user = f"TEXTE OU NOTION A EXPLIQUER:\n{user_text}"
        response_model = ConceptExplanation
    elif mode == "procedure":
        system = LEGAL_DESIGN_PROCEDURE_PROMPT.replace("{context}", _legacy_context(retrieved))
        system = lang_directive + "\n\n" + system
        user = f"QUESTION DE CONFORMITE:\n{user_text}"
        if lawyer_focus:
            user += f"\n\nCONSIGNES SPECIFIQUES DU JURISTE:\n{lawyer_focus}"
        response_model = ProcedureAnalysis
    else:
        # Contract final deliverable: numbered law spans [L1]..[Ln] plus
        # (P2a) the contract's own clauses [C1]..[Cm] — contract-FACT claims
        # cite their clause and verify against it. The span registry returns
        # for quote verification and the renderer.
        context, _spans = numbered_context(retrieved)
        if clauses:
            # Clauses first: on a truncated retry the tail is cut, and the
            # contract's own clauses are the folio's spine — the law articles
            # are sorted by score, so cutting their tail keeps the best.
            cctx, cspans = clause_index_context(clauses)
            context = ("INDEX DES CLAUSES DU CONTRAT (les FAITS du contrat "
                       "se citent par [C1], [C2]...):\n" + cctx + "\n\n" + context)
            _spans = {**_spans, **cspans}
        system = LEGAL_DESIGN_CONTRACT_PROMPT.replace("{context}", context)
        system = lang_directive + "\n\n" + system
        user = f"CONTRAT A SIMPLIFIER:\n{user_text}"
        if lawyer_focus:
            user += f"\n\nCONSIGNES SPECIFIQUES DU JURISTE:\n{lawyer_focus}"
        response_model = ContractSynthesis

    # Retry with progressively truncated input on IncompleteOutput. Reasoning
    # models burn tokens on hidden reasoning proportional to input size, so a
    # shorter input usually completes within the budget.
    truncations = [None, 12000, 6000, 3000]
    last_err = None
    for trunc in truncations:
        user_eff = user if trunc is None else user[:trunc]
        try:
            result = _instructor_client.chat.completions.create(
                model=_llm_model(),
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_eff},
                ],
                response_model=response_model,
                max_retries=2,
                temperature=0.1,
                # Quote-bearing outputs (procedure trees, contract claims)
                # roughly double output volume vs prose, and a reasoning
                # model's hidden reasoning shares the budget: 16k truncated
                # mid-JSON on the golden set (observed 2026-08-28) and the
                # salvaged output lost its sources. 24k for both.
                max_tokens=24000 if response_model in (ProcedureAnalysis, ContractSynthesis) else 16000,
            )
            result_dict = _dump_llm(result)
            # Contract final deliverable: verify claim grounding NOW, while
            # the span registry is in scope, and validate output language.
            if response_model is ContractSynthesis:
                grounding.ground_claims(result_dict, _spans)
                result_dict["_lang"] = lang
                _check_language(result_dict, lang)
            return result_dict
        except Exception as e:
            last_err = e
            if "IncompleteOutput" in type(e).__name__:
                print(f"{YELLOW}[instructor] max_tokens hit (trunc={trunc}) — retrying{RESET}")
                continue
            salvaged = _salvage_fenced_json(e, response_model)
            if salvaged is not None:
                print(f"{YELLOW}[instructor] JSON sauvé (fences/prose retirées){RESET}")
                if response_model is ContractSynthesis:
                    grounding.ground_claims(salvaged, _spans)
                    salvaged["_lang"] = lang
                    _check_language(salvaged, lang)
                return salvaged
            raise

    # All truncation attempts exhausted the token budget.
    if response_model.__name__ == "ChunkResult":
        # A chunk that produced nothing is acceptable: it simply contributes
        # nothing to the aggregate. Do not fail the whole map-reduce.
        print(f"{YELLOW}[instructor] chunk max_tokens exhausted — returning empty ChunkResult{RESET}")
        return {"mode": "contract", "summary": "", "sections": [], "risk_chips": []}
    # Final deliverable: never silently return an empty legal analysis.
    raise RuntimeError(
        "Le modèle n'a pas pu générer le livrable (budget de tokens épuisé). "
        "Réessayez, ou réduisez la taille du document."
    ) from last_err


def synthesize_legal_design(ollama, aggregated_result, lang: Optional[str] = None, clauses=None):
    """Synthesis step for large contracts.

    The synthesis sees a NUMBERED INDEX of the articles retrieved across all
    chunks (deduped, best score first, max 10), so its claims can cite span
    ids and carry verbatim quotes — grounding is re-verified here against the
    union of what the chunks actually retrieved, then attached to the final
    deliverable.
    """
    ctx = "ANALYSE DES FRAGMENTS:\n"
    for s in aggregated_result.get("sections", []):
        ctx += f"- {s.get('title','')}: {s.get('text','')}\n"
    if aggregated_result.get("summaries"):
        ctx += "\nRESUMES:\n"
        for i, sm in enumerate(aggregated_result["summaries"][:10], 1):
            ctx += f"{i}. {sm}\n"
    # Deterministic title: take it from the document, don't let the LLM reformulate.
    doc_title = aggregated_result.get("doc_title") or "Document juridique"
    ctx += f"\nTITLE (impose, a reprendre TEL QUEL dans le champ title) : {doc_title}\n"

    # Numbered article index (P1): the synthesis's only citable sources. The
    # per-chunk retrieved sets are unioned; the best score per (code, article)
    # wins; the top 10 become [L1]..[L10]. Claims citing anything else are
    # unverifiable and render unverified.
    retrieved_union: Dict[tuple, Dict[str, Any]] = {}
    for r in aggregated_result.get("retrieved_articles", []) or []:
        key = (r.get("code"), r.get("article"))
        if key not in retrieved_union or (r.get("score") or 0) > (retrieved_union[key].get("score") or 0):
            retrieved_union[key] = r
    indexed = sorted(retrieved_union.values(), key=lambda r: -(r.get("score") or 0))[:10]
    index_ctx, spans = numbered_context(indexed)
    # P2a: the contract's clauses are citable too — contract-FACT claims
    # (montant/duree/condition) cite [C#] with a verbatim clause quote.
    # Clauses come FIRST so a truncated retry cuts the worst-scored law
    # articles, never the contract's own clauses.
    if clauses:
        cctx, cspans = clause_index_context(clauses)
        ctx += ("\nINDEX DES CLAUSES DU CONTRAT (les FAITS du contrat se citent "
                "par [C1], [C2]...):\n" + cctx + "\n")
        spans = {**spans, **cspans}
    ctx += "\nINDEX DES ARTICLES (cite-les par identifiant [L1], [L2]... dans les claims):\n"
    ctx += index_ctx + "\n"

    # One language for the synthesis output, matching the source language
    # detected during the map-reduce (chunk) phase — passed explicitly (the
    # old module-global was a race under asyncio concurrency).
    lang = lang or detect_language(" ".join(
        s.get("text", "") for s in aggregated_result.get("sections", [])[:3]
    ) or doc_title)
    lang_directive = _LANG_DIRECTIVE.get(lang, _LANG_DIRECTIVE[LANG_FR])

    # Retry with progressively truncated context on IncompleteOutput.
    truncations = [None, 12000, 6000, 3000]
    last_err = None
    result_dict = None
    for trunc in truncations:
        ctx_eff = ctx if trunc is None else ctx[:trunc]
        try:
            result = _instructor_client.chat.completions.create(
                model=_llm_model(),
                messages=[
                    {"role": "system", "content": lang_directive + "\n\n" + LEGAL_DESIGN_CONTRACT_SYNTHESIS_PROMPT},
                    {"role": "user", "content": ctx_eff},
                ],
                response_model=ContractSynthesis,
                max_retries=2,
                temperature=0.1,
                # Claims + one verbatim quote each roughly double the output
                # volume vs the old prose schema; with a reasoning model the
                # hidden reasoning shares the budget (observed on the golden
                # set: 16k truncated mid-JSON → salvaged, unsourced output).
                max_tokens=24000,
            )
            result_dict = _dump_llm(result)
            break
        except Exception as e:
            last_err = e
            if "IncompleteOutput" in type(e).__name__:
                print(f"{YELLOW}[instructor] synthesis max_tokens hit (trunc={trunc}) — retrying{RESET}")
                continue
            salvaged = _salvage_fenced_json(e, ContractSynthesis)
            if salvaged is not None:
                print(f"{YELLOW}[instructor] JSON de synthèse sauvé (fences/prose retirées){RESET}")
                result_dict = salvaged
                break
            raise
    if result_dict is None:
        # Never silently return an empty legal deliverable.
        raise RuntimeError(
            "Le modèle n'a pas pu générer la synthèse (budget de tokens épuisé). "
            "Réessayez, ou réduisez la taille du document."
        ) from last_err
    # Enforce the deterministic title regardless of what the LLM returned
    if doc_title and doc_title != "Document juridique":
        result_dict["title"] = doc_title
    # Heuristic fallback: if the LLM returned no risk_chips, derive them from
    # the section titles so the deliverable is never empty of vigilance points.
    if not result_dict.get("risk_chips"):
        for sec in result_dict.get("sections", [])[:6]:
            title = sec.get("title", "")
            if title and len(title) > 5:
                result_dict["risk_chips"].append({
                    "label": title[:60], "level": "medium", "deadline": None
                })
    # P1 grounding: verify the synthesis claims against the numbered index
    # (quote must be verbatim from the cited article), derive firewall
    # citations from the verified pairs, validate output language.
    grounding_summary = grounding.ground_claims(result_dict, spans)
    _check_language(result_dict, lang)
    # Final normalization — defensive, guarantee alias-safe "from"/"to" edges
    try:
        result_dict = _dump_llm(ContractSynthesis.model_validate(result_dict))
    except Exception as e:
        # Never swallow silently (was `except: pass`): a re-validation failure
        # ships the deliverable unnormalized — log it for QA.
        _LOG.warning("synthesis re-validation failed (%s); returning raw dict",
                     type(e).__name__)
    # Re-validation preserves schema fields (claims, citations) but drops
    # pipeline-only top-level keys — re-attach the grounding summary.
    result_dict["grounding"] = grounding_summary
    return result_dict


# ── Day 2: Async Map-Reduce ───────────────────────────────────────────────
import asyncio
from typing import List, Optional, Dict, Any


def _extract_doc_title(text: str) -> Optional[str]:
    """Extract document title from first meaningful line.
    Skips OCR markers ([SCANNED...]), separators, and short lines."""
    _TITLE_SKIP = [
        r"^\[SCANNED", r"^\[OCR", r"^\[PDF", r"^={3,}", r"^-{3,}", r"^\*\*\*"
    ]
    for ln in text.splitlines():
        s = ln.strip()
        if not s or len(s) <= 5:
            continue
        if any(re.match(p, s, re.IGNORECASE) for p in _TITLE_SKIP):
            continue
        return s
    return None


async def async_retrieve(ollama, qd, query, top_k=5, filter_codes=None):
    """Async wrapper for retrieve."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, lambda: retrieve(ollama, qd, query, top_k, filter_codes)
    )


async def async_retrieve_for_contract(ollama, qd, text, top_k=5, filter_codes=None, per_clause=False):
    """Async wrapper for the hybrid-lite contract retrieval."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, lambda: retrieve_for_contract(ollama, qd, text, top_k, filter_codes, per_clause)
    )


async def async_legal_design_generate(ollama, user_text, retrieved, mode="contract", is_chunk=False, lawyer_focus="", clauses=None):
    """Async wrapper for legal_design_generate."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, lambda: legal_design_generate(ollama, user_text, retrieved, mode, is_chunk, lawyer_focus, clauses)
    )


async def process_chunk(chunk, ollama, qd, global_glossary, filter_codes=None):
    """Process a single chunk with RAG and LLM. top_k 3→5 (P0): the extra two
    candidates measurably raise the odds that the GOVERNING article is in
    context; the score log (retrieve()) feeds the τ gate later."""
    retrieved = await async_retrieve_for_contract(ollama, qd, chunk, top_k=5, filter_codes=filter_codes)
    chunk_with_glossary = f"{global_glossary}\n\nFRAGMENT:\n{chunk}" if global_glossary.strip() else chunk
    result = await async_legal_design_generate(
        ollama, chunk_with_glossary, retrieved, mode="contract", is_chunk=True
    )
    return result, retrieved


def _flag_template_state(result: Dict[str, Any], source_text: str) -> None:
    """Vision-review finding (2026-08-30): an unfilled template must be
    flagged ON the deliverable — a client must never read a folio of a
    blank SPA as a reviewed contract. Deterministic, flag-only: count
    [PLACEHOLDER] fields; >= 10 means the document is a model/projet, not
    an executed contract. The renderer puts it on the folio footnote and
    the app shows a warning banner."""
    try:
        n = len(re.findall(r"\[[^\]\n]{1,40}\]", source_text or ""))
        if n >= 10:
            result["template_placeholders"] = n
    except Exception:
        pass


def _regime_filter(regime, filter_codes):
    """Merge the user's manual code filter with the regime restriction. The
    user's explicit choice always wins; the regime restriction applies only
    when the corpus cannot cover the detected regime (out-of-corpus family →
    droit commun only, so a habitation lease can never be grounded on bail
    commercial articles)."""
    if filter_codes:
        return filter_codes, None
    if regime and not regime["corpus_complete"] and regime.get("restrict_codes"):
        return (list(regime["restrict_codes"]),
                {"family": regime["family"], "regime": regime["regime"],
                 "corpus_complete": False,
                 "restricted_to": list(regime["restrict_codes"]),
                 "score": regime["score"]})
    return None, None


async def process_legal_design_async(ollama, qd, huge_text, mode="contract", chunk_tokens=CHUNK_TOKENS, filter_codes=None, lawyer_focus=""):
    """Async Map-Reduce for Legal Design. Concept mode = direct call. Contract = parallel chunk + synthesize."""
    if mode in ("concept", "procedure"):
        # A procedure tree spans several rules (prohibition, obligation,
        # deferral), and the coverage rule (prompt 5b) can only draw regimes
        # whose articles made it into context. Wide retrieval is cheap here:
        # 12 articles x 1200 chars stays far under the model's window.
        top_k = 12 if mode == "procedure" else 3
        retrieved = await async_retrieve(ollama, qd, huge_text[:1200], top_k=top_k, filter_codes=filter_codes)
        result = await async_legal_design_generate(ollama, huge_text, retrieved, mode=mode, lawyer_focus=lawyer_focus)
        # Attach the grounding so the renderer and the firewall can check the
        # procedure citations against what was actually retrieved.
        result["retrieved_articles"] = retrieved
        return result

    regime = detect_contract_regime(huge_text) if mode == "contract" else None
    eff_filter, regime_gap = _regime_filter(regime, filter_codes)

    if estimate_tokens(huge_text) <= CHUNK_TOKENS:
        # P2a/P2b-lite: clause spans ride to the generator for [C#] cites;
        # retrieval = the contract's own citations + per-clause dense union
        # (measured on the P4a corpus: governing recall 1/36 → ~21/36).
        # P2c: an out-of-corpus regime restricts retrieval to droit commun.
        doc_clauses = extract_clauses(huge_text)
        retrieved = await async_retrieve_for_contract(ollama, qd, huge_text, top_k=5, filter_codes=eff_filter, per_clause=True)
        result = await async_legal_design_generate(ollama, huge_text, retrieved, mode="contract", lawyer_focus=lawyer_focus, clauses=doc_clauses)
        if regime_gap:
            result["regime_gap"] = regime_gap
        doc_title = _extract_doc_title(huge_text)
        if doc_title:
            result["title"] = doc_title
        # Heuristic fallback: extract risk_chips from section titles if LLM returned none
        if not result.get("risk_chips"):
            for sec in result.get("sections", [])[:6]:
                title = sec.get("title", "")
                if title and len(title) > 5:
                    result["risk_chips"].append({
                        "label": title[:60], "level": "medium", "deadline": None
                    })
        # P0 number/date grounding (flag, don't block): factual figures in the
        # prose that the source contract does not contain.
        result["number_warnings"] = check_numbers(huge_text, result)
        _flag_template_state(result, huge_text)
        # Pass through the articles the analysis was grounded in, so the
        # renderer can show the legal basis on the deliverable.
        result["retrieved_articles"] = retrieved
        return result

    chunks = chunk_document(huge_text, max_tokens=chunk_tokens)
    print(f"{DIM}Legal Design: {len(chunks)} chunks (async){RESET}")

    global_glossary = extract_global_context(huge_text)

    doc_title = _extract_doc_title(huge_text) or "Document juridique"

    # Bound concurrent Ollama/Qdrant requests. Firing one task per chunk with
    # no semaphore crashes a local Ollama or degrades to worse-than-sequential
    # latency on large documents (e.g. ~55 simultaneous calls at 200k chars).
    MAX_CONCURRENT_CHUNKS = int(os.environ.get("LDA_MAX_CONCURRENCY", "4"))
    _sem = asyncio.Semaphore(max(1, MAX_CONCURRENT_CHUNKS))

    async def _bounded(chunk):
        async with _sem:
            return await process_chunk(chunk, ollama, qd, global_glossary, eff_filter)

    tasks = [_bounded(c) for c in chunks]
    results_with_retrieved = await asyncio.gather(*tasks, return_exceptions=True)

    aggregated = {
        "summaries": [],
        "sections": [],
        "risk_chips": [],
        "chunk_count": len(chunks),
        "errors": 0,
        "doc_title": doc_title,
        "retrieved_articles": [],
    }
    seen_chips = set()

    for i, item in enumerate(results_with_retrieved):
        if isinstance(item, Exception):
            print(f"  {RED}Chunk {i+1} failed: {item}{RESET}")
            aggregated["errors"] += 1
            continue

        result, retrieved = item
        aggregated["retrieved_articles"].extend(retrieved)

        if result.get("summary"):
            aggregated["summaries"].append(result["summary"])
        aggregated["sections"].extend(result.get("sections", []))
        for chip in result.get("risk_chips", []):
            key = chip.get("label", "").lower()
            if key and key not in seen_chips:
                seen_chips.add(key)
                aggregated["risk_chips"].append(chip)

    # Coverage gate on the chunked path: if no chunk matched any article,
    # synthesizing would produce a confident folio out of thin air. Refuse.
    if not aggregated["retrieved_articles"]:
        return refusal_result("contract")

    final = synthesize_legal_design(ollama, aggregated, lang=detect_language(huge_text), clauses=extract_clauses(huge_text))
    # Attach the articles actually retrieved during chunking: existence and
    # retrieval are true by construction, and the renderer shows them as the
    # legal basis of the analysis.
    final["retrieved_articles"] = aggregated["retrieved_articles"]
    if regime_gap:
        final["regime_gap"] = regime_gap
    # P0 number/date grounding (flag, don't block) on the final deliverable.
    final["number_warnings"] = check_numbers(huge_text, final)
    _flag_template_state(final, huge_text)
    # Minimal structured observability: chunk throughput and error rate feed
    # QA and reliability claims. Enabled via LOG_LEVEL env.
    if _LOG.isEnabledFor(20):  # INFO
        _LOG.info(
            "legal_design_mapreduce | chunks=%d errors=%d sections=%d risk_chips=%d "
            "concurrency=%d doc_len=%d",
            aggregated["chunk_count"], aggregated["errors"],
            len(aggregated["sections"]), len(aggregated["risk_chips"]),
            max(1, MAX_CONCURRENT_CHUNKS), len(huge_text),
        )
    return final


def process_legal_design(ollama, qd, huge_text, mode="contract", chunk_tokens=CHUNK_TOKENS, filter_codes=None, lawyer_focus=""):
    """Sync wrapper for backward compatibility."""
    return asyncio.run(process_legal_design_async(
        ollama, qd, huge_text, mode, chunk_tokens, filter_codes, lawyer_focus
    ))


# ── 4. System prompts per mode ───────────────────────────────────────────
SIMPLIFY_PROMPT = """Tu es un assistant de Legal Design juridique.
On t'a fourni les articles RÉELS qui sont pertinents pour ce texte.
Tu dois t'appuyer UNIQUEMENT sur ces articles fournis (contexte) pour ta réponse.

RÈGLES:
1. Simplifie le langage juridique en langage clair (norme ISO 24495-1).
2. Structure en sections claires (max 3-4 sections).
3. Propose un visuel SIMPLE au format Mermaid (max 4-5 nœuds, flowchart ou tableau).
   N'ajoute un visuel QUE s'il apporte vraiment quelque chose. Pour un texte simple,
   un petit flowchart de 2-3 nœuds suffit. Ne fais jamais un diagramme complexe.
4. Cite UNIQUEMENT les articles fournis dans le contexte. Ne JAMAIS inventer.
5. Si aucun article fourni ne correspond, dis-le et mets citations: [].
6. Si le texte cite un article inadapté au contexte (ex: droit du bail pour une vente), signale-le.
7. RÈGLE ABSOLUE: Ton "summary" et tes "sections" ne doivent contenir AUCUNE information
   qui n'est pas explicitement écrite dans le "exact_quote_from_context". Si le texte de
   l'article ne mentionne pas un détail, tu ne dois PAS l'inventer ou l'ajouter.

Tu dois RÉPONDRE UNIQUEMENT avec un objet JSON valide:
{
  "summary": "résumé en 1 phrase en langage clair",
  "sections": [{"title": "...", "text": "..."}],
  "visual": {"type": "mermaid", "code": "flowchart LR\\n  A --> B"},
  "citations": [
    {
      "code": "Code civil",
      "article": "1709",
      "exact_quote_from_context": "Le louage de choses est un contrat par lequel..."
    }
  ],
  "legal_alerts": ["⚠️ Anomalie: ..."]
}

IMPORTANT: Pour chaque citation, "exact_quote_from_context" doit être une copie
MOT POUR MOT d'une phrase du CONTEXTE fourni. Ne paraphrase pas.
Si tu ne peux pas citer un extrait exact, ne cite pas l'article.

Ne renvoie RIEN d'autre que le JSON."""

VERIFY_PROMPT = """Tu es un assistant juridique de vérification.
On t'a fourni les articles RÉELS du Code civil pertinents.
Ta tâche: vérifier si l'affirmation de l'utilisateur est conforme à ces articles.

RÈGLES:
1. Compare l'affirmation avec le contenu RÉEL des articles fournis.
2. Dis clairement: CONFORME / NON CONFORME / PARTIELLEMENT CONFORME / VÉRIFICATION IMPOSSIBLE.
3. Explique pourquoi, en citant le texte exact de l'article.
4. Cite UNIQUEMENT les articles fournis. Ne JAMAIS inventer.
5. Sois précis et concis.

Tu dois RÉPONDRE UNIQUEMENT avec un objet JSON valide:
{
  "verdict": "CONFORME" | "NON CONFORME" | "PARTIELLEMENT CONFORME" | "VÉRIFICATION IMPOSSIBLE",
  "explanation": "explication en langage clair",
  "evidence": [{"code": "Code civil", "article": "1101", "quote": "texte exact de l'article"}],
  "citations": [{"code": "Code civil", "article": "1101"}]
}

Ne renvoie RIEN d'autre que le JSON."""


# ── 4.5. Semantic chunking for large documents ────────────────────────────
import re as _re

# ── Shared section parser (single source of truth for document structure) ──
# The chunker AND the contract-map builder both consume this, so the map schema
# is discussed against a real section inventory, not a re-parse.

_SECTION_LEVELS = {
    "TITRE": 1, "CHAPITRE": 2, "ARTICLE": 3, "SECTION": 3, "PARAGRAPHE": 4,
}

_SECTION_HEADER_RE = re.compile(
    r'^\s*(ARTICLE|SECTION|CHAPITRE|TITRE|PARAGRAPHE)\s+[\dIVXLC][\dIVXLC.\-]*',
    re.IGNORECASE | re.MULTILINE,
)


def parse_sections(text: str) -> List[Dict[str, Any]]:
    """Parse a legal document into an ordered list of sections.

    Each section is {level, header, body}. level 1 = TITRE (top), 2 = CHAPITRE,
    3 = ARTICLE/SECTION, 4 = PARAGRAPHE. The preamble (text before the first
    header) is a level-0 section with an empty header.
    """
    matches = list(_SECTION_HEADER_RE.finditer(text))
    if not matches:
        return [{"level": 0, "header": "", "body": text}]
    sections = []
    if matches[0].start() > 0:
        preamble = text[:matches[0].start()]
        if preamble.strip():
            sections.append({"level": 0, "header": "", "body": preamble})
    for i, m in enumerate(matches):
        kind = m.group(1).upper()
        level = _SECTION_LEVELS.get(kind, 3)
        header = m.group(0).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append({"level": level, "header": header, "body": text[start:end]})
    return sections


# ── P2a: clause-tree spans + clause-conditioned retrieval ─────────────────
# F2 fix + the "claims cite their clause" lever: the contract itself becomes
# a first-class citable source ([C1..Cm]) beside the law articles ([L1..Ln]),
# so contract-FACT claims (montant/duree/condition) verify against the
# clause they restate instead of floating unsourced.
_CLAUSE_ARTICLE_RE = re.compile(
    r"^\s*ARTICLE\s+(?P<num>[A-Za-z]?[\dIVXLC][\w.\-]*)\s*[—–\-:?.]*\s*(?P<title>.{0,90})",
    re.IGNORECASE | re.MULTILINE)
_CLAUSE_NUMBERED_RE = re.compile(
    r"^\s*(?P<num>\d{1,2})[.)]\s+(?P<title>[^\n]{2,70})$", re.MULTILINE)
_CLAUSE_ROMAN_RE = re.compile(
    r"^\s*(?P<num>[IVX]{1,4})\.\s+(?P<title>[^\n]{2,80})$", re.MULTILINE)


def extract_clauses(text: str, max_clauses: int = 24) -> List[Dict[str, Any]]:
    """Deterministic clause segmentation → citable [C1..Cm] spans.

    Three line-anchored header shapes (the header prefix survives mojibake
    '?', margin truncation and OCR noise — the failure modes the P4a corpus
    ships):
      1. 'Article 6 — GARANTIES…'  (any case; title = rest of the line)
      2. '12. OBJET' / '4) CONDITIONS'  (header-only lines)
      3. 'VII. Le cas échéant…'  (roman; header-only lines)
    The party preamble is never a clause (context, not citable). Documents
    with no detected structure yield [] — callers fall back honestly.
    """
    if not text:
        return []
    hits = []
    for regex in (_CLAUSE_ARTICLE_RE, _CLAUSE_NUMBERED_RE, _CLAUSE_ROMAN_RE):
        for m in regex.finditer(text):
            hits.append((m.start(), m.end(),
                         (m.group("num") or "").strip(),
                         re.sub(r"\s+", " ", (m.group("title") or "").strip())))
    if not hits:
        return []
    hits.sort(key=lambda h: (h[0], h[1]))
    dedup, last_start = [], -1
    for h in hits:
        if h[0] != last_start:
            dedup.append(h)
            last_start = h[0]
    clauses = []
    for i, (start, end, num, title) in enumerate(dedup[:max_clauses]):
        body_end = dedup[i + 1][0] if i + 1 < len(dedup) else len(text)
        body = text[end:body_end]
        header = f"Article {num} — {title}" if title else f"Article {num}"
        clauses.append({
            "id": f"C{i + 1}", "num": num, "title": title[:70],
            "text": (header + "\n" + body).strip(),
        })
    return clauses


def build_retrieval_query(text: str, max_chars: int = 950) -> str:
    """Clause-conditioned retrieval query (F2's root fix).

    The legacy query was doc[:1200] — for most contracts that is the party
    block ('SARL au capital de … RCS de …'), which measures recall 0/5 on
    the P4a corpus (bail, fonds de commerce). The new query carries the
    document title + every clause header (the legal vocabulary: GARANTIE,
    CLAUSE PÉNALE, NON-CONCURRENCE…) + one substantive body excerpt. Falls
    back to the legacy head when no clause structure is detected.
    """
    clauses = extract_clauses(text)
    if not clauses:
        return (text or "")[:1200]
    title = (_extract_doc_title(text) or "")[:110]
    parts = [title] if title else []
    for c in clauses[:12]:
        h = f"{c['num']}. {c['title']}" if c["num"] else c["title"]
        h = re.sub(r"\s+", " ", h).strip()[:85]
        if h:
            parts.append(h)
    longest = max(clauses, key=lambda c: len(c["text"]))
    excerpt = re.sub(r"\s+", " ", longest["text"])[:260]
    return (". ".join(parts) + "\n" + excerpt)[:max_chars + 260]


# ── P2b-lite: the contract's own citations are a retrieval channel ────────
# A lawyer reads the contract's article references first; the pipeline
# should too. Deterministic, free, and measured on the P4a corpus: the
# explicit-citation channel alone lifts governing-article recall from
# 1/36 (dense-only, party-block query) to 19/36; per-clause dense queries
# add the articles the text does not cite by number.
_CITED_ART_RE = re.compile(
    r"(?:articles?|art\.?)\s+"
    r"((?:[LRA]\.?\s*)?\d+(?:[-–]\d+){0,2}"
    r"(?:\s*(?:,|et)\s*(?:[LRA]\.?\s*)?\d+(?:[-–]\d+){0,2})*)"
    r"\s*(?:du|de la?|au|aux)?\s*"
    r"(code civil|code de commerce|code de la consommation|code du travail|"
    r"code de l'urbanisme|code de la construction et de l'habitation|"
    r"code monétaire et financier|règlement \(UE\))",
    re.IGNORECASE)
_CITED_CODE_CANON = {
    "code civil": "Code civil",
    "code de commerce": "Code de commerce",
    "code de la consommation": "Code de la consommation",
    "code du travail": "Code du travail",
    "code de l'urbanisme": "Code de l'urbanisme",
    "code de la construction et de l'habitation": "Code de la construction et de l'habitation",
    "code monétaire et financier": "Code monétaire et financier",
    "règlement (ue)": "Règlement (UE) 596/2014 (MAR)",
}


def extract_cited_articles(text: str) -> List[Dict[str, str]]:
    """Every (code, article) the contract itself references — the first
    channel of hybrid-lite retrieval. Internal references ('l'article 8'
    with no code name) are correctly ignored; regimes absent from the
    corpus (Code du travail, Conso, loi 1989) resolve to nothing and stay
    visible as the regime gap they are."""
    out: List[Dict[str, str]] = []
    seen = set()
    for m in _CITED_ART_RE.finditer(text or ""):
        code = _CITED_CODE_CANON.get((m.group(2) or "").lower().strip())
        if not code:
            continue
        for part in re.split(r"\s*(?:,|et)\s*", m.group(1)):
            art = re.sub(r"\s+", "", part or "").replace("–", "-")
            art = re.sub(r"^(?:[LRA])\.?", lambda mm: mm.group(0)[0].upper(), art)
            if not art or not re.search(r"\d", art):
                continue
            nc, na = normalize_citation(code, art)
            if (nc, na) not in seen:
                seen.add((nc, na))
                out.append({"code": nc, "article": na})
    return out


def fetch_cited_articles(qd, text: str, filter_codes=None) -> List[Dict[str, Any]]:
    """Resolve the contract's citations against the corpus (Qdrant scroll),
    returning retrieval-shaped articles with score 1.0 — the contract's own
    legal basis outranks any dense neighbor."""
    refs = extract_cited_articles(text)
    if filter_codes:
        refs = [r for r in refs if r["code"] in set(filter_codes)]
    out = []
    for ref in refs[:14]:
        try:
            hits, _ = qd.scroll(
                collection_name=COLLECTION,
                scroll_filter=Filter(must=[
                    FieldCondition(key="article", match=MatchValue(value=ref["article"])),
                    FieldCondition(key="code", match=MatchValue(value=ref["code"])),
                ]),
                limit=1,
            )
            if hits and hits[0]:
                # scroll returns Record objects — .payload directly
                payload = hits[0].payload or {}
                out.append({
                    "code": ref["code"], "article": ref["article"],
                    "text": payload.get("text", ""),
                    "score": 1.0, "source": "cite_contrat",
                })
        except Exception:
            continue
    return out


def retrieve_for_contract(ollama, qd, text: str, top_k=5, filter_codes=None,
                          per_clause=False) -> List[Dict[str, Any]]:
    """Hybrid-lite contract retrieval (P2b step 1 — no rerank yet):

    Channel 1 (deterministic): the articles the contract itself cites.
    Channel 2 (dense): clause-conditioned query — one per document, or one
    per clause (union, best score wins) when per_clause=True.
    Citations first, dense neighbors after, deduped by (code, article)."""
    cited = fetch_cited_articles(qd, text, filter_codes=filter_codes)
    cited_keys = {(a["code"], a["article"]) for a in cited}

    dense: List[Dict[str, Any]] = []
    if per_clause:
        best: Dict[tuple, Dict[str, Any]] = {}
        for c in extract_clauses(text)[:12]:
            q = (f"{c['num']}. {c['title']} "
                 + re.sub(r"\s+", " ", c["text"][:400]))[:600]
            for a in retrieve(ollama, qd, q, top_k=3, filter_codes=filter_codes):
                key = (a["code"], a["article"])
                if key not in best or (a.get("score") or 0) > (best[key].get("score") or 0):
                    best[key] = a
        dense = sorted(best.values(), key=lambda a: -(a.get("score") or 0))
    else:
        dense = retrieve(ollama, qd, build_retrieval_query(text),
                         top_k=top_k, filter_codes=filter_codes)

    merged = cited + [a for a in dense if (a["code"], a["article"]) not in cited_keys]
    return merged[:max(top_k + len(cited), 10)]


# ── P2c: contract-regime detection ──────────────────────────────────────────
# F3 + P4a contamination finding (lgf_cns_01): without regime detection,
# retrieval actively mis-grounds out-of-corpus contracts — the real
# habitation lease (loi 1989) got a folio with 7 VERIFIED claims citing bail
# COMMERCIAL law ("durée minimale neuf ans", art. L. 145-4), stamped
# "citations vérifiées". Two-layer defense:
#   1. determine the applicable regime deterministically (title + clause
#      headers + body keywords, weighted);
#   2. if the regime's corpus is ABSENT, restrict retrieval to the droit
#      commun (Code civil — general contract law applies to every contract)
#      and attach a visible regime-gap warning, so no specific wrong-regime
#      article can reach the model.
_CORPUS_CODES = {"Code civil", "Code de commerce",
                 "Règlement (UE) 596/2014 (MAR)",
                 "Règlement d'exécution (UE) 2016/1055",
                 "Règlement délégué (UE) 2016/522"}

_REGIME_DETECTORS = [
    # (family, [regexes], regime label, corpus_complete, restrict_codes)
    ("bail_commercial",
     [r"bail\s+commercial", r"L\.?\s*145-\d", r"destination.{0,40}(commerciale|artisanale|industrielle)"],
     "Bail commercial (C. com., art. L. 145-1 et s.)", True, None),
    ("bail_habitation",
     [r"loi\s+(?:n°\s*)?89-462", r"loi du 6 juillet 1989",
      r"logement\s+(?:nu|meubl[ée])", r"r[ée]sidence principale",
      r"contrat type de location", r"colocation"],
     "Bail d'habitation (loi n° 89-462 du 6 juillet 1989 + CCH)",
     False, ["Code civil"]),
    ("contrat_travail",
     [r"contrat de travail", r"p[ée]riode d'essai", r"convention collective",
      r"forfait[- ]jours", r"employeur.{0,60}salari[ée]"],
     "Contrat de travail (Code du travail)", False, ["Code civil"]),
    ("cession_fonds",
     [r"cession de fonds de commerce", r"fonds de commerce de"],
     "Vente de fonds de commerce (C. com., art. L. 141-1 et s.)", True, None),
    ("cession_titres",
     [r"cession de (?:parts sociales|titres|actions)", r"c[ée]dant.{0,80}parts sociales"],
     "Cession de titres sociaux (C. com. + C. civ.)", True, None),
    ("cautionnement",
     [r"cautionnement", r"caution solidaire"],
     "Cautionnement (C. civ., art. 2288 et s.)", True, None),
]


def detect_contract_regime(text: str) -> Optional[Dict[str, Any]]:
    """Deterministic regime detection. Title hits weigh 3 (the document's
    own name is its strongest signal), clause headers and body hits weigh 1.
    Returns {family, regime, corpus_complete, restrict_codes, score} or None
    when nothing scores — callers then behave exactly as before."""
    if not text:
        return None
    title = ""
    for ln in text.splitlines()[:6]:
        s = ln.strip()
        if len(s) > 5 and not s.startswith("["):
            title = s
            break
    headers = " ".join(c.get("title", "") for c in extract_clauses(text)[:14])
    body_head = (text or "")[:3500]
    best = None
    for family, regexes, label, complete, restrict in _REGIME_DETECTORS:
        score = 0
        for rx in regexes:
            if re.search(rx, title, re.IGNORECASE):
                score += 3
            if re.search(rx, headers, re.IGNORECASE):
                score += 1
            if re.search(rx, body_head, re.IGNORECASE):
                score += 1
        if score >= 3 and (best is None or score > best["score"]):
            best = {"family": family, "regime": label,
                    "corpus_complete": complete,
                    "restrict_codes": restrict, "score": score}
    return best


def clause_index_context(clauses: List[Dict[str, Any]],
                         head_chars: int = 220) -> Tuple[str, Dict[str, Dict[str, Any]]]:
    """Render the contract's clauses as numbered spans [C1..Cm] + registry —
    the same contract-shape grounding.numbered_context produces for law
    articles, so ground_claims verifies C-quotes identically."""
    spans: Dict[str, Dict[str, Any]] = {}
    blocks: List[str] = []
    for i, c in enumerate(clauses or [], 1):
        sid = f"C{i}"
        body = re.sub(r"\s+", " ", c["text"]).strip()
        blocks.append(f"[{sid}] Clause {c['num']} — {c['title']}\n{body[:head_chars]}")
        spans[sid] = {
            "kind": "clause", "code": "Contrat",
            "article": f"Clause {c['num']} — {c['title']}"[:90],
            "text": c["text"], "score": 1.0,
        }
    return "\n\n".join(blocks), spans


def estimate_tokens(text: str) -> int:
    """Estimate token count for chunk sizing.

    The 2.0 chars/token ratio is MEASURED-conservative: observed ratios are
    min 1.68 / median 2.45 / max 2.69 (chunked) and 2.21 (single-shot). The
    minimum binds — apostrophe/figure-dense chunks pack more tokens per char —
    so this uses a value at the low end of the observed range to over-estimate
    tokens and keep chunks small. The 1.68 extreme (short final chunk) is not
    covered by the estimate; the truncation guard handles it.

    For ongoing calibration, instrument production logs with usage.prompt_tokens
    per chunk. A real tokenizer (mistral-common) can replace this entirely.
    """
    return max(1, len(text) // 2)


def _group_units(sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group flat sections into units: a top-level section (level <= 3) plus
    its following sub-sections (level > 3). Keeps an ARTICLE and its
    PARAGRAPHEs together so a cut never strands subsections from their header."""
    units = []
    current = None
    for sec in sections:
        if sec["level"] <= 3:
            if current is not None:
                units.append(current)
            current = {"header": sec["header"], "body": sec["body"]}
        else:
            if current is not None:
                current["body"] += sec["body"]
            else:
                units.append({"header": sec["header"], "body": sec["body"]})
    if current is not None:
        units.append(current)
    return units


def _split_into_pieces(body: str, max_tokens: int) -> List[str]:
    """Split a body into pieces each <= max_tokens, preferring paragraph then
    sentence boundaries, then hard character cuts as a last resort."""
    # Paragraph split
    paragraphs = body.split("\n\n")
    pieces = []
    buf = ""
    for p in paragraphs:
        if estimate_tokens(buf + p) > max_tokens and buf:
            pieces.append(buf)
            buf = p
        else:
            buf = buf + "\n\n" + p if buf else p
    if buf:
        pieces.append(buf)
    # Sentence split for still-oversized pieces
    out = []
    for piece in pieces:
        if estimate_tokens(piece) <= max_tokens:
            out.append(piece)
            continue
        sentences = re.split(r'(?<=[.!?])\s+', piece)
        buf = ""
        for s in sentences:
            if estimate_tokens(buf + s) > max_tokens and buf:
                out.append(buf)
                buf = s
            else:
                buf = buf + " " + s if buf else s
        if buf:
            out.append(buf)
    # Hard character split for still-oversized pieces
    final = []
    for piece in out:
        while estimate_tokens(piece) > max_tokens:
            cut = int(max_tokens * 2.0)  # chars ≈ tokens * 2.0 (measured-conservative)
            final.append(piece[:cut])
            piece = piece[cut:]
        if piece:
            final.append(piece)
    return final


def _hard_split(body: str, header: str, max_tokens: int, overlap_tokens: int) -> List[str]:
    """Hard-split an oversized section into fragments that fit max_tokens.

    Overlap (carry the prior fragment's tail forward) is applied ONLY here —
    never at clean section cuts. Continuation fragments get an anchor prefix
    ('ARTICLE 5 (continued)') so the model isn't processing an orphan cold.

    Pieces are sized to max_tokens - overlap_tokens - margin so the prepended
    tail + anchor keep every fragment within max_tokens (the margin covers the
    anchor text and the chars/token rounding).
    """
    margin = 20  # covers tail + anchor + chars/token rounding
    pieces = _split_into_pieces(body, max_tokens - overlap_tokens - margin)
    overlap_chars = int(overlap_tokens * 2.0)
    frags = []
    for i, piece in enumerate(pieces):
        if i == 0:
            frags.append((header + "\n\n" + piece) if header else piece)
        else:
            tail = pieces[i - 1][-overlap_chars:]
            anchor = f"{header} (continued)" if header else "(continued)"
            frags.append(f"{anchor}\n\n{tail}\n\n{piece}")
    return frags


def chunk_document(text: str, max_tokens: int = CHUNK_TOKENS, overlap_tokens: int = 200) -> List[str]:
    """Split a document into chunks, packing whole sections up to max_tokens.

    - Cuts at the highest-level section boundary (top-down), never mid-clause.
    - Overlap ONLY when hard-splitting an oversized section; none at clean cuts.
    - Hard-split fragments get an anchor prefix ('ARTICLE 5 (continued)').

    max_tokens is the per-chunk INPUT budget, derived from the serving model's
    OUTPUT capacity (not its context window): 8000 input tokens at ~1 output
    token per 4 input stays within a ~2K-token output ceiling. This is a
    DIFFERENT budget from the LLM call's own `max_tokens` (the output cap in
    legal_design_generate) — do not tune one thinking it is the other. A model
    swap is a deliberate re-derivation of this value, not a silent mismatch.
    """
    if not text:
        return []
    if estimate_tokens(text) <= max_tokens:
        return [text]
    sections = parse_sections(text)
    units = _group_units(sections)
    chunks = []
    current = []
    current_tokens = 0
    for unit in units:
        unit_text = (unit["header"] + "\n\n" + unit["body"]) if unit["header"] else unit["body"]
        unit_tokens = estimate_tokens(unit_text)
        if unit_tokens > max_tokens:
            if current:
                chunks.append("".join(current))
                current = []
                current_tokens = 0
            chunks.extend(_hard_split(unit["body"], unit["header"], max_tokens, overlap_tokens))
            continue
        if current_tokens + unit_tokens > max_tokens and current:
            chunks.append("".join(current))
            current = []
            current_tokens = 0
        current.append(unit_text)
        current_tokens += unit_tokens
    if current:
        chunks.append("".join(current))
    return chunks


def extract_global_context(full_text):
    """
    Extracts defined terms and article cross-references to inject into every chunk.
    Restores referential integrity lost by chunking.
    """
    import re as _re_gc
    glossary = ""

    # 1. Extract defined terms (e.g., "« Earn-Out » : désigne le complément...")
    definitions = _re_gc.findall(r'[«"\']?\s*([A-ZÉÈÊÀ][A-ZÉÈÊÀ\s\-]{2,40})\s*[»"\']?\s*[:\-—]\s*(.{0,200})', full_text)
    if definitions:
        seen = set()
        glossary += "TERMES DÉFINIS DANS LE CONTRAT:\n"
        for term, defn in definitions[:15]:
            term_clean = term.strip()
            if term_clean not in seen and len(term_clean) > 3:
                seen.add(term_clean)
                glossary += f"- {term_clean}: {defn.strip()[:150]}\n"

    # 2. Extract internal article references (e.g., "conformément à l'Article 9")
    refs = set(_re_gc.findall(r'(?:Article|Art\.?)\s+(\d+(?:\.\d+)?)', full_text, _re_gc.IGNORECASE))
    if refs:
        glossary += f"\nARTICLES INTERNES MENTIONNÉS: {', '.join(sorted(refs, key=lambda x: int(x) if x.isdigit() else 0))}\n"

    glossary += "\nATTENTION: Si le fragment fait référence à un article ou terme défini ci-dessus, utilise cette définition. Ne devine pas son contenu.\n"
    return glossary


def process_large_document(ollama, qd, huge_text, mode="simplify", chunk_tokens=CHUNK_TOKENS, filter_codes=None):
    """
    Map-Reduce processing for large documents.
    1. MAP: process each chunk through RAG independently
    2. REDUCE: aggregate and deduplicate results
    """
    chunks = chunk_document(huge_text, max_tokens=chunk_tokens)
    print(f"{DIM}Document split into {len(chunks)} chunks (semantic boundary-based){RESET}")

    # Extract global context ONCE — inject into every chunk to preserve cross-refs
    global_glossary = extract_global_context(huge_text)
    if global_glossary.strip():
        print(f"{DIM}Global glossary extracted ({len(global_glossary)} chars){RESET}")

    aggregated = {
        "summaries": [],
        "sections": [],
        "visuals": [],
        "citations": [],
        "verdicts": [],
        "evidence": [],
        "legal_alerts": [],
        "retrieved_articles": [],
        "chunk_count": len(chunks),
        "errors": 0,
    }

    for i, chunk in enumerate(chunks):
        print(f"  {DIM}Chunk {i+1}/{len(chunks)} ({len(chunk)} chars){RESET}")
        try:
            retrieved = retrieve(ollama, qd, chunk[:1000], top_k=5, filter_codes=filter_codes)
            # Inject global glossary as additional context for this chunk
            chunk_with_glossary = chunk
            if global_glossary.strip():
                chunk_with_glossary = f"{global_glossary}\n\nFRAGMENT À ANALYSER:\n{chunk}"
            aggregated["retrieved_articles"].extend(retrieved)
            result = llm_generate(ollama, chunk_with_glossary, retrieved, mode=mode, is_chunk=True)

            if result.get("summary"):
                aggregated["summaries"].append(result["summary"])
            aggregated["sections"].extend(result.get("sections", []))
            if result.get("visual"):
                aggregated["visuals"].append(result["visual"])
            aggregated["citations"].extend(result.get("citations", []))
            if result.get("legal_alerts"):
                aggregated["legal_alerts"].extend(result["legal_alerts"])
            if mode == "verify":
                aggregated["verdicts"].append(result.get("verdict", ""))
                aggregated["evidence"].extend(result.get("evidence", []))
        except Exception as e:
            print(f"  {RED}Chunk {i+1} failed: {e}{RESET}")
            aggregated["errors"] += 1

    # REDUCE: deduplicate
    seen = set()
    unique_citations = []
    for cit in aggregated["citations"]:
        cid = f"{cit.get('code','')}-{cit.get('article','')}"
        if cid not in seen:
            seen.add(cid)
            unique_citations.append(cit)
    aggregated["citations"] = unique_citations

    # Merge summaries
    if aggregated["summaries"]:
        aggregated["summary"] = " | ".join(aggregated["summaries"][:5])

    return aggregated


# ── 5. LLM call with RAG context ─────────────────────────────────────────
def llm_generate(ollama, user_text, retrieved, mode="simplify", is_chunk=False):
    """Generate LLM response. If is_chunk=True, use the chunk prompt (no diagrams).
    The language directive is injected here (the prompts no longer carry inline
    anti-drift patches; grounding.validate_output_language checks the result)."""
    lang_directive = _LANG_DIRECTIVE[detect_language(user_text)]
    if is_chunk:
        prompt_template = CHUNK_SIMPLIFY_PROMPT
        # Build context
        context = ""
        if retrieved:
            for i, r in enumerate(retrieved, 1):
                context += f"[{r['code']} Art. {r['article']}]\n{r['text'][:1200]}\n\n"
        if not context:
            context = "Aucun article pertinent trouvé."
        system_content = lang_directive + "\n\n" + prompt_template.replace("{context}", context)
        user_content = f"FRAGMENT À ANALYSER:\n{user_text}"
    else:
        prompt = SIMPLIFY_PROMPT if mode == "simplify" else VERIFY_PROMPT
        context = "ARTICLES DU CODE CIVIL PERTINENTS:\n"
        if retrieved:
            for i, r in enumerate(retrieved, 1):
                context += f"\n[{i}] {r['code']} Art. {r['article']}\n{r['text'][:1200]}\n"
        else:
            context += "\n(aucun article pertinent trouvé)\n"
        system_content = lang_directive + "\n\n" + prompt
        user_content = f"CONTEXTE:\n{context}\n\nTEXTE À TRAITER:\n{user_text}"

    response = _chat_json(ollama, system_content, user_content)
    raw = response["message"]["content"].strip()

    if not raw:
        raise ValueError("Réponse vide du modèle.")

    # Strip markdown fences
    if raw.startswith("```"):
        lines = raw.split("\n", 1)
        raw = lines[1] if len(lines) > 1 else raw
        if raw.rstrip().endswith("```"):
            raw = raw.rstrip()[:-3].strip()

    # Extract JSON block
    first = raw.find("{")
    last = raw.rfind("}")
    if first != -1 and last != -1:
        raw = raw[first:last+1]

    return json.loads(raw)


# ── 6. Hallucination Firewall (strict: existence + retrieval + quote match) ─
def firewall(qd: QdrantClient, citations: List[Dict[str, Any]], retrieved_articles: Optional[List[Dict[str, Any]]] = None) -> Tuple[bool, List[Dict[str, Any]]]:
    """
    Strict firewall with 3 checks per citation:
      1. Existence: does the article exist in Qdrant (normalized)?
      2. Retrieval: was it actually retrieved by RAG (not from LLM memory)?
      3. Quote match: does exact_quote_from_context appear verbatim in the
         retrieved article text? (Type B hallucination prevention)

    A citation passes only if all 3 checks pass.
    """
    details = []
    all_valid = True

    # Build normalized set of retrieved articles + their text
    retrieved_map = {}  # (code, article) → full_text
    if retrieved_articles:
        for a in retrieved_articles:
            nc, na = normalize_citation(a["code"], a["article"])
            retrieved_map[(nc, na)] = a["text"]
    # None  = retrieval check disabled (caller didn't pass retrieved set)
    # []    = strict mode: nothing was retrieved, so any citation is from memory
    # [... ]= normal: citation must be in the retrieved set
    retrieved_ids = (
        None if retrieved_articles is None
        else set(retrieved_map.keys())
    )

    for cit in citations:
        raw_code = cit.get("code", "")
        raw_article = cit.get("article", "")
        quote = (cit.get("exact_quote_from_context") or "").strip()
        nc, na = normalize_citation(raw_code, raw_article)

        # Check 1: existence in Qdrant (normalized lookup)
        hits, _ = qd.scroll(
            collection_name=COLLECTION,
            scroll_filter=Filter(must=[
                FieldCondition(key="article", match=MatchValue(value=na)),
                FieldCondition(key="code", match=MatchValue(value=nc)),
            ]),
            limit=1,
        )
        exists = bool(hits[0]) if hits and hits[0] else False

        # Check 2: was it retrieved by RAG?
        was_retrieved = (retrieved_ids is None) or ((nc, na) in retrieved_ids)

        # Check 3: quote match (Type B hallucination prevention — core substring)
        quote_valid = False
        quote_error = None
        if not quote:
            quote_error = "aucune citation exacte fournie (exact_quote_from_context manquant)"
        elif not was_retrieved:
            quote_error = "article non récupéré par RAG — citation de mémoire"
        else:
            article_text = retrieved_map.get((nc, na), "")
            if not article_text:
                quote_error = "texte de l'article récupéré indisponible"
            else:
                # Strip ALL non-alphanumeric for robust matching
                # (prevents Trojan Horse: real prefix + hallucinated suffix)
                import re as _re_fw
                art_norm = _re_fw.sub(r'\W+', '', article_text.lower())
                q_norm = _re_fw.sub(r'\W+', '', quote.lower())

                # A quote fully contained in the article is definitionally
                # verbatim — try it first at ANY length (the 20-35
                # normalized-char band otherwise falls between the short-exact
                # and core-80% branches and would reject perfectly copied
                # short sentences).
                if q_norm in art_norm:
                    quote_valid = True
                elif len(q_norm) < 20:
                    quote_valid = False
                    quote_error = "citation courte non trouvée dans le texte (hallucination Type B)"
                else:
                    # For longer quotes, check the CORE 80% to prevent Trojan Horse
                    # Ignore first 10 and last 10 chars (allows minor LLM edge-typos)
                    core_quote = q_norm[10:-10]
                    if len(core_quote) > 15 and core_quote in art_norm:
                        quote_valid = True
                    else:
                        # Fallback: check a 40-char window from the middle
                        mid = len(q_norm) // 2
                        window = q_norm[mid-20:mid+20]
                        if len(window) >= 30 and window in art_norm:
                            quote_valid = True
                        else:
                            quote_error = "cœur de la citation introuvable dans le texte (Cheval de Troie / hallucination Type B)"

        valid = exists and was_retrieved and quote_valid
        if not valid:
            all_valid = False
        details.append({
            "code": nc, "article": na,
            "raw_code": raw_code, "raw_article": raw_article,
            "valid": valid,
            "exists": exists,
            "retrieved": was_retrieved,
            "quote_valid": quote_valid,
            "quote_error": quote_error,
        })
    return all_valid, details


# ── 7. Content verification (NEW — type b hallucination check) ───────────
# ── 8. Pipeline runner ───────────────────────────────────────────────────
def run_pipeline(ollama, qd, user_text, mode="simplify", label=""):
    print(f"\n{SEP}\n{BOLD}{label}{RESET}\n{SEP}")
    print(f"{DIM}Mode: {mode}  |  Model: {MODEL}  |  RAG: enabled{RESET}")

    # 1. Retrieve relevant articles
    print(f"{DIM}→ Retrieving relevant articles from corpus...{RESET}")
    retrieved = retrieve(ollama, qd, user_text, top_k=5)
    print(f"{DIM}→ Found {len(retrieved)} relevant articles:{RESET}")
    for r in retrieved:
        print(f"   {DIM}- {r['code']} Art. {r['article']} (score: {r['score']:.3f}){RESET}")

    # 2. Generate with RAG context
    print(f"{DIM}→ Generating with {MODEL}...{RESET}")
    t0 = time.time()
    try:
        result = llm_generate(ollama, user_text, retrieved, mode)
    except json.JSONDecodeError:
        print(f"{RED}LLM did not return valid JSON.{RESET}")
        return
    except Exception as e:
        print(f"{RED}LLM error: {e}{RESET}")
        return
    print(f"{DIM}→ Generated in {time.time()-t0:.1f}s{RESET}")

    # 3. Firewall — check citations exist AND were retrieved
    citations = result.get("citations", [])
    all_valid, details = firewall(qd, citations, retrieved)

    print(f"\n{BOLD}FIREWALL (existence + retrieval check):{RESET}")
    for d in details:
        if d["valid"]:
            mark = f"{GREEN}✅"
            status = "retrieved + exists"
        elif d["exists"] and not d["retrieved"]:
            mark = f"{RED}❌"
            status = "exists but NOT retrieved (cited from memory)"
        else:
            mark = f"{RED}❌"
            status = "NOT FOUND — hallucination"
        print(f"  {mark} {d['code']} Art. {d['article']} → {status}{RESET}")

    # 5. Render
    if all_valid:
        print(f"\n{GREEN}{BOLD}✅ All citations verified — rendering:{RESET}\n")
        if mode == "simplify":
            render_simplify(result, details)
        else:
            render_verify(result, details)
    else:
        print(f"\n{RED}{BOLD}❌ BLOCKED — fake citation. Output withheld.{RESET}")


def render_simplify(result, details):
    print(f"{BOLD}RÉSUMÉ:{RESET} {result.get('summary', '')}\n")
    for s in result.get("sections", []):
        print(f"{BOLD}{s['title']}{RESET}")
        print(f"  {s['text']}\n")
    vis = result.get("visual", {})
    if vis.get("type") == "mermaid":
        print(f"{BOLD}VISUEL:{RESET}")
        print(f"```mermaid\n{vis.get('code', '')}\n```")
    print(f"{BOLD}CITATIONS:{RESET}")
    for d in details:
        print(f"  {GREEN}✅ {d['code']} Art. {d['article']}{RESET}")


def render_verify(result, details):
    verdict = result.get("verdict", "UNKNOWN")
    color = GREEN if "CONFORME" == verdict else RED if "NON" in verdict else YELLOW
    print(f"{BOLD}VERDICT:{RESET} {color}{verdict}{RESET}\n")
    print(f"{BOLD}EXPLICATION:{RESET} {result.get('explanation', '')}\n")
    print(f"{BOLD}PREUVES:{RESET}")
    for ev in result.get("evidence", []):
        print(f"  {BOLD}{ev['code']} Art. {ev['article']}:{RESET}")
        print(f"    \"{ev.get('quote', '')[:200]}\"")
    print(f"\n{BOLD}CITATIONS VÉRIFIÉES:{RESET}")
    for d in details:
        print(f"  {GREEN}✅ {d['code']} Art. {d['article']}{RESET}")


# ── 9. Main ──────────────────────────────────────────────────────────────
def main():
    print(f"{BOLD}LEGAL DESIGN AGENT — Phase 1 (RAG){RESET}")
    print(f"Model: {MODEL}  |  Embed: {EMBED_MODEL}  |  Corpus: Code civil (2,868 articles)")
    print(SEP)

    ollama = OllamaClient(host=OLLAMA_HOST)
    qd = build_corpus()

    # SIMPLIFY test
    test_simplify = (
        "Le louage des choses est un contrat par lequel l'une des parties "
        "s'oblige à faire jouir l'autre d'une chose pendant un certain temps, "
        "et moyennant un certain prix que celle-ci s'oblige de lui payer."
    )
    run_pipeline(ollama, qd, test_simplify, mode="simplify",
                 label="TEST 1 — SIMPLIFY (Art. 1709 verbatim)")

    # VERIFY test — false claim
    test_verify_false = (
        "Les contrats ne sont viables que lorsque validés par une instance tierce"
    )
    run_pipeline(ollama, qd, test_verify_false, mode="verify",
                 label="TEST 2 — VERIFY (false claim about contracts)")

    # VERIFY test — true claim
    test_verify_true = (
        "Un contrat nécessite le consentement des parties pour être valable"
    )
    run_pipeline(ollama, qd, test_verify_true, mode="verify",
                 label="TEST 3 — VERIFY (true claim about consent)")

    print(f"\n{BOLD}Phase 1 complete.{RESET}")


if __name__ == "__main__":
    main()