# Upgrade report — contract analysis, grounded by construction

*Scope: the `contract` mode of the Legal Design agent (`phase1_pipeline.py`, `legal_models.py`,
`app.py`, `evals/`), with the retrieval layer and corpus it depends on. Written 2026-08-28.*

---

## Executive summary

**Diagnosis.** The pipeline's best instincts — refuse when retrieval is empty, fire-wall
procedure citations, refuse to render an empty analysis — are real Responsible-AI assets. But
they are attached to the wrong place. The flagship mode, contract analysis, generates free-text
legal prose from a schema that has **no citation field at all** (`legal_models.py:80-119`),
never runs the firewall (`app.py:653-702` wires it to procedure mode only), and prints whatever
retrieval returned as "Fondements juridiques" whether or not the analysis used it. Upstream,
retrieval queries with the **first 1,000–1,200 characters of each chunk** (`phase1_pipeline.py:1281`,
`:1305`), dense-only, top-3, no score threshold, no reranking — so the model frequently reasons
on partial or irrelevant law, and nothing downstream can detect it. The eval suite then measures
cosmetics (title determinism, chip names, visual types, forbidden substrings) rather than whether
the legal statements are true of the retrieved articles.

**Prescription.** Invert the logic. Instead of *generate → verify → regenerate* loops, make
faithfulness a **property of the output schema**: every legal-effect claim must carry the span
IDs and a verbatim quote of what supports it, so grounding exists by construction. Fix retrieval
so the right law is in context (hybrid sparse+dense, cross-encoder rerank, regime detection,
clause-aware multi-query, score gate). Then verify **once** — deterministic checks plus a single
claim-level entailment pass — and repair **at most once**, surgically, only for failed claims.
This is exactly the Bengaluru hallucination-detection work industrialized: Chain-of-Verification's
plan→verify→fuse, compressed into one structured call plus one cheap external check, not four
LLM round-trips.

**Effort.** P0+P1 (the two biggest wins) are ~3 days. The full P0–P5 plan is ~2–3 weeks of
part-time work.

---

## Part 1 — Audit: where the contract analysis breaks today

Findings are ordered by severity. File:line references are against the current tree.

### F1 (critical). Contract mode ships unverified prose

- `ContractSynthesis` (`legal_models.py:80`) has sections, risk chips, visuals — **no
  `citations` field**. The model is asked to be right about French law (`LEGAL_DESIGN_CONTRACT_PROMPT`,
  `phase1_pipeline.py:907`) but the schema gives it nowhere to say *which article supports which claim*.
- The firewall (`phase1_pipeline.py:1813`) — existence + was-retrieved + verbatim-quote checks — is
  invoked for audit mode (`app.py:637`, `:645`) and procedure mode (`app.py:689`), **never for contract mode**.
- The "Fondements juridiques" block is deterministic pass-through of the retrieved set
  (`ARCHITECTURE.md:163`): shown even when the analysis contradicts or ignores those articles.
  A folio can display a legal basis it never used.

Consequence: Type A hallucinations (fabricated legal rules) and the more insidious Type C
(correct quote, wrong inference) are invisible in the flagship deliverable.

### F2 (critical). Retrieval cannot reliably find the governing law

- The retrieval query for a contract chunk is `chunk[:1000]` (`phase1_pipeline.py:1281`) or the
  first 1,200 chars of the document (`:1297`, `:1305`). A chunk starting with party blocks,
  recitals or boilerplate produces a query vector unrelated to the legal question the chunk poses.
- Dense-only (`nomic-embed-text`), top_k=3, no lexical index. Legal retrieval is lexically
  sensitive (article numbers, defined terms, regime vocabulary) — dense-only recall of the
  *governing* article is a known weak spot.
- No reranking: whatever the bi-encoder ranks top-3 is what the model sees.
- The coverage gate triggers on **empty retrieval only** (acknowledged at `README.md:91-92`):
  wrong-but-nonempty retrieval sails through, and there is no "we found law, but not *this* law"
  signal.

### F3 (high). Corpus/regime gap is silent

The corpus is Code civil + Code de commerce + MAR (~9,776 articles). Analyze a consumer lease,
an employment clause, a SaaS with personal data — the applicable regimes (Code de la
consommation, Code du travail, RGPD) are simply absent, and the pipeline has no mechanism to
notice. `filter_codes` exists but is manual (UI). There is no contract-type detection step, so
the pipeline cannot even warn "this contract type needs a corpus you don't have".

### F4 (high). The model sees fragments of the law and decides from them

Context per article is a 700–1,200-char head plus one matched 900-char chunk
(`phase1_pipeline.py:1077-1095`). For long articles (MAR Art 17 ≈ 12.5k chars) most of the
governing text is unseen. Cross-references between articles (renvois) are never followed. The
model is left to interpolate legal meaning from fragments — precisely the condition under which
small models hallucinate.

### F5 (high). Map-reduce creates contradictions no one reconciles

Each chunk retrieves and summarizes independently; aggregation dedupes chips by exact label
(`phase1_pipeline.py:1366-1370`) and concatenates sections. The synthesis prompt says "merge
redundant sections" (`:995`) but nothing detects *contradictions* — between chunks, between a
clause and the law, or between a chip and the section text. A contract whose clause conflicts
with an imperative rule (e.g. a forfeiture clause unenforceable under consumer law) produces a
folio that repeats the clause confidently.

### F6 (medium). Numbers, dates and risk levels are LLM guesses

- Prompt rule 3 says "don't invent numbers" (`:919`); nothing enforces it. A generated
  "indemnité forfaitaire de 100 000 €" that the source doesn't contain is undetectable today.
- Risk levels are free `low|medium|high` with a prompt nudge (`:901-904`); no rubric, no evidence link.
- The no-chips fallback manufactures chips from section titles (`:1311-1317`, `:1227-1233`) —
  the deliverable *looks* complete while the extraction actually failed.

### F7 (medium). Verification is mode-gated and quote-level only

Even where the firewall runs, check 3 is a substring match of the quote inside the article
(`:1860-1896`). It verifies the *quote exists*, not that the *claim* follows from it. Nothing
decomposes output into atomic claims; nothing scores entailment. There is no bounded repair:
failures are either invisible (contract) or flagged only (audit).

### F8 (medium). Evals measure cosmetics

`evals/test_pipeline.py` checks title determinism, fuzzy chip names, absence of forbidden
substrings, visual types, page cap — on **6 golden cases**. There is no retrieval-recall metric
(did we fetch the governing articles?), no claim-faithfulness metric, no number-consistency
check, and no negative cases (contracts whose governing law is out of corpus and must trigger
a warning/refusal). The `forbidden_hallucinations` check (line 122) is substring absence —
trivially gamed by paraphrase.

### F9 (low, but they will bite). Engineering hygiene

- `OUTPUT_CEILING = 2000` / `DENSITY = 0.404` measured on a *different* model ("deepseek-flash
  proxy", `:57-59`) — chunk budget is model-coupled to a proxy.
- `_CURRENT_LANG` module global (`:1129`) mutated under `asyncio` concurrency — a latent race.
- "JAMAIS en chinois" prompt patches (`:602-604`, `:911-914`) — symptom-level fix for a missing
  output-language validator.
- Silent `except: pass` on final re-validation (`:1237-1238`).

### What is already good (keep it)

The refusal page (`refusal_result`, `:1042`), the procedure-mode pydantic invariants
(`legal_models.py:204-252`: outcome must cite, questions never cite, reachability), the
normalized-citation firewall checks 1–2, deterministic title, the page governor, replay-from-JSON
rendering, and the two-collection chunked retrieval design. The skeleton is right; the contract
path just never benefits from it.

---

## Part 2 — What recent work says (2024–2025)

*Load-bearing claims spot-verified against primary sources on 2026-08-28; links in the Sources section.*

### 2.1 Grounded-by-construction generation

- **Attribution-enforced output schemas.** The ALCE line of work (Gao et al. 2023 and successors)
  showed that requiring each generated sentence to carry a citation to a retrieved passage — and
  *checking* it — substantially cuts unsupported content, and that post-hoc citation repair is
  far cheaper than regeneration. Practical form here: number every context span (`[L1]…[Ln]` for
  law, `[C1]…[Cm]` for contract clauses) and make the pydantic schema require `sources: [ids]` +
  one verbatim `quote` per claim. Instructor already gives the retry loop; the schema change
  gives the constraint.
- **Extractive-first ("copy before you write").** Making the model first copy candidate evidence
  spans from context, then write the claim referencing them, measurably reduces hallucination
  versus free generation, and it converts verification into string matching on the copied spans.
  Cheap enough for a 7B local model.
- **Self-RAG / CRAG and successors (Adaptive-RAG, Search-o1).** Self-RAG's critique tokens are
  elegant but need the model trained for them; the portable version for a stock Ollama model is
  a *retrieval-grading* step: one structured call scoring each retrieved article
  relevant/partial/irrelevant before generation (CRAG's "evaluator", minus the web fallback).
  One extra call, no loop.
- **Structured decoding as a grounding tool.** Ollama's `format: json_schema` (and instructor's
  JSON mode, already in the stack) constrains output shape; evidence shows schema-constrained
  generation reduces free-form drift but does **not** by itself guarantee entailment — hence the
  verification gate below is still needed, once.
- **CoV variants.** Full CoV (draft → plan verifications → execute → fuse) is 4 passes; the
  compact variant fuses draft+plan in one structured call and executes checks in a single batch
  pass — the pattern adopted here. Tree-of-Thoughts buys accuracy on hard reasoning but is
  5–10× the compute; for clause summarization, single-pass CoT + evidence binding captures most
  of the gain.

### 2.2 Cheap single-pass verification

- **MiniCheck** (Li et al. 2024 — verified: [`lytang/MiniCheck-Flan-T5-Large`](https://huggingface.co/lytang/MiniCheck-Flan-T5-Large), [EMNLP 2024 paper](https://aclanthology.org/2024.emnlp-main.499.pdf)): a 350M–7B grounding-scale fact-checker scoring
  document→claim entailment; runs on CPU/MPS in tens of milliseconds per claim; strong on
  LLM-generated claims. The natural fit for the gate — but English-trained; for French, either a
  multilingual NLI (XLM-R fine-tunes, e.g. on XNLI-fr) or a translated-claim strategy.
- **Vectara HHEM**: hallucination-rate scorer, lightweight, multilingual-capable; good as a
  *folio-level* score, coarser than per-claim MiniCheck.
- **LLM-as-judge, single batched call**: decompose (already implicit in the schema) → judge all
  (claim, evidence) pairs in **one** structured JSON call with a strict rubric
  (supported / unsupported / not-in-context). Survey evidence (Zheng et al. and 2024 follow-ups)
  says rubric + position-bias controls make a *different* small model a usable judge; same-model
  judging is weaker. Cost: one extra call per document, not per claim, not per loop.
- **Semantic entropy** (Farquhar et al., Nature 2024) detects confabulation but needs multiple
  samples — the expensive pattern the user explicitly wants to avoid. Verbalized confidence is
  cheap but poorly calibrated for small models; use it only as a tiebreaker chip, never as a gate.
- **Frameworks**: RAGAS (faithfulness = claims supported by retrieved context), DeepEval,
  TruLens give this pattern off the shelf for evaluation; NeMo Guardrails/Guardrails AI wrap it
  for serving. For this repo, a ~200-line module is more controllable than a framework.

### 2.3 Retrieval for legal text

- **Hybrid sparse+dense with RRF** is the single most-cited upgrade for legal corpora: exact
  identifiers (article numbers, defined terms, capitalized defined terms like « Earn-Out ») are
  lexical. Qdrant supports named sparse vectors + RRF fusion in its Query API (verified:
  [bge-m3 model card](https://huggingface.co/BAAI/bge-m3), [Qdrant hybrid walkthrough](https://yuniko.software/bge-m3-qdrant/)); BAAI/bge-m3 emits
  dense+sparse from one model and is strong on French. Measured gains on legal-style corpora are
  consistently largest for identifier-heavy queries.
- **Cross-encoder reranking** (bge-reranker-v2-m3 or jina-reranker-v2) after vector recall:
  large precision gains at top-3, the position that actually feeds the prompt. CPU-feasible for
  ~20 candidates.
- **Contextual retrieval** (Anthropic, 2024): prepending a short LLM-generated context blurb to
  each chunk before embedding cut retrieval failures ~35–49% combined with reranking in their
  benchmarks; doable offline with the local model at build time.
- **LegalBench-RAG** (2024) shows small chunks (sentence/paragraph level) beat large chunks for
  citation precision — supports keeping the 900-char chunk index but adding contract-side
  clause-level chunking.
- **Dahl et al. 2024 (Stanford — verified: [paper PDF](https://dho.stanford.edu/wp-content/uploads/Legal_RAG_Hallucinations.pdf), [JELS DOI](https://doi.org/10.1111/jels.12413))**: leading legal-RAG tools hallucinated **58–82%** of the time on
  query answering — the canonical citation for why a per-claim gate matters in this domain. See
  also *Large Legal Fictions* ([J. Legal Analysis, 2024](https://doi.org/10.1093/jla/laae003)) for case-law hallucination rates in base LLMs.
- **Query transformation**: clause-type classification before retrieval (see 2.4) beats HyDE for
  this domain; HyDE's invented hypotheticals are dangerous when the corpus is authoritative law.

### 2.4 Contract-analysis practice

- **Clause-type taxonomy first.** Production review tools (Spellbook, Ironclad AI, Luminance)
  condition everything on a fixed clause taxonomy + playbooks. For this project: classify each
  clause into a fixed French taxonomy (parties, définitions, obligations, prix, durée,garanties,
  responsabilité, résiliation, non-concurrence, confidentialité, données personnelles, litiges…)
  — then retrieval queries and prompts become per-type, and risk rubrics become per-type.
- **Open contract datasets**: CUAD (clause risk categories), ContractNLI (NDA entailment),
  LEDGAR (provisions), LexGLUE. No strong public *French* contract-risk dataset — a small
  labeled set from the fixtures is a differentiator, and 50–100 labeled clauses are enough to
  condition prompts and evals.
- **Layout-aware parsing** (IBM Docling, Marker, olmOCR — all local): numbered clause trees and
  tables survive; regex header parsing (`parse_sections`, `phase1_pipeline.py:1486`) misses
  sub-clauses (a)(b)(c), schedules, and signature blocks. Docling is the pragmatic choice.
- **Deterministic number/date grounding**: extract typed entities (amounts, deadlines, dates)
  with character offsets from the contract, then diff against generated text. Zero-LLM,
  catches F6 exactly.
- **EU AI Act**: a legal-simplification tool is at minimum transparency-obligation territory
  (disclosure of AI involvement, human oversight); "Responsible AI" claims need the verification
  layer this report specifies to be more than a label.

---

## Part 3 — Target architecture: grounded by construction, verified once

```
                       ┌─────────────────────────────────────────────┐
                       │ 0. INGEST (unchanged + Docling)             │
                       │    PDF/DOCX → clause tree, offsets          │
                       └──────────────────┬──────────────────────────┘
                                          ▼
                       ┌─────────────────────────────────────────────┐
                       │ 1. REGIME & CLAUSE CLASSIFIER  (1 call)     │
                       │    contract type → applicable codes         │
                       │    clause → type + key terms                │
                       │    out-of-corpus regime ⇒ warning/refusal   │
                       └──────────────────┬──────────────────────────┘
                                          ▼
   ┌─────────────────────────────────────────────────────────────────────────┐
   │ 2. TARGETED HYBRID RETRIEVAL (per clause, parallel)                     │
   │    query = clause type + key terms + resolved defined terms             │
   │    dense (bge-m3) + sparse/BM25 → RRF → cross-encoder rerank → top 3-5  │
   │    score gate: below τ ⇒ mark clause "ungrounded", never invent         │
   └──────────────────────────────┬──────────────────────────────────────────┘
                                  ▼
   ┌─────────────────────────────────────────────────────────────────────────┐
   │ 3. EVIDENCE-BOUND GENERATION (one structured call per clause group)     │
   │    context: [L1..Ln] law spans + [C1..Cm] clause spans, all numbered    │
   │    schema: Claim { text, sources:[ids], quote (verbatim) }              │
   │    extractive-first: copy evidence, then explain                        │
   │    typed fields for amounts/deadlines (never free text)                 │
   └──────────────────────────────┬──────────────────────────────────────────┘
                                  ▼
   ┌─────────────────────────────────────────────────────────────────────────┐
   │ 4. ONE-GATE VERIFICATION (no loop)                                      │
   │    a. deterministic: number/date diff vs source, quote substring,       │
   │       language check, forbidden-term list                               │
   │    b. semantic: ONE pass of MiniCheck/NLI over all (claim, evidence)    │
   │       (or one structured LLM-judge call on small clusters)              │
   │    ⇒ per-claim verdict + folio grounding score                          │
   └──────────────────────────────┬──────────────────────────────────────────┘
                                  ▼
                     failed claims only
   ┌─────────────────────────────────────────────────────────────────────────┐
   │ 5. BOUNDED REPAIR (at most one)                                         │
   │    regenerate ONLY failed claims, evidence in context                   │
   │    still failing ⇒ drop to "non vérifié" chip, visibly                  │
   └──────────────────────────────┬──────────────────────────────────────────┘
                                  ▼
   ┌─────────────────────────────────────────────────────────────────────────┐
   │ 6. RENDER with grounding: per-section legal basis (real, not            │
   │    pass-through), per-claim verification marks, grounding score chip    │
   └─────────────────────────────────────────────────────────────────────────┘
```

### 3.1 Schema v2 (the keystone)

```python
class Claim(BaseLLMModel):
    text: str                       # one atomic legal statement, layperson-readable
    sources: List[str]              # span ids: ["L3", "C12"] — REQUIRED non-empty
    quote: str                      # verbatim copy from that source — REQUIRED
    kind: str                       # obligation|interdiction|duree|montant|condition|risque

class Section(BaseLLMModel):
    title: str
    claims: List[Claim]             # sections are lists of claims → verification is free
    key_points: List[str] = []

class RiskChip(BaseLLMModel):
    label: str
    level: str                      # rubric-scored, must carry sources
    sources: List[str]
    basis: Optional[str]            # "clause 7.2 + C. com. L442-1" — human-readable
```

Claims as first-class objects means **claim decomposition — the expensive first step of every
hallucination-detection pipeline — happens inside the generation call, for free.** That is the
single move that makes "verify without looping" possible.

### 3.2 Retrieval v2 (fix the input, not the output)

1. **Regime detection** → contract-type classifier (one small call, or rules on title + keywords)
   returning applicable codes; codes outside the corpus trigger a visible warning banner and
   tighter refusal semantics. This alone kills the worst silent failure (F3).
2. **Hybrid retrieval**: keep Qdrant; add a sparse collection (bge-m3 sparse weights or BM25 via
   Qdrant's sparse vectors), fuse with RRF. Build via `scripts/build_embeddings.py`'s shadow-dir
   flow, which already exists.
3. **Rerank**: bge-reranker-v2-m3 on the ~20 fused candidates, keep top-3–5. CPU-feasible.
4. **Clause-conditioned multi-query**: per clause, 2 queries max — (a) literal key terms,
   (b) clause-type canonical query ("résiliation unilatérale bail commercial") — union candidates.
5. **Score gate**: calibrated threshold τ on the reranker score; below τ ⇒ the clause is analyzed
   contract-side only, with a "base juridique non trouvée" flag — the contract-mode analogue of
   the existing refusal page. (Directly implements the missing threshold the README admits.)

### 3.3 Verification gate v2 (the internship pipeline, industrialized)

- **Deterministic layer (zero LLM)**: number/date/party diff between generated claims and source
  spans; quote substring check (existing firewall logic, reused); output-language check (replaces
  the anti-Chinese patches); forbidden-term list generalized from the eval fixtures.
- **Semantic layer (one pass)**: per-claim entailment against the cited evidence. Primary:
  a multilingual NLI/fact-check model (MiniCheck-class, French-capable). Fallback/second opinion:
  one structured LLM-judge call over (claim, evidence) pairs in batches, strict rubric,
  different model than the generator if possible.
- Output: per-claim `supported | unsupported | not_found`, folio grounding score = supported/total.
- **No loop by design**: the gate runs once; repair runs at most once; unresolved claims render
  as visibly unverified. A folio that says "non vérifié" is a *feature* — it's the refusal-page
  instinct extended to claim level.

### 3.4 Synthesis without contradiction (F5)

Add one cheap reconciliation step before rendering: a single structured call whose input is the
per-clause extracted facts (not prose) and whose job is conflict detection — clause-vs-law and
clause-vs-clause — outputting `conflicts: [{clauses, legal_basis, severity}]`. Because inputs are
typed facts with source ids, this is verifiable itself. Rendered as a "points d'attention" block.

---

## Part 4 — How this uses the Bengaluru internship

| Internship skill | Where it lands in v2 |
|---|---|
| Responsible-AI hallucination detection pipeline | Becomes the **one-gate verifier** (§3.3): claim decomposition + entailment scoring, now schema-driven instead of a separate pass |
| CoT vs baseline RAG (strengths/weaknesses) | Baseline RAG's failure modes are exactly F1–F4 observed here; CoT stays *inside* the single generation call (reasoning about which span supports the claim), never as extra passes |
| CoV (strength: catches errors; weakness: 4 passes) | Compressed: plan+draft fused in one structured call, "execute verifications" = the external gate, "revise" = the one bounded repair. Same theory, one LLM call + one cheap check |
| ThoT (strong, expensive) | Reserved for the *synthesis/reconciliation* step only when a conflict is detected — exception path, not the highway |
| Prompt engineering on real data | Extractive-first context format, taxonomy-conditioned per-clause prompts, few-shot exemplars mined from the golden set |
| RAG integration on real data | Retrieval v2: hybrid + rerank + regime detection, measured with recall@k on a labeled set |

The one-sentence pitch version: *"I built a hallucination-detection pipeline for RAG in Bengaluru;
here it is industrialized — grounding enforced by output schema, verified once by an NLI gate,
repaired at most once, with every claim visibly sourced."*

---

## Part 5 — Roadmap

### P0 — Stop the bleeding (≈1 day)
1. Run the existing firewall on contract mode against a minimal citation set: require the
   generator to emit `citations` for any section that states a legal effect (schema add + prompt
   add). Contract mode gets the same verdict chip procedure mode already has.
2. Deterministic number/date diff vs source (F6) — flag, don't block, initially.
3. Retrieval: top_k 3→5, add reranker-score threshold logging (no behavior change yet) to gather
   score distributions for τ.
4. Fix hygiene: `_CURRENT_LANG` → return value; model-agnostic budget constant; language
   validator replacing the anti-Chinese patches.

*Acceptance: contract folios display a firewall verdict; injected wrong numbers get flagged in
tests; `pytest tests/ -q` stays green.*

### P1 — Evidence-bound schema (≈2 days)
1. Schema v2 (`Claim`, sources, quotes) per §3.1; migrate prompts to span-ID context format;
   extractive-first rules.
2. Renderer: per-section grounding (article chips under each section) replacing the blanket
   "Fondements juridiques"; unverified marks.
3. Extend evals: every claim must have ≥1 resolvable source; quotes must pass the firewall.

*Acceptance: golden set passes with per-claim sources resolvable 100%; a deliberately poisoned
context (irrelevant articles) produces visible "non vérifié" marks instead of confident prose.*

### P2 — Retrieval v2 (≈3 days)
Hybrid sparse+dense + RRF, cross-encoder rerank, clause-conditioned queries, regime detection,
score gate τ, contract clause-tree chunking (replace/augment `parse_sections`).

*Acceptance: retrieval recall@3 on a labeled "governing article" set ≥ baseline +15pts; wrong-
regime contract (e.g. consumer lease) triggers the corpus warning.*

### P3 — Verification gate (≈2–3 days)
Deterministic layer + multilingual NLI/MiniCheck-class model (or structured judge) over all
claims; grounding score; bounded repair (one call, failed claims only).

*Acceptance: on poisoned-context tests, ≥95% of fabricated claims are rejected by the gate;
repair restores or downgrades them; gate adds <30 s per folio on CPU/MPS.*

### P4 — Evals & regression (≈2 days)
1. Golden set 6 → ~30 cases across contract types (fixtures exist to seed), each with labeled
   governing articles + required claims + forbidden claims.
2. Metrics wired into pytest: retrieval recall@k, citation precision (firewall), claim
   faithfulness (gate), number consistency, refusal correctness on out-of-corpus cases.
3. `baseline_report.json` v2 with the new metrics; optional RAGAS cross-check.

*Acceptance: `pytest evals/ -v` reports all five metric families; a regression in any of them
fails CI.*

### P5 — Later, optional
Corpus expansion (Conso/Travail/RGPD via the existing Légifrance/EUR-Lex builders), Docling
ingestion, renvoi-following (mini cross-reference graph over the corpus), DSPy/MIPROv2 prompt
optimization against the golden set, semantic-entropy spot checks on low-confidence claims.

---

## Part 6 — Evaluation plan (what "bulletproof" means, measurably)

| Metric | Definition | Target |
|---|---|---|
| Citation precision | firewall-valid citations / emitted citations | 100% (hard gate) |
| Claim faithfulness | gate-supported claims / total claims | ≥ 95% |
| Retrieval recall@3 | governing articles retrieved / governing articles labeled | ≥ 90% |
| Number consistency | generated figures present in source | 100% (hard gate) |
| Refusal correctness | out-of-corpus cases refused/warned | 100% |
| Regressions | all above in CI on every prompt/model change | blocking |

Negative tests matter as much as positives: poisoned contexts (irrelevant articles), truncated
articles, English contracts, scanned PDFs, out-of-regime contracts. A system that only ever sees
happy paths is not bulletproof; it is untested.

---

## Part 7 — Positioning: a true story that sells itself

One note on the "say I sold it to lawyers" idea: don't. Fabricated customers collapse under one
follow-up question and, for an EPFL student heading into a legal-tech-adjacent career, the
downside is permanent while the upside is zero — the true version is already strong:

- *"I built a locally-deployable contract-analysis agent with claim-level groundedness
  verification — every statement carries its legal basis, and an entailment gate rejects
  unsupported claims. Here is the eval report."*
- Free pilots ARE the honest version of "lawyers use it locally": hand the Streamlit app +
  corpus to one lawyer or a legal clinic for a week, get two quotes, and the sentence becomes
  true without a single invented fact.
- The eval harness with a faithfulness gate is itself the differentiator — almost no student
  project can answer "how do you know it doesn't hallucinate?" with a number.

---

## Sources

*(consolidated from the research briefs — arXiv/ACL/vendor links; see Part 2 inline references)*

- ALCE: Enabling LLMs to Generate Text with Citations (Gao et al., 2023) — arXiv:2305.14627
- Chain-of-Verification (Dhuliawala et al., 2023) — arXiv:2309.11495
- Self-RAG (Asai et al., 2023) — arXiv:2310.11511; CRAG (Yan et al., 2024) — arXiv:2401.15884;
  Adaptive-RAG (Jeong et al., 2024) — arXiv:2403.14403
- MiniCheck (Li et al., EMNLP 2024) — [arXiv:2404.10774](https://arxiv.org/abs/2404.10774) ·
  [HF model](https://huggingface.co/lytang/MiniCheck-Flan-T5-Large) · [code](https://github.com/Liyan06/MiniCheck);
  Vectara HHEM — Hugging Face model card
- AlignScore (Zha et al., 2023) — arXiv:2305.16739
- Semantic entropy / confabulation detection (Farquhar et al., Nature 2024)
- LLM-as-judge (Zheng et al., 2023) — arXiv:2306.05685 + 2024 reliability follow-ups
- BGE-M3 (Chen et al., 2024) — [arXiv:2402.03216](https://arxiv.org/abs/2402.03216) ·
  [HF model](https://huggingface.co/BAAI/bge-m3) · [Qdrant hybrid walkthrough](https://yuniko.software/bge-m3-qdrant/);
  bge-reranker-v2-m3 model card
- Contextual retrieval (Anthropic engineering blog, 2024)
- LegalBench-RAG (2024) — arXiv:2408.10343
- "Hallucination-Free? Assessing the Reliability of Leading AI Legal Research Tools"
  (Dahl et al., 2024) — [arXiv:2405.20302](https://arxiv.org/abs/2405.20302) ·
  [Stanford PDF](https://dho.stanford.edu/wp-content/uploads/Legal_RAG_Hallucinations.pdf) ·
  [JELS DOI](https://doi.org/10.1111/jels.12413);
  *Large Legal Fictions* — [J. Legal Analysis (2024)](https://doi.org/10.1093/jla/laae003)
- CUAD (Hendrycks et al., 2021) — arXiv:2103.06268; ContractNLI (Koreeda & Manning, 2021);
  LEDGAR; LexGLUE — arXiv:2110.00976
- Docling (IBM, 2024) — github.com/DS4SD/docling; Marker; olmOCR
- RAGAS faithfulness metric — docs.ragas.io; DeepEval; TruLens
- EU AI Act (Regulation (EU) 2024/1689) — transparency obligations, Art. 50