"""Typed, versioned Contract Intermediate Representation (ContractIR v2).

Strict rule from docs/worldcc-library/ANALYSIS-LATEX.md:
- Zero presentation data (no colors, font sizes, TeX/HTML/Typst commands, or coordinates).
- Unresolved values are explicit states, never silent empty strings or guessed defaults.
- Every material fact, obligation, gate, and statute link carries verbatim provenance.
"""

from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field

SCHEMA_VERSION = "2.0.0"

VerificationState = Literal[
    "verified_contract",
    "verified_statute",
    "cited_unverified",
    "unbound",
    "unresolved",
]


class Party(BaseModel):
    role: str
    legal_name: str = ""
    domicile: str = ""
    clause_id: str = ""
    quote: str = ""


class Clause(BaseModel):
    id: str  # e.g. "C1", "C2"
    number: str  # e.g. "1", "2", "Annexe A"
    title: str
    text: str
    char_start: int = 0
    char_end: int = 0
    page: Optional[int] = None


class Evidence(BaseModel):
    kind: Literal["contract", "statute"]
    label: str  # e.g. "Cl. 2" or "CO art. 404"
    clause_id: str = ""
    code: str = ""
    article: str = ""
    quote: str = ""
    official_url: str = ""
    version_date: str = ""
    state: VerificationState = "verified_contract"


class MoneyTerm(BaseModel):
    label: str
    amount_display: str  # e.g. "85 000 CHF HT" or "30 %"
    kind: Literal["amount", "percent", "cap", "penalty"] = "amount"
    currency: str = ""
    tax_basis: str = ""  # e.g. "hors TVA", "HT", "TTC"
    note: str = ""
    trigger: str = ""
    clause_id: str = ""
    quote: str = ""
    state: VerificationState = "verified_contract"


class TimeTerm(BaseModel):
    label: str
    value_display: str  # e.g. "20 jours ouvrables", "24 heures", "3 ans"
    kind: Literal["deadline", "duration", "milestone", "notice"] = "deadline"
    trigger_event: str = ""
    note: str = ""
    resolved: bool = True
    clause_id: str = ""
    quote: str = ""
    state: VerificationState = "verified_contract"


class DecisionGate(BaseModel):
    title: str
    question: str
    if_true: str
    if_false: str
    silence_rule: str = ""
    exception: str = ""
    clause_id: str = ""
    quote: str = ""
    state: VerificationState = "verified_contract"


class Obligation(BaseModel):
    actor: str
    topic: str
    action: str
    deadline: str = ""
    remedy_on_breach: str = ""
    clause_id: str = ""
    quote: str = ""
    statutes: List[Evidence] = Field(default_factory=list)
    state: VerificationState = "verified_contract"


class RiskItem(BaseModel):
    label: str
    severity: Literal["high", "medium", "low"] = "medium"
    detail: str = ""
    deadline: str = ""
    clause_id: str = ""


class SectionBrief(BaseModel):
    id: str
    number: int
    chapter: str  # e.g. "01 · Le cadre", "02 · Les obligations", "03 · Fin & recours"
    title: str
    summary: str
    key_points: List[str] = Field(default_factory=list)
    clause_ids: List[str] = Field(default_factory=list)
    statutes: List[Evidence] = Field(default_factory=list)
    unbound_notes: List[str] = Field(default_factory=list)


class AuditRecord(BaseModel):
    document_sha256: str = ""
    model: str = ""
    execution_mode: Literal["local", "cloud", "replay"] = "replay"
    jurisdiction: str = "CH"
    corpus_version: str = "Fedlex CH 2025-2026"
    verified_contract_claims: int = 0
    verified_statutes: int = 0
    unbound_claims: int = 0
    template_placeholders: int = 0
    edits: List[dict] = Field(default_factory=list)


class ContractIR(BaseModel):
    schema_version: str = SCHEMA_VERSION
    doc_id: str
    language: str = "fr"
    jurisdiction: str = "CH"
    governing_law: str = ""
    forum: str = ""
    title: str
    reader_question: str
    executive_answer: str
    status: Literal["draft_template", "review_ready", "lawyer_approved"] = "review_ready"
    template_placeholders: int = 0
    parties: List[Party] = Field(default_factory=list)
    clauses: List[Clause] = Field(default_factory=list)
    money_terms: List[MoneyTerm] = Field(default_factory=list)
    time_terms: List[TimeTerm] = Field(default_factory=list)
    decision_gates: List[DecisionGate] = Field(default_factory=list)
    obligations: List[Obligation] = Field(default_factory=list)
    risks: List[RiskItem] = Field(default_factory=list)
    sections: List[SectionBrief] = Field(default_factory=list)
    statutes: List[Evidence] = Field(default_factory=list)
    unresolved_notes: List[str] = Field(default_factory=list)
    audit: AuditRecord = Field(default_factory=AuditRecord)
