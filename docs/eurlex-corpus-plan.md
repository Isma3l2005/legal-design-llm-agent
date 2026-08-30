# EU corpus plan: MAR into the RAG pipeline

## Status

This plan was written before the EU work was implemented. Most of it is now
shipped. This refresh records what shipped, corrects the claims that the code
overturned, and reorders the remaining work.

What shipped:

- The EU corpus is merged into `data/processed_corpus/clean_legal_corpus.json`.
  55 EU records (MAR 38 articles, Regulation 2016/1055 six, Regulation
  2016/522 eleven) sit next to the 9,721 French articles, tagged
  `jurisdiction: "EU"`.
- Ingestion is CELLAR-only, because direct EUR-Lex legal-content URLs
  302-bounce automated clients.
- Chunked retrieval shipped: a second Qdrant collection with 900-character
  windows, so long articles are retrievable by their inner provisions.
- The "Procédure" mode shipped with the MAR inside-information disclosure
  tree as its first use case.

## What the lawyer's plan is

The hand-drawn tree is a decision procedure for inside-information disclosure
under MAR. Read left to right, top to bottom, it answers one question at a
time and lands on one of four outcomes:

1. If the information is already subject to an instruction to keep it
   confidential, disclosure is prohibited (inside information tied to your own
   financial instruments, MAR Art 10).
2. If it is not, ask whether it would significantly influence the price. If
   yes, there is an obligation to disclose it to the public without delay
   (MAR Art 17(1)).
3. From that obligation you can defer, under conditions set out in the
   implementing regulation (RTS 2016/1055), when deferral keeps the
   confidentiality intact.
4. If there is no significant price influence, there is no disclosure
   obligation.

Each branch carries its legal basis. The tree is not a summary of a contract,
it is a workflow for a compliance officer facing a live fact pattern. That is
a different product than what the agent ships for contracts.

## Why the corpus was the blocker

The corpus was Code civil plus Code de commerce, 9,721 articles, all French
national law, pulled from Légifrance via PISTE. MAR is an EU regulation. It
was not in the store.

Run a disclosure question through retrieval then and RAG returned nothing
grounded. The LLM would answer anyway, from its own memory, which is exactly
the hallucination path the firewall was built to kill. In law, an empty
retrieval is worse than a wrong retrieval, because it looks confident.

There were two structural weaknesses in the RAG beyond the missing EU law:

1. Only the first 500 characters of each article got embedded
   (`c["text"][:500]` in `build_corpus`). MAR Art 17 is eleven paragraphs
   long; the operative deferral rules sit at paragraphs 3 and 4. The vector
   never saw them. Long articles were retrieved by their opening line, which
   lost the exact provision a question targeted.
2. Articles were embedded whole, one vector each, no chunking. A question
   about one sub-provision of a long article matched worse than it should.

## What the injection seam was

The pipeline was built to take this. Qdrant stores one collection,
`legal_corpus`. Each point's payload is `{code, article, text, source}`. The
`code` field is free text. Retrieval already filters on it
(`filter_codes` via `MatchAny`). The firewall keys citations on
`(code, article)`.

So EU law was not a schema change. It is more rows in the same table with a
code like "Règlement (UE) 596/2014 (MAR)", and a small alias table so the LLM
can cite "MAR Art 17" and the firewall matches it. That is how it shipped.
`_CODE_ALIASES` in `phase1_pipeline.py` maps "MAR", "596/2014", "2016/1055"
and "2016/522" to the canonical labels.

## How the EU corpus actually gets pulled

I tested the endpoints rather than trusting docs. Findings, corrected:

- CELLAR SPARQL is reachable and works:
  `https://publications.europa.eu/webapi/rdf/sparql`. It returns MAR and every
  consolidated version of it.
- The direct EUR-Lex HTML download
  (`eur-lex.europa.eu/legal-content/...`) looked like the simplest path, but
  it does not hold up: those URLs 302-bounce automated clients, even for
  valid CELEX ids. The plan used to keep EUR-Lex as the primary download path
  and CELLAR for discovery. That split is gone. In the shipped script,
  discovery and download both go through CELLAR, because the direct links are
  not usable.
- CELLAR carries the exact consolidated CELEX id, so the script asks for the
  newest consolidation instead of hardcoding a date that goes stale.

The working chain in `scripts/fetch_eurlex_corpus.py`:

1. Start from the base CELEX of each instrument (MAR = `32014R0596`).
2. Ask CELLAR for every consolidation id under that base (`02014R0596-*`).
3. Pick the newest date (zero-padded YYYYMMDD sorts correctly).
4. Resolve the consolidated CELEX to its French expression, then to the XHTML
   manifestation URL. Comparisons go through `STR()`, because CELEX literals
   are typed `xsd:string` and an untyped exact match silently returns nothing.
5. GET the manifestation with `Accept: application/xhtml+xml`.
6. Parse articles with the same heading-split `build_corpus.py` uses for
   French codes: strip consolidation markers, cut annexes, map "Article
   premier" to 1, keep the longest body per article number.
7. Append `{code, article, text}` rows to `clean_legal_corpus.json`, each
   tagged `jurisdiction: "EU"`.

Instruments for the lawyer's tree (all needed for ground truth):

- MAR, Regulation (EU) 596/2014 (CELEX `32014R0596`): the tree's articles
  live here. 7 (definition of inside information), 10 (unlawful disclosure),
  14 (prohibition), 17 (public disclosure and deferral).
- Implementing Regulation 2016/1055 (CELEX `32016R1055`): the "Reg" in the
  diagram. Technical means for disclosure and the deferral conditions.
- Delegated Regulation 2016/522 (buy-back programmes, thresholds): beyond the
  tree but cheap to hold.

ESMA guidelines (delay of disclosure, market sounding) are advisory PDFs, not
regulations. They need a second pass over the PDF path. They belong in the
corpus, just not in the first automated batch.

## Chunked retrieval (shipped)

The recommendation was to keep the full article as the quote-checked object
and embed a second chunked field for retrieval only. That is what shipped.
`legal_corpus` keeps one point per article with the full text, and stays the
firewall's existence and quote object. `legal_corpus_chunks` holds
900-character windows with 120 characters of overlap. Retrieval queries the
chunks, dedupes to the best score per article, and hydrates the full article
text from the article collection. When the chunk index is absent it falls
back to the article vectors.

`scripts/build_embeddings.py` builds both collections offline. It honors
`QDRANT_PATH`, so a rebuild can run into a shadow directory while the app
holds the main store lock. The embedding cache at
`data/processed_corpus/embed_cache.jsonl` makes an interrupted build
resumable.

## The coverage gate

Empty retrieval is refused, not generated over. If retrieval finds nothing,
`legal_design_generate` returns a refusal result and the renderer draws a
refusal page. The chunked contract path refuses too when no chunk matched any
article. Known limit: the gate triggers on empty retrieval only, with no score
threshold yet.

## A decision-tree mode (shipped)

The renderer already had `_dg_decision_tree`, which delegates to the
flowchart engine and draws the question/answer/Oui-Non shape the lawyer drew
by hand. What was missing was a prompt and schema that extract a procedure
from the law instead of a summary from a contract.

The fourth mode, "Procédure", is a single-call pattern like `concept`: one
pydantic model, `ProcedureAnalysis`, with `nodes`, `edges`, and `notes`, each
node carrying its article references, plus a one-shot instructor prompt.
Dispatch is a couple of lines. `ProcedureAnalysis` caps at 14 nodes, 26
edges, and 4 notes, and rejects a tree with no outcome or with outcomes that
cite nothing. The firewall runs on the outcome citations, and the verdict
lands on the page. The first use case is the MAR inside-information
disclosure tree.

## Next steps

1. ESMA guidelines pass: pull the advisory PDFs (delay of disclosure, market
   sounding) through the `data/raw_pdfs` path. They are advisory, so they go
   in the corpus but not the firewalled law gate.
2. Retrieval score threshold for the coverage gate: today the gate triggers
   only on empty retrieval. A low-score hit is still treated as grounded.
3. The dotted prohibition/obligation zone bands from the lawyer's sketch.
   They draw attention to which branch is prohibited and which is
   obligatory, and are not in the current renderer.

The corpus is no longer the critical path. The retrieval grounding for EU law
is in. The remaining work is polish: advisory material, a score floor, and
the visual zone bands.
