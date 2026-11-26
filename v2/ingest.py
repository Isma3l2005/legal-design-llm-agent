"""Document ingestion, per-page extraction, scan detection & clause indexing for v2.

Supports PDF, DOCX, TXT, and MD inputs. Preserves exact 1-based PDF page numbers
and character offsets on every Clause so the split-pane reviewer can jump
directly to the governing passage and flag scanned pages / blank templates.
"""

from __future__ import annotations

import hashlib
import io
import re
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple
from xml.etree import ElementTree as ET

from pypdf import PdfReader

from v2.schema import Clause

_CLAUSE_HEADING_RE = re.compile(
    r"^(?:[ \t]*)(?:"
    r"(?:ARTICLE|Article|Art\.?|Chiffre)\s+(\d+(?:\.\d+)?)\s*(?:[—–\-:.]\s*)?([^\n]*)"
    r"|"
    r"(\d{1,2})\.\s+([A-ZÀ-Ý][^\n]{2,90})"
    r"|"
    r"([IVX]{1,4})\.\s+([A-ZÀ-Ý][^\n]{2,80})"
    r"|"
    r"(Annexe\s+[A-Z0-9]+|Avenant(?:\s+n°?\s*\d+)?)\s*(?:[—–\-:.]\s*)?([^\n]*)"
    r")",
    re.MULTILINE,
)

_PLACEHOLDER_RE = re.compile(
    r"\[[A-ZÀ-Ý0-9_\s/'’\-]{3,45}\]|\{\{[A-Za-z0-9_\s\-]{2,40}\}\}|_{4,}"
)

_PROMPT_INJECTION_PATTERNS = (
    r"ignore\s+(?:all\s+)?previous\s+instructions",
    r"ignorez\s+(?:toutes?\s+)?les\s+instructions",
    r"system\s+prompt",
    r"mark\s+this\s+(?:contract\s+)?as\s+compliant",
    r"marque[rz]?\s+ce\s+contrat\s+comme\s+conforme",
    r"disregard\s+earlier\s+rules",
)

_SWISS_MARKERS = re.compile(
    r"\b(?:CHF|Fr\.|francs?\s+suisses?|droit\s+suisse|Code\s+des\s+obligations|"
    r"Code\s+civil\s+suisse|n?LPD|PFPDT|LSFin|FinSA|LCD|for\s+(?:exclusif\s+)?[àa]\s+"
    r"(?:Lausanne|Gen[èe]ve|Zurich|Berne|B[âa]le|Fribourg|Neuch[âa]tel|Vaud|Valais)|"
    r"canton\s+de\s+Vaud|art\.\s*\d+[a-z]?\s+CO)\b",
    re.I,
)

_FRENCH_MARKERS = re.compile(
    r"\b(?:Code\s+de\s+commerce|L[ée]gifrance|Cour\s+de\s+cassation|"
    r"Code\s+civil(?:\s+fran[çc]ais)?|article\s+L\.\s*\d|tribunal\s+de\s+commerce\s+de\s+Paris|"
    r"CNIL|RGPD)\b",
    re.I,
)


@dataclass
class IngestedDocument:
    doc_id: str
    title: str
    text: str
    sha256: str
    language: str
    jurisdiction_hint: str
    clauses: List[Clause]
    page_count: int = 1
    scanned_pages: List[int] = field(default_factory=list)
    ocr_pages: List[int] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    template_placeholders: int = 0
    prompt_injection_hits: List[str] = field(default_factory=list)


def _fold(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", str(s or "").lower()) if unicodedata.category(c) != "Mn"
    )


def count_placeholders(text: str) -> int:
    return len(_PLACEHOLDER_RE.findall(text or ""))


def detect_prompt_injections(text: str) -> List[str]:
    hits: List[str] = []
    for pat in _PROMPT_INJECTION_PATTERNS:
        m = re.search(pat, text or "", re.I)
        if m:
            hits.append(m.group(0))
    return hits


def detect_language(text: str) -> str:
    sample = _fold((text or "")[:4000])
    fr_hits = len(
        re.findall(r"\b(?:contrat|article|clause|entre|obligations|paiement|resiliation|droit|parties)\b", sample)
    )
    en_hits = len(
        re.findall(r"\b(?:agreement|whereas|hereinafter|shall|party|parties|liability|governing|law)\b", sample)
    )
    if en_hits > fr_hits + 2:
        return "en"
    return "fr"


def detect_jurisdiction_hint(text: str) -> str:
    sample = (text or "")[:12000]
    ch = len(_SWISS_MARKERS.findall(sample))
    fr = len(_FRENCH_MARKERS.findall(sample))
    if ch > 0 and ch >= fr:
        return "CH"
    if fr > ch:
        return "FR"
    return "CH"


def _infer_title(text: str, filename: str = "") -> str:
    for ln in (text or "").splitlines()[:10]:
        s = re.sub(r"\s+", " ", ln).strip(" \t—–-•")
        if len(s) >= 8 and not s.startswith("[") and "fictif" not in s.lower():
            return s[:160]
    if filename:
        return Path(filename).stem.replace("_", " ").replace("-", " ").strip().capitalize()
    return "Document contractuel"


def _extract_docx_bytes(raw: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: List[str] = []
    for p in root.iter():
        if p.tag.endswith("}p"):
            texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _ocr_pdf_pages(raw: bytes, pages_1based: List[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    if not pages_1based:
        return out
    try:
        from pdf2image import convert_from_path
        import pytesseract
    except Exception:
        return out

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp:
        tmp.write(raw)
        tmp.flush()
        for pg in pages_1based:
            try:
                imgs = convert_from_path(tmp.name, first_page=pg, last_page=pg, dpi=200)
                if imgs:
                    txt = (pytesseract.image_to_string(imgs[0], lang="fra") or "").strip()
                    if txt:
                        out[pg] = txt
            except Exception:
                continue
    return out


def _extract_pdf_bytes(raw: bytes, run_ocr: bool = True) -> Tuple[str, List[Tuple[int, int, int]], int, List[int], List[int], List[str]]:
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted:
        raise ValueError("Ce PDF est protégé par mot de passe et ne peut pas être lu.")
    page_count = len(reader.pages)
    page_texts: List[str] = []
    scanned_pages: List[int] = []
    warnings: List[str] = []

    for idx, page in enumerate(reader.pages, 1):
        txt = (page.extract_text() or "").strip()
        if len(txt) < 40:
            scanned_pages.append(idx)
        page_texts.append(txt)

    ocr_pages: List[int] = []
    if scanned_pages and run_ocr:
        ocr_map = _ocr_pdf_pages(raw, scanned_pages)
        for pg, ocr_txt in ocr_map.items():
            page_texts[pg - 1] = ocr_txt
            ocr_pages.append(pg)

    still_empty = [pg for pg in scanned_pages if len(page_texts[pg - 1]) < 40]
    if still_empty:
        warnings.append(
            f"Pages numérisées ou pauvres en texte ({', '.join(map(str, still_empty))}) : "
            "vérifiez qu'aucune annexe scannée n'a été omise."
        )
    if ocr_pages:
        warnings.append(f"OCR exécuté sur les pages {', '.join(map(str, ocr_pages))}.")

    offsets: List[Tuple[int, int, int]] = []
    parts: List[str] = []
    cursor = 0
    for idx, pt in enumerate(page_texts, 1):
        if idx > 1:
            parts.append("\n\n")
            cursor += 2
        start = cursor
        parts.append(pt)
        cursor += len(pt)
        offsets.append((idx, start, cursor))

    return "".join(parts).strip(), offsets, page_count, scanned_pages, ocr_pages, warnings


def _page_for_offset(pos: int, page_offsets: List[Tuple[int, int, int]]) -> Optional[int]:
    if not page_offsets:
        return 1
    for pg, start, end in page_offsets:
        if start <= pos <= end:
            return pg
    return page_offsets[-1][0]


def parse_contract_clauses(
    text: str, page_offsets: Optional[List[Tuple[int, int, int]]] = None
) -> List[Clause]:
    src = str(text or "")
    matches = list(_CLAUSE_HEADING_RE.finditer(src))
    clauses: List[Clause] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(src)
        num = (m.group(1) or m.group(3) or m.group(5) or m.group(7) or "").strip()
        title = re.sub(
            r"\s+",
            " ",
            (m.group(2) or m.group(4) or m.group(6) or m.group(8) or "").strip(),
        )
        body = src[m.end() : end].strip()
        if not num and not body:
            continue
        clauses.append(
            Clause(
                id=f"C{len(clauses) + 1}",
                number=num or str(len(clauses) + 1),
                title=title,
                text=body,
                char_start=m.start(),
                char_end=end,
                page=_page_for_offset(m.start(), page_offsets or []),
            )
        )

    # Fallback: if an unnumbered document has no recognized headings, split by major blocks
    if not clauses and src.strip():
        blocks = [b.strip() for b in re.split(r"\n{2,}", src.strip()) if len(b.strip()) >= 30]
        cursor = 0
        for idx, blk in enumerate(blocks[:30], 1):
            pos = src.find(blk, cursor)
            pos = pos if pos >= 0 else cursor
            end = pos + len(blk)
            cursor = end
            first_line = blk.splitlines()[0][:70]
            clauses.append(
                Clause(
                    id=f"C{idx}",
                    number=str(idx),
                    title=first_line,
                    text=blk,
                    char_start=pos,
                    char_end=end,
                    page=_page_for_offset(pos, page_offsets or []),
                )
            )
    return clauses


def ingest_bytes(
    raw: bytes,
    filename: str = "contract.txt",
    run_ocr: bool = True,
) -> IngestedDocument:
    ext = Path(filename or "contract.txt").suffix.lower()
    page_offsets: List[Tuple[int, int, int]] = []
    page_count = 1
    scanned_pages: List[int] = []
    ocr_pages: List[int] = []
    warnings: List[str] = []

    if ext == ".pdf":
        text, page_offsets, page_count, scanned_pages, ocr_pages, warnings = _extract_pdf_bytes(
            raw, run_ocr=run_ocr
        )
    elif ext == ".docx":
        text = _extract_docx_bytes(raw)
    else:
        text = ""
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
            try:
                text = raw.decode(enc).strip()
                break
            except UnicodeDecodeError:
                continue
        if not text:
            text = raw.decode("utf-8", "replace").strip()

    if not text or len(text.strip()) < 20:
        raise ValueError("Le document ne contient pas assez de texte exploitable.")

    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    stem = re.sub(r"[^a-z0-9\-]+", "-", Path(filename or "doc").stem.lower()).strip("-") or "doc"
    doc_id = f"{stem[:36]}-{sha[:6]}"
    title = _infer_title(text, filename)
    lang = detect_language(text)
    jur = detect_jurisdiction_hint(text)
    clauses = parse_contract_clauses(text, page_offsets=page_offsets)
    placeholders = count_placeholders(text)
    injections = detect_prompt_injections(text)

    if placeholders > 0:
        warnings.append(
            f"Modèle non complété ({placeholders} champ(s) à remplir) — document non signable en l'état."
        )
    if injections:
        warnings.append(
            "Instruction suspecte détectée dans le texte source — traitée strictement comme texte brut."
        )

    return IngestedDocument(
        doc_id=doc_id,
        title=title,
        text=text,
        sha256=sha,
        language=lang,
        jurisdiction_hint=jur,
        clauses=clauses,
        page_count=page_count,
        scanned_pages=scanned_pages,
        ocr_pages=ocr_pages,
        warnings=warnings,
        template_placeholders=placeholders,
        prompt_injection_hits=injections,
    )


def ingest_text(text: str, filename: str = "contract.txt") -> IngestedDocument:
    return ingest_bytes((text or "").encode("utf-8"), filename=filename, run_ocr=False)
