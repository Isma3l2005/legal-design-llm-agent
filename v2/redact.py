"""Local Swiss PII & Party Anonymizer / Re-hydrator (art. 321 CP / art. 13 LLCA).

Masks client names, party entities, IBANs, Swiss UIDs (CHE-...), emails, and
phone numbers locally before sending text to any remote LLM, then restores them
deterministically into ContractIR before verification and rendering.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Tuple

from v2.schema import ContractIR

_IBAN_RE = re.compile(r"\bCH\d{2}\s?(?:[0-9A-Za-z]{4}\s?){3,5}[0-9A-Za-z]{1,4}\b")
_UID_RE = re.compile(r"\bCHE[-‑\s]?\d{3}\.\d{3}\.\d{3}\b", re.I)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+41|0041|0)\s?\d{2}\s?\d{3}\s?\d{2}\s?\d{2}\b")
_PARTY_ENTITY_RE = re.compile(
    r"(?:Entre|et|en pr[ée]sence de)\s+([A-ZÀ-Ý][A-Za-zÀ-ÿ0-9&'’.\-\s]{2,65}?"
    r"(?:\b(?:SA|Sàrl|AG|GmbH|SAS|SARL|SNC|Inc\.|Ltd\.?)\b)?)"
    r"(?=\s*,\s*(?:sise?|domicili[ée]e?|soci[ée]t[ée]|ayant|ci-apr[èe]s|d[ée]sign[ée]))",
    re.I,
)


@dataclass
class RedactionMap:
    token_to_real: Dict[str, str] = field(default_factory=dict)
    real_to_token: Dict[str, str] = field(default_factory=dict)

    def add(self, real: str, prefix: str) -> str:
        clean = re.sub(r"\s+", " ", (real or "").strip())
        if not clean or len(clean) < 3:
            return real
        if clean in self.real_to_token:
            return self.real_to_token[clean]
        idx = sum(1 for k in self.token_to_real if k.startswith(f"[{prefix}_")) + 1
        token = f"[{prefix}_{idx}]"
        self.token_to_real[token] = clean
        self.real_to_token[clean] = token
        return token


def redact_contract_text(text: str) -> Tuple[str, RedactionMap]:
    """Anonymize sensitive Swiss client identifiers locally."""
    rmap = RedactionMap()
    out = str(text or "")

    for m in _PARTY_ENTITY_RE.finditer(out):
        entity = m.group(1).strip()
        if entity and not entity.startswith("["):
            rmap.add(entity, "ENTITE")

    for rx, prefix in (
        (_IBAN_RE, "IBAN"),
        (_UID_RE, "IDE"),
        (_EMAIL_RE, "EMAIL"),
        (_PHONE_RE, "TEL"),
    ):
        for m in rx.finditer(out):
            rmap.add(m.group(0), prefix)

    # Replace longest real strings first so substrings don't collide
    for real in sorted(rmap.real_to_token, key=len, reverse=True):
        tok = rmap.real_to_token[real]
        out = out.replace(real, tok)
    return out, rmap


def restore_text(text: str, rmap: RedactionMap) -> str:
    out = str(text or "")
    for tok, real in rmap.token_to_real.items():
        out = out.replace(tok, real)
    return out


def restore_ir(ir: ContractIR, rmap: RedactionMap) -> ContractIR:
    """Restore masked entities deterministically across a ContractIR payload."""
    if not rmap.token_to_real:
        return ir

    def _walk(obj):
        if isinstance(obj, str):
            return restore_text(obj, rmap)
        if isinstance(obj, list):
            return [_walk(x) for x in obj]
        if isinstance(obj, dict):
            return {k: _walk(v) for k, v in obj.items()}
        return obj

    restored_dict = _walk(ir.model_dump())
    return ContractIR.model_validate(restored_dict)
