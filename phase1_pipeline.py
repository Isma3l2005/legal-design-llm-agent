"""
Legal Design Agent — Phase 1 Pipeline
=====================================
Two modes, both with REAL RAG:
  1. SIMPLIFY: User pastes a legal text → retrieve relevant articles → ground simplification in real law
  2. VERIFY:   User pastes a legal claim → retrieve relevant articles → check if claim is backed by corpus

The LLM now READS the actual article text from your corpus before answering.
No more generating from training memory.

Run:
    python3 phase1_pipeline.py
    LDA_MODEL="glm-5.2:cloud" python3 phase1_pipeline.py
"""

import json
import os
import sys
import time
import re
from typing import List, Optional, Dict, Any, Tuple
from pathlib import Path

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

# Detected language of the current generation, propagated to the renderer so
# the template chrome matches the source document language. Reset per run.
_CURRENT_LANG = "fr"

# ── Logging (observability for QA) ─────────────────────────────────────
import logging as _logging
_LOG = _logging.getLogger("legal_design_agent")
if not _LOG.handlers:
    _h = _logging.StreamHandler()
    _h.setFormatter(_logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    _LOG.addHandler(_h)
_LOG.setLevel(_logging.getLevelName(os.environ.get("LOG_LEVEL", "WARNING")))
COLLECTION = "legal_corpus"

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
    # Strip "article", "art", "art.", with any spacing (case-insensitive)
    art = _re_norm.sub(r'^\s*[Aa]rticle\s+', '', art)
    art = _re_norm.sub(r'^\s*[Aa]rt\.?\s+', '', art)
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
    return qd


# ── 3. Semantic retrieval (the RAG part) ─────────────────────────────────
def retrieve(ollama: OllamaClient, qd: QdrantClient, query: str, top_k: int = 5, filter_codes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Find the most relevant articles, optionally filtered by code."""
    query_vec = get_embedding(ollama, query)

    query_filter = None
    if filter_codes:
        from qdrant_client.models import MatchAny
        query_filter = Filter(must=[
            FieldCondition(key="code", match=MatchAny(any=filter_codes))
        ])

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
    return retrieved


CHUNK_SIMPLIFY_PROMPT = """Tu es un assistant juridique expert. Analyse ce fragment de contrat.

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais. Si le contrat source est en anglais,
reponds en anglais. JAMAIS en chinois, japonais, coreen ou autre langue asiatique.
Tout le contenu (summary, sections, alerts) doit etre dans la langue du contrat.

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

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais. Si le contrat source est en anglais,
reponds en anglais. JAMAIS en chinois, japonais, coreen ou autre langue asiatique.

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

    response = ollama.chat(
        model=MODEL,
        format="json",
        messages=[
            {"role": "system", "content": SYNTHESIS_PROMPT},
            {"role": "user", "content": context_text},
        ],
    )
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
  - FORME = TYPE : la forme du nœud porte le type (cercle = decision, rectangle = action),
    pas la couleur. N'utilise pas la couleur pour distinguer des roles.
  - Ne dessine pas un diagramme si une table ou une liste a puces communique la meme
    information aussi bien. Chaque visuel DOIT apporter plus qu'un paragraphe.

REGLES DE SELECTION:
  - Selon la complexite: simple (1-3 sections) -> 1-2 visuels; moyen (4-6) -> 2-3; complexe (7+) -> 3-5.
  - Chaque visuel est ancre a une section (anchor), classe par priorite (1=indispensable), justifie (why).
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

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais (ou en anglais si le texte source est
en anglais). JAMAIS en chinois, japonais, coreen ou autre langue. Tout le contenu
(title, subtitle, concept_explanation, key_points, labels de visuels) doit etre
dans la langue du texte source.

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

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais (ou en anglais si le contrat source est
en anglais). JAMAIS en chinois, japonais, coreen ou autre langue. Tout le contenu
(title, subtitle, summary, sections, risk_chips, labels de visuels, labels d'aretes)
doit etre dans la langue du contrat source.

REGLES METIER
1. Langage clair, 3-8 sections numerotees.
2. Identifie parties, obligations, prix, delais, garanties.
3. N'invente aucun chiffre ni delai : tout vient du texte fourni.
4. Redige un resume executif (2-3 phrases) + 3-6 "risk_chips" (points de vigilance).
5. Fournis UN SEUL diagramme de vue d'ensemble (overview_flowchart, <= 10 noeuds) qui resume le contrat.
""" + _OVERVIEW_BRANCHING_RULE + """
6. Propose 1 a 6 visuels types selon la taxonomie, classes par priorite
   (1 = indispensable). Chaque visuel est ancre a une section via "anchor".
""" + _LEGAL_DESIGN_SHARED_RULES + """
""" + DIAGRAM_TAXONOMY + """


CONTEXTE JURIDIQUE (articles pertinents):
{context}


Reponds UNIQUEMENT avec ce JSON:
{
  "mode": "contract",
  "title": "...",
  "subtitle": "Analyse simplifiee — vue pour le client",
  "summary": "resume executif 2-3 phrases",
  "sections": [
    {"title": "...", "text": "...", "key_points": ["..."]}
  ],
  "risk_chips": [
    {"label": "Earn-out", "level": "high", "deadline": "3 exercices"}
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

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais (ou en anglais si le fragment est en
anglais). JAMAIS en chinois, japonais, coreen ou autre langue.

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

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais (ou en anglais si le contrat source est
en anglais). JAMAIS en chinois, japonais, coreen ou autre langue. Tout le contenu
doit etre dans la langue du contrat source.

REGLES
1. Fusionne les sections redondantes ; garde 3-8 sections.
2. Resume executif (2-3 phrases) + 3-6 risk_chips.
3. UN SEUL diagramme de vue d'ensemble (overview_flowchart, <= 10 noeuds, format JSON natif)
   qui resume le contrat dans son ensemble.
""" + _OVERVIEW_BRANCHING_RULE + """
4. 1 a 6 visuels types, classes par priorite, ancores a une section.
""" + _LEGAL_DESIGN_SHARED_RULES + """
""" + DIAGRAM_TAXONOMY + """


Reponds UNIQUEMENT avec ce JSON:
{
  "mode": "contract",
  "title": "...",
  "subtitle": "Analyse simplifiee — vue pour le client",
  "summary": "...",
  "sections": [{"title": "...", "text": "...", "key_points": ["..."]}],
  "risk_chips": [{"label": "...", "level": "low|medium|high", "deadline": "..."}],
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
    Citation, AggregatedResult, dump_model as _dump_llm
)
import instructor
from openai import OpenAI

# Instructor-patched Ollama client (OpenAI-compatible endpoint)
_instructor_client = instructor.from_openai(
    OpenAI(base_url=f"{OLLAMA_HOST}/v1", api_key="ollama"),
    mode=instructor.Mode.JSON
)


def legal_design_generate(ollama, user_text, retrieved, mode="contract", is_chunk=False, lawyer_focus=""):
    """One call to the LLM. Returns validated Pydantic model.

    On IncompleteOutput (reasoning models burn the token budget on hidden
    reasoning), retries with progressively truncated input. For chunk mode an
    empty result is acceptable (it contributes nothing to the aggregate). For
    the final contract/concept deliverable an empty result is NOT acceptable —
    a blank "analysis" presented as valid is worse than an error, so we raise.
    """
    context = ""
    if retrieved:
        for r in retrieved:
            context += f"[{r['code']} Art. {r['article']}]\n{r['text'][:1200]}\n\n"
    if not context:
        context = "Aucun article pertinent trouve."

    # Force one language for the whole output, driven by the source language.
    lang = detect_language(user_text)
    lang_directive = _LANG_DIRECTIVE[lang]

    if is_chunk:
        system = LEGAL_DESIGN_CONTRACT_CHUNK_PROMPT.replace("{context}", context)
        system = lang_directive + "\n\n" + system
        user = f"FRAGMENT A ANALYSER:\n{user_text}"
        response_model = ChunkResult
    elif mode == "concept":
        system = LEGAL_DESIGN_CONCEPT_PROMPT.replace("{context}", context)
        system = lang_directive + "\n\n" + system
        user = f"TEXTE OU NOTION A EXPLIQUER:\n{user_text}"
        response_model = ConceptExplanation
    else:
        system = LEGAL_DESIGN_CONTRACT_PROMPT.replace("{context}", context)
        system = lang_directive + "\n\n" + system
        user = f"CONTRAT A SIMPLIFIER:\n{user_text}"
        if lawyer_focus:
            user += f"\n\nCONSIGNES SPECIFIQUES DU JURISTE:\n{lawyer_focus}"
        response_model = ContractSynthesis

    # Propagate the detected language to the caller (via a module-level "current
    # generation" hint is not clean; instead store on the returned dict where
    # applicable and rely on synthesize/process to recompute from source).
    global _CURRENT_LANG
    _CURRENT_LANG = lang

    # Retry with progressively truncated input on IncompleteOutput. Reasoning
    # models burn tokens on hidden reasoning proportional to input size, so a
    # shorter input usually completes within the budget.
    truncations = [None, 12000, 6000, 3000]
    last_err = None
    for trunc in truncations:
        user_eff = user if trunc is None else user[:trunc]
        try:
            result = _instructor_client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_eff},
                ],
                response_model=response_model,
                max_retries=2,
                temperature=0.1,
                max_tokens=16000,
            )
            return _dump_llm(result)
        except Exception as e:
            last_err = e
            if "IncompleteOutput" not in type(e).__name__:
                raise
            print(f"{YELLOW}[instructor] max_tokens hit (trunc={trunc}) — retrying{RESET}")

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


def synthesize_legal_design(ollama, aggregated_result):
    """Synthesis step for large contracts."""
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

    # Force one language for the synthesis output, matching the source language
    # detected during the map-reduce (chunk) phase.
    lang_directive = _LANG_DIRECTIVE.get(_CURRENT_LANG, _LANG_DIRECTIVE[LANG_FR])

    # Retry with progressively truncated context on IncompleteOutput.
    truncations = [None, 12000, 6000, 3000]
    last_err = None
    result_dict = None
    for trunc in truncations:
        ctx_eff = ctx if trunc is None else ctx[:trunc]
        try:
            result = _instructor_client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": lang_directive + "\n\n" + LEGAL_DESIGN_CONTRACT_SYNTHESIS_PROMPT},
                    {"role": "user", "content": ctx_eff},
                ],
                response_model=ContractSynthesis,
                max_retries=2,
                temperature=0.1,
                max_tokens=16000,
            )
            result_dict = _dump_llm(result)
            break
        except Exception as e:
            last_err = e
            if "IncompleteOutput" not in type(e).__name__:
                raise
            print(f"{YELLOW}[instructor] synthesis max_tokens hit (trunc={trunc}) — retrying{RESET}")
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
    # Final normalization — defensive, guarantee alias-safe "from"/"to" edges
    try:
        result_dict = _dump_llm(ContractSynthesis.model_validate(result_dict))
    except Exception:
        pass  # Keep result_dict as-is on re-validation edge cases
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


async def async_legal_design_generate(ollama, user_text, retrieved, mode="contract", is_chunk=False, lawyer_focus=""):
    """Async wrapper for legal_design_generate."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, lambda: legal_design_generate(ollama, user_text, retrieved, mode, is_chunk, lawyer_focus)
    )


async def process_chunk(chunk, ollama, qd, global_glossary, filter_codes=None):
    """Process a single chunk with RAG and LLM."""
    retrieved = await async_retrieve(ollama, qd, chunk[:1000], top_k=3, filter_codes=filter_codes)
    chunk_with_glossary = f"{global_glossary}\n\nFRAGMENT:\n{chunk}" if global_glossary.strip() else chunk
    result = await async_legal_design_generate(
        ollama, chunk_with_glossary, retrieved, mode="contract", is_chunk=True
    )
    return result, retrieved


async def process_legal_design_async(ollama, qd, huge_text, mode="contract", chunk_size=3500, filter_codes=None, lawyer_focus=""):
    """Async Map-Reduce for Legal Design. Concept mode = direct call. Contract = parallel chunk + synthesize."""
    if mode == "concept":
        retrieved = await async_retrieve(ollama, qd, huge_text[:1200], top_k=3, filter_codes=filter_codes)
        result = await async_legal_design_generate(ollama, huge_text, retrieved, mode="concept", lawyer_focus=lawyer_focus)
        return result

    if len(huge_text) <= chunk_size * 1.2:
        retrieved = await async_retrieve(ollama, qd, huge_text[:1200], top_k=5, filter_codes=filter_codes)
        result = await async_legal_design_generate(ollama, huge_text, retrieved, mode="contract", lawyer_focus=lawyer_focus)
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
        return result

    chunks = chunk_document(huge_text, max_chars=chunk_size)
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
            return await process_chunk(chunk, ollama, qd, global_glossary, filter_codes)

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

    final = synthesize_legal_design(ollama, aggregated)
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


def process_legal_design(ollama, qd, huge_text, mode="contract", chunk_size=3500, filter_codes=None, lawyer_focus=""):
    """Sync wrapper for backward compatibility."""
    return asyncio.run(process_legal_design_async(
        ollama, qd, huge_text, mode, chunk_size, filter_codes, lawyer_focus
    ))


# ── 4. System prompts per mode ───────────────────────────────────────────
SIMPLIFY_PROMPT = """Tu es un assistant de Legal Design juridique.
On t'a fourni les articles RÉELS qui sont pertinents pour ce texte.
Tu dois t'appuyer UNIQUEMENT sur ces articles fournis (contexte) pour ta réponse.

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais (ou en anglais si le texte source est en
anglais). JAMAIS en chinois, japonais, coreen ou autre langue asiatique.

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

LANGUE ABSOLUE: Reponds UNIQUEMENT en francais (ou en anglais si le texte source est en
anglais). JAMAIS en chinois, japonais, coreen ou autre langue asiatique.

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

def chunk_document(text: str, max_chars: int = 3500, min_chars: int = 500) -> List[str]:
    """
    Split a large document into chunks, preferring natural boundaries:
    1. Article headers (ARTICLE X / Article X)
    2. Section headers (SECTION / CHAPITRE / TITRE)
    3. Paragraph breaks (\n\n)
    Falls back to sentence boundaries if no structure found.
    """
    if len(text) <= max_chars:
        return [text]

    chunks = []

    # Try to split on article/section boundaries first
    structure_pattern = _re.compile(
        r'(?=\n\s*(?:ARTICLE|Article|SECTION|CHAPITRE|TITRE|PARAGRAPHE)\s+[\dIVXLC-]+)',
        _re.IGNORECASE
    )
    sections = structure_pattern.split(text)

    current_chunk = ""
    for section in sections:
        if not section.strip():
            continue
        # If a single section is too long, split it further on paragraphs
        if len(section) > max_chars:
            if current_chunk:
                chunks.append(current_chunk.strip())
                current_chunk = ""
            paragraphs = section.split("\n\n")
            para_chunk = ""
            for p in paragraphs:
                if len(para_chunk) + len(p) > max_chars and para_chunk:
                    chunks.append(para_chunk.strip())
                    para_chunk = p
                else:
                    para_chunk = para_chunk + "\n\n" + p if para_chunk else p
            if para_chunk:
                chunks.append(para_chunk.strip())
        # If adding this section would exceed max, flush and start new
        elif len(current_chunk) + len(section) > max_chars and current_chunk:
            chunks.append(current_chunk.strip())
            current_chunk = section
        else:
            current_chunk = current_chunk + "\n" + section if current_chunk else section

    if current_chunk.strip():
        chunks.append(current_chunk.strip())

    # Merge tiny chunks (< min_chars) with previous
    merged = []
    for c in chunks:
        if merged and len(c) < min_chars:
            merged[-1] = merged[-1] + "\n" + c
        else:
            merged.append(c)

    # HARD LIMIT: no chunk may exceed max_chars. A single oversized paragraph
    # (no structure, no paragraph breaks) would otherwise survive as one giant
    # chunk and blow the LLM context. Split any remaining oversized chunk on
    # sentence boundaries, then on hard character boundaries as a last resort.
    final = []
    for c in merged:
        if len(c) <= max_chars:
            final.append(c)
            continue
        # Sentence-boundary split first
        sentences = _re.split(r'(?<=[.!?])\s+', c)
        buf = ""
        for s in sentences:
            if len(buf) + len(s) + 1 > max_chars and buf:
                final.append(buf)
                buf = s
            else:
                buf = buf + " " + s if buf else s
        if buf:
            final.append(buf)
    # Last-resort hard character split for any still-oversized fragment
    hard = []
    for c in final:
        while len(c) > max_chars:
            hard.append(c[:max_chars])
            c = c[max_chars:]
        if c:
            hard.append(c)
    return hard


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


def process_large_document(ollama, qd, huge_text, mode="simplify", chunk_size=3500, filter_codes=None):
    """
    Map-Reduce processing for large documents.
    1. MAP: process each chunk through RAG independently
    2. REDUCE: aggregate and deduplicate results
    """
    chunks = chunk_document(huge_text, max_chars=chunk_size)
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
            retrieved = retrieve(ollama, qd, chunk[:1000], top_k=3, filter_codes=filter_codes)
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
    """Generate LLM response. If is_chunk=True, use the chunk prompt (no diagrams)."""
    if is_chunk:
        prompt_template = CHUNK_SIMPLIFY_PROMPT
        # Build context
        context = ""
        if retrieved:
            for i, r in enumerate(retrieved, 1):
                context += f"[{r['code']} Art. {r['article']}]\n{r['text'][:1200]}\n\n"
        if not context:
            context = "Aucun article pertinent trouvé."
        system_content = prompt_template.replace("{context}", context)
        user_content = f"FRAGMENT À ANALYSER:\n{user_text}"
    else:
        prompt = SIMPLIFY_PROMPT if mode == "simplify" else VERIFY_PROMPT
        context = "ARTICLES DU CODE CIVIL PERTINENTS:\n"
        if retrieved:
            for i, r in enumerate(retrieved, 1):
                context += f"\n[{i}] {r['code']} Art. {r['article']}\n{r['text'][:1200]}\n"
        else:
            context += "\n(aucun article pertinent trouvé)\n"
        system_content = prompt
        user_content = f"CONTEXTE:\n{context}\n\nTEXTE À TRAITER:\n{user_text}"

    response = ollama.chat(
        model=MODEL,
        format="json",
        messages=[
            {"role": "system", "content": system_content},
            {"role": "user", "content": user_content},
        ],
    )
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

                if len(q_norm) < 20:
                    # Short quotes must match exactly
                    quote_valid = q_norm in art_norm
                    if not quote_valid:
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