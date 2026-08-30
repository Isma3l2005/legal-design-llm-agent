#!/usr/bin/env python3
"""Offline embedding builder for the legal corpus.

Builds both Qdrant collections without booting the app:

  - legal_corpus        one point per article, full text in payload (the
                        firewall's existence/quote object). Vector embeds the
                        first 500 chars only, exactly like build_corpus().
  - legal_corpus_chunks overlapping 900-char windows per article, so long
                        articles (MAR Art 17 is ~12.5k chars) are retrievable
                        by their inner provisions.

Both passes go through a JSONL cache (sha1 of model+text -> vector) at
data/processed_corpus/embed_cache.jsonl, so an interrupted build resumes
instead of starting over.

Usage:
    python scripts/build_embeddings.py                 # rebuild what is stale
    python scripts/build_embeddings.py --force         # rebuild both from scratch
    python scripts/build_embeddings.py --chunks-only   # chunk collection only
    python scripts/build_embeddings.py --articles-only # article collection only

Close the Streamlit app first: Qdrant local mode holds an exclusive lock on
qdrant_data/ and this script will not delete it (a live lock deleted under a
running process can corrupt the store).
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from phase1_pipeline import (
    CHUNK_COLLECTION,
    COLLECTION,
    EMBED_MODEL,
    OLLAMA_HOST,
    _embed_cache_load,
    article_chunk_records,
    build_chunk_index,
    get_embedding,
    load_corpus,
    OllamaClient,
)

CACHE_PATH = (
    Path(__file__).resolve().parent.parent
    / "data" / "processed_corpus" / "embed_cache.jsonl"
)
# Default store, overridable via QDRANT_PATH — the same convention as
# build_corpus(). Building into a shadow dir (e.g. QDRANT_PATH=qdrant_data_build)
# lets the rebuild run while the Streamlit app holds the main store's lock; swap
# the directories once the app is closed.
QDRANT_PATH = Path(
    os.environ.get(
        "QDRANT_PATH",
        str(Path(__file__).resolve().parent.parent / "qdrant_data"),
    )
)


def build_article_index(ollama, qd, corpus, cache_path) -> int:
    """(Re)build the article collection from scratch. Returns points written.

    Vectors and payloads match build_corpus() exactly (text[:500] embedded,
    full record in payload) so boot-time count checks stay compatible.
    """
    try:
        if qd.collection_exists(COLLECTION):
            qd.delete_collection(COLLECTION)
    except Exception:
        pass

    dim = len(get_embedding(ollama, corpus[0]["text"][:500]))
    qd.create_collection(
        collection_name=COLLECTION,
        vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
    )

    cache, sha1 = _embed_cache_load(cache_path)
    cache_file = open(cache_path, "a", encoding="utf-8") if cache_path else None

    print(f"Embedding {len(corpus)} articles with {EMBED_MODEL}...")
    points = []
    written = 0
    for i, c in enumerate(corpus):
        head = c["text"][:500]
        key = sha1(f"{EMBED_MODEL}|{head}".encode("utf-8")).hexdigest()
        vec = cache.get(key)
        if vec is None:
            try:
                vec = get_embedding(ollama, head)
                if cache_file:
                    cache_file.write(json.dumps({"sha": key, "vec": vec}) + "\n")
            except Exception as e:
                print(f"  Embed error on {c['code']} Art. {c['article']}: {e}")
                continue
        points.append(PointStruct(id=i, vector=vec, payload=c))
        if len(points) >= 500:
            qd.upsert(collection_name=COLLECTION, points=points)
            written += len(points)
            points = []
            print(f"  Embedded {written}/{len(corpus)} articles")
    if points:
        qd.upsert(collection_name=COLLECTION, points=points)
        written += len(points)
    if cache_file:
        cache_file.close()

    print(f"Article index built: {written} articles (dim {dim})")
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true",
                    help="rebuild both collections even if counts look current")
    ap.add_argument("--chunks-only", action="store_true",
                    help="rebuild only the chunk collection")
    ap.add_argument("--articles-only", action="store_true",
                    help="rebuild only the article collection")
    ap.add_argument("--no-cache", action="store_true",
                    help="ignore and do not write the JSONL embedding cache")
    args = ap.parse_args()

    if args.chunks_only and args.articles_only:
        ap.error("--chunks-only and --articles-only are mutually exclusive")

    corpus = load_corpus()
    if not corpus:
        print("No corpus found. Run the fetchers first.")
        return 1
    expected_chunks = len(article_chunk_records(corpus))
    print(f"Corpus: {len(corpus)} articles, {expected_chunks} chunks expected")

    ollama = OllamaClient(host=OLLAMA_HOST)
    try:
        qd = QdrantClient(path=str(QDRANT_PATH))
    except Exception as e:
        print(f"Cannot open {QDRANT_PATH}: {e}")
        print("Close the Streamlit app (it holds the Qdrant lock), then retry.")
        return 1

    cache_path = None if args.no_cache else CACHE_PATH
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)

    def _count(name):
        try:
            if qd.collection_exists(name):
                return qd.count(collection_name=name).count
        except Exception:
            pass
        return 0

    # Articles: stale if missing, forced, or below 95% of the corpus.
    art_count = _count(COLLECTION)
    need_articles = (
        not args.chunks_only
        and (args.force or args.articles_only or art_count < len(corpus) * 0.95)
    )
    # Chunks: stale if missing, forced, or below 95% of the expected records.
    chk_count = _count(CHUNK_COLLECTION)
    need_chunks = (
        not args.articles_only
        and (args.force or args.chunks_only or chk_count < expected_chunks * 0.95)
    )

    if not need_articles and not need_chunks:
        print(f"Both collections current (articles={art_count}, "
              f"chunks={chk_count}). Nothing to do. Use --force to rebuild.")
        return 0

    if need_articles:
        print(f"Article collection stale ({art_count}/{len(corpus)}). Rebuilding.")
        build_article_index(ollama, qd, corpus, cache_path)
    else:
        print(f"Article collection current ({art_count}). Skipping.")

    if need_chunks:
        print(f"Chunk collection stale ({chk_count}/{expected_chunks}). Rebuilding.")
        build_chunk_index(ollama, qd, corpus, cache_path=cache_path)
    else:
        print(f"Chunk collection current ({chk_count}). Skipping.")

    print("Done. Boot the app: build_corpus() will take the fast path.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
