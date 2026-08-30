"""Regression tests for security hardening and verified-production fixes.

Covers:
  - Mermaid XSS hardening (sanitize_mermaid strips <script>, config sets strict)
  - FlowchartEdge serializes with renderer-safe "from"/"to" keys (no alias drift)
  - Qdrant lock is NOT auto-deleted (prevents concurrent-DB corruption)
  - SVG renderer List[str] annotation resolves (no F821 at runtime)
  - _safe_error never leaks absolute paths or stack traces
  - Mermaid securityLevel is 'strict' in the rendered HTML
"""
import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _extract_fn(name, filename):
    """Extract a single function from a source file without importing it
    (avoids triggering Streamlit top-level code)."""
    src = (Path(__file__).resolve().parent.parent / filename).read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return fn, src


# ──────────────────────────────────────────────────────────────────────
# XSS hardening: sanitize_mermaid strips <script> tags
# ──────────────────────────────────────────────────────────────────────
def test_sanitize_mermaid_strips_script_tags():
    fn, _ = _extract_fn("sanitize_mermaid", "app.py")
    ns = {"re": re}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<app>", "exec"), ns)
    sm = ns["sanitize_mermaid"]
    # XSS payloads that an LLM could emit into a mermaid diagram
    tests = [
        'flowchart TD\n  A["<script>alert(1)</script>"]',
        'flowchart TD\n  A[normal] --> B[<script>alert(2)</script>]',
        '<script>alert(3)</script>flowchart TD\n  A[x]',
        'flowchart TD\n  A["<SCRIPT TYPE=x>alert(4)</SCRIPT>"]',
    ]
    for t in tests:
        out = sm(t)
        assert "<script" not in out.lower(), f"script tag survived sanitize_mermaid: {out!r}"
        assert "<scr" not in out.lower() or "scr" not in out.lower().replace("scroll", "").replace("script", ""), \
            f"partial script tag survived: {out!r}"


def test_sanitize_mermaid_preserves_valid_diagram():
    fn, _ = _extract_fn("sanitize_mermaid", "app.py")
    ns = {"re": re}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<app>", "exec"), ns)
    sm = ns["sanitize_mermaid"]
    valid = "flowchart TD\n  A[Signature] --> B[Cloture]"
    out = sm(valid)
    assert "Signature" in out and "Cloture" in out, "valid diagram content must survive sanitization"


def test_sanitize_mermaid_empty_returns_error_diagram():
    fn, _ = _extract_fn("sanitize_mermaid", "app.py")
    ns = {"re": re}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<app>", "exec"), ns)
    sm = ns["sanitize_mermaid"]
    out = sm("")
    assert "Erreur" in out, "empty mermaid must return error diagram"
    out = sm(None)
    assert "Erreur" in out, "None mermaid must return error diagram"


# ──────────────────────────────────────────────────────────────────────
# Mermaid config sets securityLevel: 'strict' and htmlLabels: false
# ──────────────────────────────────────────────────────────────────────
def test_mermaid_config_has_strict_security_level():
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    # The mermaid.initialize call must set securityLevel:'strict'
    assert "securityLevel:'strict'" in src, "mermaid.initialize must set securityLevel:'strict'"
    # htmlLabels must be false (prevents HTML injection in node labels)
    assert "htmlLabels:false" in src, "mermaid.initialize must set htmlLabels:false"


# ──────────────────────────────────────────────────────────────────────
# FlowchartEdge serializes with renderer-safe "from"/"to" keys
# ──────────────────────────────────────────────────────────────────────
def test_flowchart_edge_serializes_with_from_to_keys():
    from legal_models import FlowchartEdge, dump_model
    e = FlowchartEdge(from_node="A", to_node="B", label="next")
    d = dump_model(e)
    assert "from" in d, f"edge must serialize with 'from' key, got {d}"
    assert "to" in d, f"edge must serialize with 'to' key, got {d}"
    assert "from_node" not in d, "from_node must NOT appear in serialized output"
    assert "to_node" not in d, "to_node must NOT appear in serialized output"
    assert d["from"] == "A" and d["to"] == "B"


def test_flowchart_edge_accepts_from_to_aliases_on_input():
    from legal_models import FlowchartEdge
    # LLM may emit either form; both must validate
    e1 = FlowchartEdge(from_node="A", to_node="B")
    e2 = FlowchartEdge(**{"from": "A", "to": "B"})
    assert e1.from_node == "A" and e1.to_node == "B"
    assert e2.from_node == "A" and e2.to_node == "B"


def test_overview_flowchart_drops_edges_with_missing_nodes():
    from legal_models import OverviewFlowchart, FlowchartNode, FlowchartEdge
    of = OverviewFlowchart(
        nodes=[FlowchartNode(id="A", label="A"), FlowchartNode(id="B", label="B")],
        edges=[
            FlowchartEdge(from_node="A", to_node="B"),
            FlowchartEdge(from_node="A", to_node="MISSING"),  # must be dropped
            FlowchartEdge(from_node="ALSO_MISSING", to_node="B"),  # must be dropped
        ],
    )
    assert len(of.edges) == 1, f"edges to/from missing nodes must be dropped, got {len(of.edges)}"


# ──────────────────────────────────────────────────────────────────────
# Qdrant lock is NOT auto-deleted (prevents concurrent-DB corruption)
# ──────────────────────────────────────────────────────────────────────
def test_build_corpus_does_not_auto_delete_lock():
    src = (Path(__file__).resolve().parent.parent / "phase1_pipeline.py").read_text(encoding="utf-8")
    # The dangerous unconditional lock deletion must be gone
    assert "lock_file.unlink" not in src, \
        "build_corpus must NOT auto-delete the Qdrant .lock file (corrupts concurrent DB access)"
    # The safe-guarding comment must be present
    assert "do NOT auto-delete" in src, "lock-safety comment must be present"


# ──────────────────────────────────────────────────────────────────────
# SVG renderer List[str] annotation resolves (no F821 at runtime)
# ──────────────────────────────────────────────────────────────────────
def test_svg_renderer_imports_list():
    src = (Path(__file__).resolve().parent.parent / "svg_renderer.py").read_text(encoding="utf-8")
    # The renderer must import List from typing (fixes the F821 on the
    # dropped_section_titles: List[str] annotation).
    assert "from typing import List" in src, \
        "svg_renderer.py must import List to support the annotation at line ~998"


def test_svg_renderer_list_annotation_resolves_at_runtime():
    import svg_renderer
    # render_folio must work end-to-end (exercises the List[str] annotation)
    result = {
        "mode": "contract", "title": "T", "subtitle": "S", "summary": "s",
        "sections": [{"title": "A", "text": "x", "key_points": []}],
        "overview_flowchart": None, "visuals": [],
    }
    pages, dropped, _ = svg_renderer.render_folio(result)
    assert isinstance(pages, list)
    assert isinstance(dropped, list)


# ──────────────────────────────────────────────────────────────────────
# _safe_error never leaks absolute paths or stack traces
# ──────────────────────────────────────────────────────────────────────
def test_safe_error_strips_absolute_paths():
    fn, _ = _extract_fn("_safe_error", "app.py")
    ns = {"re": re, "Path": Path,
          "__file__": str(Path(__file__).resolve().parent.parent / "app.py")}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<app>", "exec"), ns)
    safe_error = ns["_safe_error"]
    err = safe_error(ValueError("boom at /Users/secret/project/internal.py, line 42"))
    assert "/Users/" not in err, "absolute path leaked to user"
    assert "line 42" not in err, "line number leaked to user"
    assert "ValueError" in err, "exception type should be shown"
    assert len(err) <= 400, "error message must be bounded"


def test_safe_error_strips_repo_root():
    fn, _ = _extract_fn("_safe_error", "app.py")
    repo_root = str(Path(__file__).resolve().parent.parent)
    ns = {"re": re, "Path": Path, "__file__": str(Path(repo_root) / "app.py")}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<app>", "exec"), ns)
    safe_error = ns["_safe_error"]
    err = safe_error(RuntimeError(f"failed to load {repo_root}/secret_config.json"))
    assert repo_root not in err, "repo root path leaked to user"


# ──────────────────────────────────────────────────────────────────────
# Firewall rejects hallucinated citations (negative tests)
# ──────────────────────────────────────────────────────────────────────
def _tmp_firewall_db():
    """Minimal Qdrant in a temp dir, so these tests never contend for the
    running app's lock on qdrant_data (local mode allows one process only).
    The firewall only scrolls by payload filter: no embeddings needed."""
    import tempfile
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams
    from phase1_pipeline import COLLECTION
    tmpdir = tempfile.mkdtemp(prefix="qdrant_fw_")
    qd = QdrantClient(path=tmpdir)
    qd.create_collection(
        collection_name=COLLECTION,
        vectors_config=VectorParams(size=4, distance=Distance.COSINE),
    )
    qd.upsert(collection_name=COLLECTION, points=[
        PointStruct(id=1, vector=[1.0, 0.0, 0.0, 0.0], payload={
            "code": "Code civil", "article": "1709",
            "text": "Le louage des choses est un contrat."}),
    ])
    return qd, tmpdir


def test_firewall_rejects_nonexistent_article():
    import shutil
    from phase1_pipeline import firewall
    qd, tmpdir = _tmp_firewall_db()
    try:
        fake = [{"code": "Code civil", "article": "9999",
                 "exact_quote_from_context": "Ce article n existe pas."}]
        all_valid, details = firewall(qd, fake, retrieved_articles=[])
        assert not all_valid, "firewall must reject non-existent article"
        assert not details[0]["exists"], "non-existent article must have exists=False"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_firewall_rejects_memory_cited_article():
    import shutil
    from phase1_pipeline import firewall
    qd, tmpdir = _tmp_firewall_db()
    try:
        # Real article (1709 exists) but NOT retrieved by RAG = cited from memory
        memory_cite = [{"code": "Code civil", "article": "1709",
                        "exact_quote_from_context":
                            "Le louage des choses est un contrat par lequel l une des parties s oblige a faire jouir l autre d une chose pendant un certain temps, et moyennant un certain prix que celle-ci s oblige de lui payer."}]
        all_valid, details = firewall(qd, memory_cite, retrieved_articles=[])
        assert not all_valid, "firewall must reject article cited from memory (not retrieved)"
        assert details[0]["exists"], "article 1709 must exist in corpus"
        assert not details[0]["retrieved"], "article must be marked as not retrieved"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ──────────────────────────────────────────────────────────────────────
# Input size cap is enforced
# ──────────────────────────────────────────────────────────────────────
def test_app_has_input_size_cap():
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    assert "MAX_INPUT_CHARS" in src, "app must define MAX_INPUT_CHARS"
    # The cap must be enforced (not just defined)
    assert "user_text[:MAX_INPUT_CHARS]" in src or "user_text = user_text[:MAX_INPUT_CHARS]" in src, \
        "app must truncate user_text to MAX_INPUT_CHARS"