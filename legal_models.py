"""
Pydantic models for Legal Design Agent — Phase 1 Bulletproof Core.
All models validate at the LLM boundary; serialization is alias-safe
(flowchart edges use "from"/"to" keys, renderer-compatible).
"""
from typing import List, Optional, Dict, Any
from pydantic import (
    BaseModel,
    Field,
    field_validator,
    model_validator,
    ConfigDict,
    AliasChoices,
)


class BaseLLMModel(BaseModel):
    model_config = ConfigDict(
        extra="ignore",
        populate_by_name=True,
    )


# Claim kinds that assert a legal effect DERIVED FROM LAW. These MUST carry
# sources — the schema refuses an unsourced legal rule. montant/duree/
# condition often restate CONTRACT facts (a two-year term, a 100 000 € cap)
# whose basis is the contract text itself, not a corpus article, so they may
# stay unsourced (rendered unverified); same for "risque" (judgment).
LEGAL_EFFECT_KINDS = {"obligation", "interdiction"}


class Claim(BaseLLMModel):
    """One atomic legal statement with its evidence. `sources` are span ids
    ([L1]..[Ln] law articles) resolved by grounding.ground_claims(); `quote`
    is a verbatim copy from the cited article. A claim stating a legal RULE
    (obligation, interdiction) MUST carry at least one source — the schema
    refuses an unsourced legal rule. Contract-fact claims (montant/duree/
    condition restating the contract's own terms) and judgment ("risque")
    may stay unsourced; they render visibly unverified."""
    text: str = Field(min_length=3)
    sources: List[str] = Field(default_factory=list)
    quote: Optional[str] = None
    kind: Optional[str] = Field(
        default=None,
        pattern="^(obligation|interdiction|duree|montant|condition|risque)$",
    )
    # Set by grounding.ground_claims() AFTER generation (never trusted from
    # the LLM — ground_claims overwrites them): supported = the quote verified
    # against the cited article; cited = human-readable article refs for the
    # renderer's per-section basis line.
    supported: Optional[bool] = None
    cited: List[str] = Field(default_factory=list)
    # P3 audit trail — set by grounding.ground_claims() when a claim's
    # evidence had to be repaired: {"action": "rebind", ...} when the quote
    # verified against a DIFFERENT span than cited (sources rewritten), or
    # {"action": "downgrade", "failed_sources": [...], "failed_kind": ...}
    # when nothing verified and the claim was declassified to unverified.
    repair: Optional[Dict[str, Any]] = None

    @field_validator("sources")
    @classmethod
    def _norm_sources(cls, v):
        return [str(s).strip().upper() for s in (v or []) if str(s).strip()][:4]

    @field_validator("text", "quote")
    @classmethod
    def _clean_text(cls, v):
        return " ".join(str(v or "").split())

    @model_validator(mode="after")
    def _legal_effect_needs_sources(self):
        # Claims asserting a legal EFFECT must cite; "risque"/None claims are
        # client-facing judgment and may stay unsourced (they render
        # visibly unverified instead of being refused).
        if self.kind in LEGAL_EFFECT_KINDS and not self.sources:
            raise ValueError(
                f"claim of kind '{self.kind}' states a legal effect and must "
                f"carry at least one source span id (['L1', ...])"
            )
        return self

    @model_validator(mode="after")
    def _sources_need_quotes(self):
        # Grounding by construction (2026-08-30 tightening): a claim citing
        # span ids MUST carry its verbatim quote. Without one the citation
        # can never verify — observed live: a run where 19/23 claims cited
        # spans with EMPTY quotes, all unverifiable noise. Instructor's
        # retry loop then pushes the model to either copy the quote from
        # the cited [L] article or drop the sources.
        if self.sources and not (self.quote or "").strip():
            raise ValueError(
                "claim citing source spans must carry its verbatim quote "
                "(copied MOT POUR MOT from the cited [L] article)"
            )
        return self


class Section(BaseLLMModel):
    title: str
    text: str
    key_points: List[str] = Field(default_factory=list)
    # Evidence-bound claims (schema v2): sections are lists of claims, each
    # carrying its span ids and one verbatim quote, so grounding exists by
    # construction and claim-level verification comes for free.
    claims: List[Claim] = Field(default_factory=list)

    @field_validator("claims")
    @classmethod
    def cap_claims(cls, v):
        return v[:6]


class RiskChip(BaseLLMModel):
    label: str
    level: str = Field(default="medium", pattern="^(low|medium|high)$")
    deadline: Optional[str] = None
    # Evidence binding (P1): chips should name the spans that justify them.
    # Optional at the schema level so generation never hard-fails; the prompt
    # asks for them and the renderer shows them when present.
    sources: List[str] = Field(default_factory=list)
    basis: Optional[str] = None
    # Resolved by ground_claims(): readable article refs for the chip row.
    basis_refs: List[str] = Field(default_factory=list)


class FlowchartNode(BaseLLMModel):
    id: str
    label: str
    role: str = Field(default="action", pattern="^(action|party|outcome|question)$")


class FlowchartEdge(BaseLLMModel):
    # "from"/"to" are Python keywords: accept both alias and field name on
    # validation, but ALWAYS serialize with the SVG-renderer keys.
    from_node: str = Field(
        validation_alias=AliasChoices("from", "from_node"),
        serialization_alias="from",
    )
    to_node: str = Field(
        validation_alias=AliasChoices("to", "to_node"),
        serialization_alias="to",
    )
    label: str = ""


class OverviewFlowchart(BaseLLMModel):
    nodes: List[FlowchartNode]
    edges: List[FlowchartEdge]

    @model_validator(mode="after")
    def _clean_edges(self):
        ids = {n.id for n in self.nodes}
        self.edges = [
            e for e in self.edges
            if e.from_node in ids and e.to_node in ids
        ]
        return self


class VisualSpec(BaseLLMModel):
    type: str = Field(
        description="One of: flowchart, timeline, risk_matrix, table, org_chart, decision_tree, checklist, waterfall, obligation_matrix, tree, layers, pyramid, quadrant, state, process, swimlane, gantt, nested"
    )
    anchor: int = Field(default=1, ge=1)
    priority: int = Field(default=1, ge=1, le=9)
    why: Optional[str] = None
    spec: Dict[str, Any]


# ── Audit Models ────────────────────────────────────────────────────────────

class Citation(BaseLLMModel):
    code: str
    article: str
    exact_quote_from_context: Optional[str] = None


class ContractSynthesis(BaseLLMModel):
    mode: str = "contract"
    title: str
    subtitle: str = "Analyse simplifiée — vue pour le client"
    summary: str
    sections: List[Section]
    risk_chips: List[RiskChip] = Field(default_factory=list)
    overview_flowchart: Optional[OverviewFlowchart] = None
    visuals: List[VisualSpec] = Field(default_factory=list)
    # Firewall hook (P0): the generator emits claims with span ids; the
    # pipeline derives these citations from the VERIFIED claim/source/quote
    # pairs (grounding.ground_claims) and app.py runs the 3-check firewall
    # over them exactly like procedure mode. On the schema so old payloads
    # replay unchanged and future paths can emit citations directly.
    citations: List[Citation] = Field(default_factory=list)

    @field_validator("visuals")
    @classmethod
    def validate_visual_types(cls, v):
        valid_types = {
            "flowchart", "timeline", "risk_matrix", "table",
            "org_chart", "decision_tree", "checklist", "waterfall",
            "obligation_matrix",
            "tree", "layers", "pyramid", "quadrant", "state",
            "process", "swimlane", "gantt", "nested",
        }
        for visual in v:
            if visual.type not in valid_types:
                raise ValueError(f"Invalid visual type: {visual.type}")
        return v[:6]

    @field_validator("sections")
    @classmethod
    def cap_sections(cls, v):
        return v[:8]

    @model_validator(mode="after")
    def _cap_overview(self):
        if self.overview_flowchart:
            self.overview_flowchart.nodes = self.overview_flowchart.nodes[:12]
            ids = {n.id for n in self.overview_flowchart.nodes}
            self.overview_flowchart.edges = [
                e for e in self.overview_flowchart.edges
                if e.from_node in ids and e.to_node in ids
            ][:24]
        return self


class ChunkResult(BaseLLMModel):
    mode: str = "contract"
    summary: str
    sections: List[Section] = Field(default_factory=list)
    risk_chips: List[RiskChip] = Field(default_factory=list)


class ConceptExplanation(BaseLLMModel):
    mode: str = "concept"
    title: str
    subtitle: str = "Explication pour un non-juriste"
    concept_explanation: str
    key_points: List[str]
    visual: Optional[VisualSpec] = None
    related_articles: List[Dict[str, Any]] = Field(default_factory=list)


# ── Procedure mode (decision tree grounded in retrieved law) ────────────────

class ProcedureNode(BaseLLMModel):
    id: str
    label: str
    kind: str = Field(pattern="^(question|outcome)$")
    # Legal effect of an outcome node; None on question nodes.
    outcome: Optional[str] = Field(
        default=None,
        pattern="^(prohibition|obligation|right|no_obligation)$",
    )
    citations: List[Citation] = Field(default_factory=list)

    @field_validator("label")
    @classmethod
    def cap_label(cls, v):
        # The prompt says <= 100 chars; with auto_height the node fits 6
        # wrapped lines. 80 cut article references off question labels
        # ("… au sens de l'article 7.1" -> "… au sens de l'article ?").
        # Enforce here, at a word boundary, because models drift.
        v = " ".join(str(v or "").split())
        if len(v) <= 100:
            return v
        cut = v.rfind(" ", 60, 101)
        v = v[:cut] if cut > 0 else v[:100]
        # A label that ends on a dangling connector reads broken ("... ni de").
        # Pop trailing connectors; the label stays a complete phrase.
        _DANGLING = {"de", "du", "la", "le", "les", "des", "et", "ni", "ou",
                     "en", "au", "aux", "un", "une", "d'", "l'", "s'", "à",
                     "par", "sur", "dans", "pour"}
        words = v.split()
        while len(words) > 2 and words[-1].lower() in _DANGLING:
            words.pop()
        return " ".join(words)

    @model_validator(mode="after")
    def _question_mark(self):
        # A question node cut short must still read as a question; outcome
        # labels are untouched (kind is validated after label, so this lives
        # here, not in cap_label).
        if self.kind == "question" and not self.label.endswith("?"):
            self.label = self.label.rstrip(" .,;:") + " ?"
        return self


class ProcedureAnalysis(BaseLLMModel):
    """A compliance decision procedure: yes/no questions leading to outcomes,
    every outcome carrying its legal basis. The renderer draws this as a
    decision tree; the firewall checks the citations against retrieval."""
    mode: str = "procedure"
    title: str
    subtitle: str = "Procédure décisionnelle — fondée sur les textes cités"
    question: str = ""  # the fact-pattern question the tree answers
    nodes: List[ProcedureNode]
    edges: List[FlowchartEdge]
    notes: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _clean_tree(self):
        self.nodes = self.nodes[:14]
        ids = {n.id for n in self.nodes}
        self.edges = [
            e for e in self.edges
            if e.from_node in ids and e.to_node in ids
        ][:26]
        # One branch, one label: a question emitting two "Non" edges (model
        # drift) makes the tree unreadable — whichever box you follow, the
        # label may belong to the other arrow. Keep the first edge per
        # (source, label) pair; later duplicates are dropped outright.
        seen_branch = set()
        kept = []
        for e in self.edges:
            key = (e.from_node, (e.label or "").strip().lower())
            if key in seen_branch:
                continue
            seen_branch.add(key)
            kept.append(e)
        self.edges = kept
        # Every node must be reachable from the root (the first node): an
        # unreachable node layers at the top and reads as a floating box.
        if self.nodes:
            children = {}
            for e in self.edges:
                children.setdefault(e.from_node, []).append(e.to_node)
            reach = {self.nodes[0].id}
            stack = [self.nodes[0].id]
            while stack:
                cur = stack.pop()
                for ch in children.get(cur, []):
                    if ch not in reach:
                        reach.add(ch)
                        stack.append(ch)
            self.nodes = [n for n in self.nodes if n.id in reach]
        # Grounding is the product. A tree where no outcome cites anything is
        # a drawing of the model's memory, and must not validate.
        outcomes = [n for n in self.nodes if n.kind == "outcome"]
        if not outcomes:
            raise ValueError("procedure tree has no outcome node")
        if not any(n.citations for n in outcomes):
            raise ValueError("no outcome carries a citation")
        # Questions never cite (the question rests on the fact pattern, the
        # citation lives on the outcome it leads to).
        for n in self.nodes:
            if n.kind == "question":
                n.citations = []
        return self

    @field_validator("notes")
    @classmethod
    def cap_notes(cls, v):
        return [n for n in v if n and str(n).strip()][:4]


class AuditResult(BaseLLMModel):
    summary: str
    sections: List[Dict[str, Any]] = Field(default_factory=list)
    visual: Optional[Dict[str, Any]] = None
    citations: List[Citation] = Field(default_factory=list)
    legal_alerts: List[str] = Field(default_factory=list)


class MasterReview(BaseLLMModel):
    executive_summary: str
    master_diagram: Optional[Dict[str, Any]] = None
    risk_matrix: List[Dict[str, Any]] = Field(default_factory=list)


class VerifyResult(BaseLLMModel):
    verdict: str = Field(
        pattern="^(CONFORME|NON CONFORME|PARTIELLEMENT CONFORME|VÉRIFICATION IMPOSSIBLE)$"
    )
    explanation: str
    evidence: List[Dict[str, Any]] = Field(default_factory=list)
    citations: List[Dict[str, Any]] = Field(default_factory=list)


class AggregatedResult(BaseLLMModel):
    summaries: List[str] = Field(default_factory=list)
    sections: List[Section] = Field(default_factory=list)
    risk_chips: List[RiskChip] = Field(default_factory=list)
    chunk_count: int = 0
    errors: int = 0
    doc_title: str = "Document juridique"
    retrieved_articles: List[Dict[str, Any]] = Field(default_factory=list)


def dump_model(model: BaseModel) -> Dict[str, Any]:
    """
    Serialize a validated Pydantic model in a renderer-safe way.
    by_alias=True is mandatory: FlowchartEdge serializes from_node/to_node
    back to the "from"/"to" keys the SVG renderer expects.
    """
    return model.model_dump(mode="json", by_alias=True)
