"""Zero-dependency stdlib HTTP server for the v2 Split-Pane Lawyer Review Workspace.

Launch:
    PYTHONPATH=. .venv/bin/python -m v2.web.server

Endpoints:
    GET  /                       -> v2/web/index.html
    GET  /api/ir                 -> Validated ContractIR JSON
    POST /api/ir/edit            -> Apply field edit, append immutable audit entry, save edited JSON
    POST /api/ir/reset           -> Restore pristine active IR
    GET  /api/samples            -> List available samples and analyzed runs
    POST /api/samples/load       -> Switch active sample or run safely
    POST /api/analyze            -> Extract, anonymize (optional), verify & persist a new ContractIR
    GET  /api/source             -> Stream original contract file (inline or ?download=1)
    GET  /api/source/meta        -> Metadata & URLs for the original contract file
    GET  /api/corpus/search?q=.. -> Live Swiss Fedlex SQLite FTS5 search
    GET  /api/corpus/article     -> Exact Swiss article lookup (?code=CO&article=404)
    GET  /api/corpus/stats       -> Swiss Fedlex corpus statistics
    GET  /api/export/typst       -> Compile fresh Typst PDF directly from active ContractIR
"""

from __future__ import annotations

import argparse
import base64
import binascii
import copy
import hashlib
import json
import re
import tempfile
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Type, Union
from urllib.parse import parse_qs, quote, urlparse

from pydantic import ValidationError

from v2.corpus import SwissCorpusDB, short_label
from v2.schema import ContractIR

ROOT = Path(__file__).resolve().parent.parent.parent
WEB_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = WEB_DIR / "index.html"
SAMPLES_DIR = ROOT / "v2" / "samples"
RUNS_DIR = SAMPLES_DIR / "runs"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "contrats-test-fixtures"
DEFAULT_IR_PATH = SAMPLES_DIR / "mandat_suisse_ir.json"
DEFAULT_EDITED_PATH = SAMPLES_DIR / "mandat_suisse_ir_edited.json"

ALLOWED_ENGINES = ("typst",)
ALLOWED_JURISDICTIONS = frozenset({"CH", "FR", "CONTRACT_ONLY", "ALL"})
ALLOWED_SOURCE_EXTS = frozenset({".pdf", ".docx", ".txt", ".md"})
IMMUTABLE_ROOT_FIELDS = frozenset({"audit", "clauses", "schema_version", "doc_id"})

MAX_DEFAULT_BODY_BYTES = 2_000_000
MAX_ANALYZE_BODY_BYTES = 25_000_000
MAX_ANALYZE_RAW_BYTES = 20_000_000

_PATH_TOKEN_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)|\[(\d+)\]")
_EXACT_ART_RE = re.compile(
    r"^\s*(?:art(?:icle)?\.?\s*)?([0-9]+[a-zA-Z]?)\s+(co|cc|lpd|nlpd|lcd|lsfin)\s*$"
    r"|^\s*(co|cc|lpd|nlpd|lcd|lsfin)\s+(?:art(?:icle)?\.?\s*)?([0-9]+[a-zA-Z]?)\s*$",
    re.IGNORECASE,
)
_DATA_URL_PREFIX_RE = re.compile(r"^data:[^;]+;base64,", re.IGNORECASE)

PathSegment = Union[str, int]


class ExtractUnavailableError(RuntimeError):
    """Raised when the optional v2.extract pipeline module is not installed."""


def _safe_filename_stem(raw: str, fallback: str = "contract") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw or "")).strip("._-")
    return cleaned or fallback


def _default_edited_path(ir_path: Path) -> Path:
    return ir_path.with_name(f"{ir_path.stem}_edited.json")


def _safe_source_extension(filename: str) -> str:
    ext = Path(str(filename or "")).suffix.lower()
    return ext if ext in ALLOWED_SOURCE_EXTS else ".txt"


def _guess_source_media_type(filename: str) -> str:
    ext = Path(str(filename or "")).suffix.lower()
    if ext == ".pdf":
        return "application/pdf"
    if ext == ".docx":
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if ext == ".md":
        return "text/markdown; charset=utf-8"
    return "text/plain; charset=utf-8"


def _source_meta_path(ir_path: Path) -> Path:
    return ir_path.with_suffix(".source.json")


def _content_disposition(disposition: str, filename: str) -> str:
    clean_name = Path(str(filename or "document.txt")).name.replace('"', "").replace("\r", "").replace("\n", "")
    ascii_name = clean_name.encode("ascii", "ignore").decode("ascii").strip() or "document"
    return f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(clean_name)}"


def parse_edit_path(path: str) -> List[PathSegment]:
    """Parse dot/bracket paths like 'executive_answer', 'obligations.0.action', 'risks[1].detail'."""
    raw = (path or "").strip()
    if not raw:
        raise ValueError("Edit path must not be empty.")
    if "__" in raw:
        raise ValueError("Invalid edit path.")

    segments: List[PathSegment] = []
    for part in raw.split("."):
        if not part:
            raise ValueError(f"Malformed edit path: {path!r}")
        if part.isdigit():
            segments.append(int(part))
            continue
        pos = 0
        for match in _PATH_TOKEN_RE.finditer(part):
            if match.start() != pos:
                raise ValueError(f"Malformed path segment {part!r} in {path!r}")
            key, idx = match.group(1), match.group(2)
            if key is not None:
                segments.append(key)
            else:
                segments.append(int(idx))
            pos = match.end()
        if pos != len(part):
            raise ValueError(f"Malformed path segment {part!r} in {path!r}")

    if not segments or not isinstance(segments[0], str):
        raise ValueError(f"Edit path must start with a field name: {path!r}")
    if segments[0] in IMMUTABLE_ROOT_FIELDS:
        raise ValueError(f"Field {segments[0]!r} is immutable and cannot be edited directly.")
    return segments


def apply_path_edit(data: Dict[str, Any], path: str, value: Any) -> Tuple[Any, Dict[str, Any]]:
    """Return (old_value, updated_copy) after applying a validated path edit."""
    segments = parse_edit_path(path)
    updated = copy.deepcopy(data)
    cursor: Any = updated

    for seg in segments[:-1]:
        if isinstance(seg, str):
            if not isinstance(cursor, dict) or seg not in cursor:
                raise KeyError(f"Unknown field {seg!r} in path {path!r}")
            cursor = cursor[seg]
        else:
            if not isinstance(cursor, list) or seg < 0 or seg >= len(cursor):
                raise IndexError(f"Index {seg} out of range in path {path!r}")
            cursor = cursor[seg]

    last = segments[-1]
    if isinstance(last, str):
        if not isinstance(cursor, dict) or last not in cursor:
            raise KeyError(f"Unknown field {last!r} in path {path!r}")
        old_value = copy.deepcopy(cursor[last])
        cursor[last] = value
    else:
        if not isinstance(cursor, list) or last < 0 or last >= len(cursor):
            raise IndexError(f"Index {last} out of range in path {path!r}")
        old_value = copy.deepcopy(cursor[last])
        cursor[last] = value

    return old_value, updated


def _render_typst_pdf_bytes(ir_dict: Dict[str, Any]) -> Tuple[bytes, float]:
    """Compile a ContractIR dict to fresh PDF bytes via v2.render_typst.renderer."""
    import v2.render_typst.renderer as typst_renderer

    render_bytes_fn = getattr(typst_renderer, "render_pdf_bytes", None)
    if callable(render_bytes_fn):
        pdf_bytes, compile_ms = render_bytes_fn(ir_dict)
        return bytes(pdf_bytes), float(compile_ms)

    # Safe fallback if render_pdf_bytes is not yet exposed on v2.render_typst.renderer.
    with tempfile.TemporaryDirectory(prefix="ld_v2_typst_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        tmp_json = tmp_path / "ir.json"
        tmp_pdf = tmp_path / "brief.pdf"
        tmp_json.write_text(json.dumps(ir_dict, ensure_ascii=False), encoding="utf-8")
        result = typst_renderer.render_pdf(tmp_json, tmp_pdf)
        return tmp_pdf.read_bytes(), float(result.compile_ms)


def _decode_analyze_payload(
    body: Dict[str, Any],
) -> Tuple[bytes, str, Optional[str], Optional[str], bool]:
    """Validate and decode JSON payload for POST /api/analyze."""
    raw_filename = body.get("filename")
    if raw_filename is not None and not isinstance(raw_filename, str):
        raise ValueError("'filename' must be a string.")
    clean_filename = Path((raw_filename or "").strip()).name.strip() if raw_filename else ""
    if not clean_filename:
        clean_filename = "contract.txt"

    content_b64 = body.get("content_b64")
    if content_b64 is not None and not isinstance(content_b64, str):
        raise ValueError("'content_b64' must be a string.")

    text = body.get("text")
    if text is not None and not isinstance(text, str):
        raise ValueError("'text' must be a string.")

    b64_clean = (content_b64 or "").strip()
    text_clean = (text or "").strip()

    if b64_clean:
        b64_clean = _DATA_URL_PREFIX_RE.sub("", b64_clean)
        b64_compact = re.sub(r"\s+", "", b64_clean)
        try:
            raw_bytes = base64.b64decode(b64_compact, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Invalid base64 payload in 'content_b64'.") from exc
        if not raw_bytes:
            if text_clean:
                raw_bytes = text.encode("utf-8")  # type: ignore[union-attr]
            else:
                raise ValueError("Decoded document payload is empty.")
        if len(raw_bytes) > MAX_ANALYZE_RAW_BYTES:
            raise ValueError("Document exceeds maximum allowed size (20 MB).")
    elif text_clean:
        raw_bytes = text.encode("utf-8")  # type: ignore[union-attr]
    else:
        raise ValueError("Missing document content: provide 'content_b64' or 'text'.")

    raw_jurisdiction = body.get("jurisdiction")
    if raw_jurisdiction is not None and not isinstance(raw_jurisdiction, str):
        raise ValueError("'jurisdiction' must be a string.")
    clean_jurisdiction: Optional[str] = (raw_jurisdiction or "").strip().upper() or None
    if clean_jurisdiction is not None and clean_jurisdiction not in ALLOWED_JURISDICTIONS:
        raise ValueError(
            f"Unsupported jurisdiction {clean_jurisdiction!r}. Expected one of {sorted(ALLOWED_JURISDICTIONS)}."
        )

    raw_model = body.get("model")
    if raw_model is not None and not isinstance(raw_model, str):
        raise ValueError("'model' must be a string.")
    clean_model: Optional[str] = (raw_model or "").strip() or None

    anonymize = bool(body.get("anonymize", False))
    return raw_bytes, clean_filename, clean_jurisdiction, clean_model, anonymize


def _ir_summary_dict(
    entry_id: str,
    raw: Dict[str, Any],
    source: str,
) -> Dict[str, Any]:
    return {
        "id": entry_id,
        "doc_id": str(raw.get("doc_id") or ""),
        "title": str(raw.get("title") or entry_id),
        "jurisdiction": str(raw.get("jurisdiction") or "CH"),
        "status": str(raw.get("status") or "review_ready"),
        "template_placeholders": int(raw.get("template_placeholders") or 0),
        "source": source,
    }


class WorkspaceState:
    """Thread-safe state container holding the active ContractIR and SwissCorpusDB."""

    def __init__(
        self,
        ir_path: Path = DEFAULT_IR_PATH,
        edited_path: Optional[Path] = None,
        bakeoff_dir: Optional[Path] = None,
        db: Optional[SwissCorpusDB] = None,
        load_edited: bool = True,
        samples_dir: Path = SAMPLES_DIR,
        runs_dir: Path = RUNS_DIR,
    ) -> None:
        self.ir_path = Path(ir_path)
        self.active_ir_path = self.ir_path
        self._initial_ir_path = self.ir_path
        self.edited_path = Path(edited_path) if edited_path is not None else _default_edited_path(self.ir_path)
        self.bakeoff_dir = Path(bakeoff_dir) if bakeoff_dir is not None else None
        self.samples_dir = Path(samples_dir)
        self.runs_dir = Path(runs_dir)
        self._load_edited = bool(load_edited)
        self.db = db or SwissCorpusDB()
        self._lock = threading.RLock()
        self._ir = self._load_initial_ir(load_edited=self._load_edited)

    def _load_initial_ir(self, load_edited: bool) -> ContractIR:
        source = self.edited_path if (load_edited and self.edited_path.exists()) else self.ir_path
        raw = json.loads(source.read_text(encoding="utf-8"))
        return ContractIR.model_validate(raw)

    def get_ir_dict(self) -> Dict[str, Any]:
        with self._lock:
            return self._ir.model_dump(mode="json")

    def get_ir(self) -> ContractIR:
        with self._lock:
            return self._ir.model_copy(deep=True)

    def edit_ir(
        self,
        path: str,
        value: Any,
        reviewer: str = "Avocat réviseur",
        overwrite_source: bool = False,
    ) -> Dict[str, Any]:
        clean_reviewer = (reviewer or "").strip() or "Avocat réviseur"
        with self._lock:
            current_dict = self._ir.model_dump(mode="json")
            old_value, updated_dict = apply_path_edit(current_dict, path, value)

            validated = ContractIR.model_validate(updated_dict)
            if old_value == value:
                return current_dict

            entry = {
                "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "reviewer": clean_reviewer,
                "path": path,
                "old_value": old_value,
                "new_value": value,
            }
            validated.audit.edits.append(entry)

            final_ir = ContractIR.model_validate(validated.model_dump(mode="json"))
            self._ir = final_ir

            target_path = self.active_ir_path if overwrite_source else self.edited_path
            target_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = json.dumps(final_ir.model_dump(mode="json"), indent=2, ensure_ascii=False)
            target_path.write_text(serialized + "\n", encoding="utf-8")
            return final_ir.model_dump(mode="json")

    def reset_ir(self) -> Dict[str, Any]:
        with self._lock:
            raw = json.loads(self.active_ir_path.read_text(encoding="utf-8"))
            self._ir = ContractIR.model_validate(raw)
            if self.edited_path.exists() and self.edited_path.resolve() != self.active_ir_path.resolve():
                self.edited_path.unlink()
            return self._ir.model_dump(mode="json")

    def _scan_dir_entries(
        self,
        directory: Path,
        source: str,
        prefix: str,
        active_resolved: Path,
        active_dump: Dict[str, Any],
    ) -> List[Tuple[Path, Dict[str, Any]]]:
        if not directory.is_dir():
            return []
        files = [
            p
            for p in directory.glob("*.json")
            if p.is_file()
            and not p.name.endswith("_edited.json")
            and not p.name.endswith(".source.json")
            and not p.name.startswith((".", "_"))
            and "_tmp" not in p.parts
        ]
        if source == "run":
            files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        else:
            files.sort(key=lambda p: p.name)

        entries: List[Tuple[Path, Dict[str, Any]]] = []
        for path in files:
            resolved = path.resolve()
            entry_id = f"{prefix}:{path.stem}"
            if resolved == active_resolved:
                entries.append((resolved, _ir_summary_dict(entry_id, active_dump, source)))
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(raw, dict) or not raw.get("doc_id") or not raw.get("title"):
                continue
            entries.append((resolved, _ir_summary_dict(entry_id, raw, source)))
        return entries

    def _build_sample_catalog(self) -> Tuple[str, List[Tuple[Path, Dict[str, Any]]]]:
        with self._lock:
            active_resolved = self.active_ir_path.resolve()
            initial_resolved = self._initial_ir_path.resolve()
            active_dump = self._ir.model_dump(mode="json")

        sample_entries = self._scan_dir_entries(
            self.samples_dir, "sample", "sample", active_resolved, active_dump
        )
        run_entries = self._scan_dir_entries(
            self.runs_dir, "run", "run", active_resolved, active_dump
        )

        combined: List[Tuple[Path, Dict[str, Any]]] = []
        seen_paths = set()
        for path_res, meta in sample_entries + run_entries:
            seen_paths.add(path_res)
            combined.append((path_res, meta))

        # Include custom active/initial IR when initialized outside v2/samples (e.g. test fixtures).
        for extra_path in (active_resolved, initial_resolved):
            if extra_path in seen_paths or not extra_path.is_file():
                continue
            seen_paths.add(extra_path)
            entry_id = f"custom:{extra_path.stem}"
            if extra_path == active_resolved:
                combined.insert(0, (extra_path, _ir_summary_dict(entry_id, active_dump, "sample")))
            else:
                try:
                    raw = json.loads(extra_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(raw, dict) and raw.get("doc_id") and raw.get("title"):
                    combined.append((extra_path, _ir_summary_dict(entry_id, raw, "sample")))

        active_id = ""
        for path_res, meta in combined:
            if path_res == active_resolved:
                active_id = meta["id"]
                break
        return active_id, combined

    def list_samples(self) -> Dict[str, Any]:
        active_id, catalog = self._build_sample_catalog()
        return {
            "active_id": active_id,
            "samples": [meta for _, meta in catalog],
        }

    def load_sample(self, sample_id: str) -> Dict[str, Any]:
        raw_id = (sample_id or "").strip()
        if (
            not raw_id
            or "/" in raw_id
            or "\\" in raw_id
            or ".." in raw_id
            or "\x00" in raw_id
            or Path(raw_id).is_absolute()
        ):
            raise ValueError("Invalid sample identifier.")

        _, catalog = self._build_sample_catalog()
        target_path: Optional[Path] = None
        for path_res, meta in catalog:
            if meta["id"] == raw_id:
                target_path = path_res
                break
        if target_path is None:
            for path_res, meta in catalog:
                if path_res.stem == raw_id or meta["doc_id"] == raw_id:
                    target_path = path_res
                    break
        if target_path is None:
            raise FileNotFoundError(f"Sample or run not found: {raw_id!r}")

        next_edited_path = _default_edited_path(target_path)
        with self._lock:
            source = (
                next_edited_path
                if (self._load_edited and next_edited_path.exists())
                else target_path
            )
            raw = json.loads(source.read_text(encoding="utf-8"))
            validated = ContractIR.model_validate(raw)
            self.ir_path = target_path
            self.active_ir_path = target_path
            self.edited_path = next_edited_path
            self._ir = validated
            return validated.model_dump(mode="json")

    def analyze_and_load(
        self,
        raw_bytes: bytes,
        filename: str = "contract.txt",
        jurisdiction: Optional[str] = None,
        model: Optional[str] = None,
        anonymize: bool = False,
    ) -> Dict[str, Any]:
        try:
            import v2.extract
        except ImportError as exc:
            raise ExtractUnavailableError(
                "Document analysis module 'v2.extract' is not available."
            ) from exc

        analyze_fn = getattr(v2.extract, "analyze_document", None)
        if not callable(analyze_fn):
            raise ExtractUnavailableError("v2.extract.analyze_document is not available.")

        result = analyze_fn(
            raw_bytes,
            filename=filename,
            jurisdiction=jurisdiction,
            model=model or None,
            anonymize=bool(anonymize),
        )
        ir_obj = result if isinstance(result, ContractIR) else ContractIR.model_validate(result)

        with self._lock:
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            safe_stem = _safe_filename_stem(ir_obj.doc_id, fallback="analyzed_contract")
            run_path = (self.runs_dir / f"{safe_stem}.json").resolve()
            if run_path.parent != self.runs_dir.resolve():
                raise ValueError("Unsafe document identifier generated for run storage.")

            serialized = json.dumps(ir_obj.model_dump(mode="json"), indent=2, ensure_ascii=False)
            run_path.write_text(serialized + "\n", encoding="utf-8")

            src_ext = _safe_source_extension(filename)
            src_path = (self.runs_dir / f"{safe_stem}_source{src_ext}").resolve()
            if src_path.parent != self.runs_dir.resolve():
                raise ValueError("Unsafe filename for source archival.")
            src_path.write_bytes(raw_bytes)
            src_meta = {
                "filename": Path(filename or f"contract{src_ext}").name or f"contract{src_ext}",
                "stored_name": src_path.name,
                "content_type": _guess_source_media_type(filename or src_ext),
            }
            _source_meta_path(run_path).write_text(
                json.dumps(src_meta, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

            next_edited_path = _default_edited_path(run_path)
            if next_edited_path.exists() and next_edited_path.resolve() != run_path:
                next_edited_path.unlink()

            self.ir_path = run_path
            self.active_ir_path = run_path
            self.edited_path = next_edited_path
            self._ir = ir_obj
            return ir_obj.model_dump(mode="json")

    def resolve_source_file(self) -> Tuple[bytes, str, str, bool]:
        """Return (raw_bytes, filename, content_type, is_original_file) for the active contract."""
        with self._lock:
            active_path = self.active_ir_path.resolve()
            ir = self._ir.model_copy(deep=True)

        meta_path = _source_meta_path(active_path)
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                stored_name = str(meta.get("stored_name") or "").strip()
                if stored_name:
                    candidate = (active_path.parent / stored_name).resolve()
                    if candidate.parent == active_path.parent and candidate.is_file():
                        orig_name = str(meta.get("filename") or candidate.name)
                        ctype = str(meta.get("content_type") or _guess_source_media_type(orig_name))
                        return candidate.read_bytes(), orig_name, ctype, True
            except (OSError, json.JSONDecodeError):
                pass

        target_sha = (ir.audit.document_sha256 or "").strip().lower()
        if target_sha and FIXTURES_DIR.is_dir():
            for cand in sorted(FIXTURES_DIR.iterdir()):
                if not cand.is_file() or cand.suffix.lower() not in ALLOWED_SOURCE_EXTS:
                    continue
                try:
                    raw = cand.read_bytes()
                except OSError:
                    continue
                raw_sha = hashlib.sha256(raw).hexdigest()[:16]
                text_sha = ""
                if cand.suffix.lower() in (".txt", ".md"):
                    try:
                        text_sha = hashlib.sha256(
                            raw.decode("utf-8").strip().encode("utf-8")
                        ).hexdigest()[:16]
                    except UnicodeDecodeError:
                        pass
                if target_sha in (raw_sha, text_sha):
                    return raw, cand.name, _guess_source_media_type(cand.name), True

        parts: List[str] = [ir.title or ir.doc_id, ""]
        for cl in ir.clauses:
            heading = f"Art. {cl.number} — {cl.title}".strip(" —")
            parts.append(heading)
            parts.append(cl.text)
            parts.append("")
        fallback_bytes = "\n".join(parts).strip().encode("utf-8")
        safe_id = _safe_filename_stem(ir.doc_id or "contract")
        return fallback_bytes, f"{safe_id}.txt", "text/plain; charset=utf-8", False

    def source_metadata(self) -> Dict[str, Any]:
        raw_bytes, filename, content_type, is_original = self.resolve_source_file()
        base_type = content_type.split(";", 1)[0].strip().lower()
        inline_previewable = base_type in (
            "application/pdf",
            "text/plain",
            "text/markdown",
        )
        return {
            "filename": filename,
            "content_type": content_type,
            "size_bytes": len(raw_bytes),
            "is_original_file": is_original,
            "inline_previewable": inline_previewable,
            "url": "/api/source",
            "download_url": "/api/source?download=1",
        }

    def export_typst_pdf(self) -> Tuple[bytes, str, float]:
        ir_dict = self.get_ir_dict()
        pdf_bytes, compile_ms = _render_typst_pdf_bytes(ir_dict)
        safe_doc_id = _safe_filename_stem(str(ir_dict.get("doc_id") or "contract"))
        return pdf_bytes, safe_doc_id, compile_ms

    def search_corpus(
        self, query: str, limit: int = 12, codes: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return []
        bounded_limit = max(1, min(int(limit), 30))

        results: List[Dict[str, Any]] = []
        seen = set()

        m = _EXACT_ART_RE.match(q)
        if m:
            art_val = m.group(1) or m.group(4)
            code_val = m.group(2) or m.group(3)
            exact = self.db.get_article(code_val, art_val)
            if exact:
                key = (exact["code"], exact["article"])
                seen.add(key)
                row = dict(exact)
                row["label"] = short_label(row["code"], row["article"])
                row["exact_match"] = True
                results.append(row)

        for hit in self.db.search(q, limit=bounded_limit, codes=codes or None):
            key = (hit["code"], hit["article"])
            if key in seen:
                continue
            seen.add(key)
            row = dict(hit)
            row["label"] = short_label(row["code"], row["article"])
            row["exact_match"] = False
            results.append(row)
            if len(results) >= bounded_limit:
                break
        return results

    def get_article(self, code: str, article: str) -> Optional[Dict[str, Any]]:
        row = self.db.get_article(code, article)
        if not row:
            return None
        out = dict(row)
        out["label"] = short_label(out["code"], out["article"])
        return out


class WorkspaceHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        handler_class: Type[BaseHTTPRequestHandler],
        state: WorkspaceState,
    ) -> None:
        self.state = state
        super().__init__(server_address, handler_class)


class WorkspaceRequestHandler(BaseHTTPRequestHandler):
    server: WorkspaceHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if getattr(self.server, "quiet", False):
            return
        super().log_message(format, *args)

    def _send_bytes(
        self,
        payload: bytes,
        content_type: str,
        status: int = HTTPStatus.OK,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status)

    def _read_json_body(self, max_bytes: int = MAX_DEFAULT_BODY_BYTES) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length <= 0 or length > max_bytes:
            limit_mb = max_bytes // 1_000_000
            raise ValueError(
                f"Request body must be a non-empty JSON object under {limit_mb} MB."
            )
        raw = self.rfile.read(length)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object.")
        return parsed

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        if route in ("/", "/index.html"):
            if not INDEX_HTML_PATH.exists():
                self._send_json({"error": "index.html not found"}, status=HTTPStatus.NOT_FOUND)
                return
            self._send_bytes(
                INDEX_HTML_PATH.read_bytes(),
                "text/html; charset=utf-8",
            )
            return

        if route == "/api/ir":
            self._send_json(self.server.state.get_ir_dict())
            return

        if route == "/api/samples":
            self._send_json(self.server.state.list_samples())
            return

        if route == "/api/source/meta":
            self._send_json(self.server.state.source_metadata())
            return

        if route == "/api/source":
            download = qs.get("download", ["0"])[0].lower() in ("1", "true", "yes")
            raw_bytes, filename, content_type, _is_orig = self.server.state.resolve_source_file()
            disposition = "attachment" if download else "inline"
            self._send_bytes(
                raw_bytes,
                content_type,
                extra_headers={
                    "Content-Disposition": _content_disposition(disposition, filename),
                },
            )
            return

        if route == "/api/corpus/search":
            q = (qs.get("q", [""])[0] or "").strip()
            raw_limit = qs.get("limit", ["12"])[0]
            try:
                limit = int(raw_limit)
            except ValueError:
                limit = 12
            codes = [c for c in qs.get("code", []) if c.strip()]
            results = self.server.state.search_corpus(q, limit=limit, codes=codes or None)
            self._send_json({"query": q, "count": len(results), "results": results})
            return

        if route == "/api/corpus/article":
            code = (qs.get("code", [""])[0] or "").strip()
            article = (qs.get("article", [""])[0] or "").strip()
            if not code or not article:
                self._send_json(
                    {"error": "Query parameters 'code' and 'article' are required."},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            row = self.server.state.get_article(code, article)
            if not row:
                self._send_json(
                    {"error": "Article not found in Swiss Fedlex corpus.", "code": code, "article": article},
                    status=HTTPStatus.NOT_FOUND,
                )
                return
            self._send_json(row)
            return

        if route == "/api/corpus/stats":
            self._send_json(self.server.state.db.stats())
            return

        if route.startswith("/api/export/"):
            engine = route.split("/api/export/", 1)[1].strip().lower()
            if engine not in ALLOWED_ENGINES:
                self._send_json(
                    {
                        "error": f"Unsupported export engine {engine!r}. Expected one of {list(ALLOWED_ENGINES)}."
                    },
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            download = qs.get("download", ["0"])[0].lower() in ("1", "true", "yes")
            try:
                pdf_bytes, safe_doc_id, compile_ms = self.server.state.export_typst_pdf()
            except Exception as exc:  # noqa: BLE001
                self._send_json(
                    {"error": f"Typst PDF rendering failed: {exc}"},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return
            disposition = "attachment" if download else "inline"
            self._send_bytes(
                pdf_bytes,
                "application/pdf",
                extra_headers={
                    "Content-Disposition": f'{disposition}; filename="{safe_doc_id}_brief.pdf"',
                    "X-Typst-Compile-Ms": f"{compile_ms:.1f}",
                },
            )
            return

        self._send_json({"error": f"Not found: {route}"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"

        if route == "/api/ir/edit":
            try:
                body = self._read_json_body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            path = body.get("path")
            if not isinstance(path, str) or not path.strip():
                self._send_json({"error": "Missing or invalid 'path'."}, status=HTTPStatus.BAD_REQUEST)
                return
            if "value" not in body:
                self._send_json({"error": "Missing 'value'."}, status=HTTPStatus.BAD_REQUEST)
                return
            reviewer = body.get("reviewer", "Avocat réviseur")
            overwrite_source = bool(body.get("overwrite_source", False))

            try:
                updated = self.server.state.edit_ir(
                    path=path.strip(),
                    value=body["value"],
                    reviewer=str(reviewer),
                    overwrite_source=overwrite_source,
                )
            except ValidationError as exc:
                self._send_json(
                    {"error": "ContractIR validation failed.", "details": exc.errors()},
                    status=HTTPStatus.UNPROCESSABLE_ENTITY,
                )
                return
            except (ValueError, KeyError, IndexError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            self._send_json(updated)
            return

        if route == "/api/ir/reset":
            restored = self.server.state.reset_ir()
            self._send_json(restored)
            return

        if route == "/api/samples/load":
            try:
                body = self._read_json_body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            sample_id = body.get("id")
            if not isinstance(sample_id, str) or not sample_id.strip():
                self._send_json({"error": "Missing or invalid 'id'."}, status=HTTPStatus.BAD_REQUEST)
                return

            try:
                loaded = self.server.state.load_sample(sample_id)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            except FileNotFoundError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                return
            except (ValidationError, json.JSONDecodeError) as exc:
                self._send_json(
                    {"error": f"Failed to load ContractIR: {exc}"},
                    status=HTTPStatus.UNPROCESSABLE_ENTITY,
                )
                return

            self._send_json(loaded)
            return

        if route == "/api/analyze":
            try:
                body = self._read_json_body(max_bytes=MAX_ANALYZE_BODY_BYTES)
                raw_bytes, filename, jurisdiction, model, anonymize = _decode_analyze_payload(body)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            try:
                analyzed = self.server.state.analyze_and_load(
                    raw_bytes,
                    filename=filename,
                    jurisdiction=jurisdiction,
                    model=model,
                    anonymize=anonymize,
                )
            except ExtractUnavailableError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_IMPLEMENTED)
                return
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json(
                    {"error": f"{type(exc).__name__}: {exc}"},
                    status=HTTPStatus.BAD_GATEWAY,
                )
                return

            self._send_json(analyzed)
            return

        self._send_json({"error": f"Not found: {route}"}, status=HTTPStatus.NOT_FOUND)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    ir_path: Path = DEFAULT_IR_PATH,
    edited_path: Optional[Path] = None,
    bakeoff_dir: Optional[Path] = None,
    db: Optional[SwissCorpusDB] = None,
    load_edited: bool = True,
    quiet: bool = False,
) -> WorkspaceHTTPServer:
    state = WorkspaceState(
        ir_path=ir_path,
        edited_path=edited_path,
        bakeoff_dir=bakeoff_dir,
        db=db,
        load_edited=load_edited,
    )
    server = WorkspaceHTTPServer((host, port), WorkspaceRequestHandler, state=state)
    server.quiet = quiet  # type: ignore[attr-defined]
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="v2 Split-Pane Lawyer Review Workspace Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--ir", type=Path, default=DEFAULT_IR_PATH, help="Source ContractIR JSON")
    parser.add_argument(
        "--edited",
        type=Path,
        default=None,
        help="Destination path for lawyer-edited ContractIR JSON (default: <ir>_edited.json)",
    )
    parser.add_argument(
        "--bakeoff-dir",
        type=Path,
        default=None,
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args()

    server = create_server(
        host=args.host,
        port=args.port,
        ir_path=args.ir,
        edited_path=args.edited,
        bakeoff_dir=args.bakeoff_dir,
    )
    actual_host, actual_port = server.server_address[:2]
    print(f"Legal Design v2 · Split-Pane Lawyer Workspace -> http://{actual_host}:{actual_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down workspace server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
