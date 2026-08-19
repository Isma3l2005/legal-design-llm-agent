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


class Section(BaseLLMModel):
    title: str
    text: str
    key_points: List[str] = Field(default_factory=list)


class RiskChip(BaseLLMModel):
    label: str
    level: str = Field(default="medium", pattern="^(low|medium|high)$")
    deadline: Optional[str] = None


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


class ContractSynthesis(BaseLLMModel):
    mode: str = "contract"
    title: str
    subtitle: str = "Analyse simplifiée — vue pour le client"
    summary: str
    sections: List[Section]
    risk_chips: List[RiskChip] = Field(default_factory=list)
    overview_flowchart: Optional[OverviewFlowchart] = None
    visuals: List[VisualSpec] = Field(default_factory=list)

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


# ── Audit Models ────────────────────────────────────────────────────────────

class Citation(BaseLLMModel):
    code: str
    article: str
    exact_quote_from_context: Optional[str] = None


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
