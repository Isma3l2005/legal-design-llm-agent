"""Regression tests for hard-limit and safety fixes.

Covers:
  - chunk_document never exceeds max_chars (giant paragraph / no structure)
  - waterfall negative bars render "-30" not "--30"
  - overview scale transform preserves the left margin origin
  - app._safe_error never leaks absolute paths or stack traces
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase1_pipeline import chunk_document, estimate_tokens
from svg_renderer import _dg_waterfall, _build_overview_page, _dg_org, MG, CW


def test_chunk_document_giant_paragraph_never_exceeds_max():
    giant = "Mot " * 5000  # ~20k chars, no structure, no paragraph breaks
    chunks = chunk_document(giant, max_tokens=1000)
    assert chunks, "must produce at least one chunk"
    assert all(estimate_tokens(c) <= 1000 for c in chunks), \
        f"chunk exceeds max_tokens: {[estimate_tokens(c) for c in chunks if estimate_tokens(c) > 1000]}"


def test_chunk_document_giant_section_never_exceeds_max():
    # A single "ARTICLE" section far larger than max_tokens
    text = "ARTICLE 1\n" + ("Phrase de contenu. " * 2000)
    chunks = chunk_document(text, max_tokens=1000)
    assert all(estimate_tokens(c) <= 1000 for c in chunks), \
        f"chunk exceeds max_tokens: {[estimate_tokens(c) for c in chunks if estimate_tokens(c) > 1000]}"


def test_chunk_document_preserves_content():
    giant = "Mot " * 5000
    chunks = chunk_document(giant, max_tokens=1000)
    joined = "".join(chunks)
    # Overlap may duplicate content at hard-split boundaries, but nothing is lost.
    assert joined.count("Mot") >= 5000, "no content may be lost in chunking"


def test_waterfall_negative_label_no_double_dash():
    spec = {"bars": [
        {"label": "Base", "value": 100, "type": "base"},
        {"label": "Ajust", "value": -30, "type": "negative"},
        {"label": "Total", "value": 70, "type": "total"},
    ]}
    h, svg = _dg_waterfall(spec)
    assert h > 0
    assert "--30" not in svg, "negative value must not render as '--30'"
    assert "-30" in svg, "negative value must render as '-30'"


def test_waterfall_placeholder_dropped():
    # Non-numeric value must signal drop (return 0) so the governor omits it
    spec = {"bars": [{"label": "Prix", "value": "[MONTANT]", "type": "base"}]}
    h, svg = _dg_waterfall(spec)
    assert h == 0 and svg == "", "placeholder value must be dropped, not rendered"


def test_overview_scale_preserves_left_margin():
    spec = {"nodes": [{"id": str(i), "label": f"Node {i}", "role": "action"} for i in range(12)],
            "edges": [{"from": str(i), "to": str(i + 1)} for i in range(11)]}
    svg, placed = _build_overview_page(spec, 1, 1)
    assert placed is False, "no ref_block given: nothing to place"
    m = re.search(r'<g transform="translate\(([\d.\-]+),([\d.\-]+)\) scale\(([\d.]+)\)"', svg)
    assert m, "scaled overview must carry a translate+scale transform"
    from svg_renderer import MG, CW
    tx, ty, s = float(m.group(1)), float(m.group(2)), float(m.group(3))
    # The render mutates the spec with content extents; scaled content must
    # stay inside the left/right margins.
    x0, used_w = spec["_used_x0"], spec["_used_w"]
    left, right = x0 * s + tx, (x0 + used_w) * s + tx
    assert left >= MG - 1, f"content bleeds past left margin: {left}"
    assert right <= MG + CW + 1, f"content bleeds past right margin: {right}"


def test_safe_error_strips_paths_and_stack():
    # Extract _safe_error from app.py without importing the whole Streamlit
    # script (which would build the corpus and run top-level UI code).
    import ast
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_safe_error")
    ns = {"re": re, "Path": Path, "__file__": str(Path(__file__).resolve().parent.parent / "app.py")}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "<app>", "exec"), ns)
    safe_error = ns["_safe_error"]
    err = safe_error(ValueError("boom at /Users/foo/bar.py, line 42"))
    assert "/Users/" not in err, "absolute path leaked to user"
    assert "line 42" not in err, "line number leaked to user"
    assert "ValueError" in err, "exception type should be shown"
    assert len(err) <= 400, "error message must be bounded"


def test_org_chart_multiple_roots_do_not_overlap():
    # Two roots in a hierarchical org chart must be at distinct x positions
    # (previously both were drawn at the same center x, overlapping).
    spec = {"entities": [
        {"id": "R1", "name": "Root1", "role": "buyer"},
        {"id": "R2", "name": "Root2", "role": "seller"},
        {"id": "C1", "name": "Child1", "role": "target", "parent": "R1"},
    ]}
    h, svg = _dg_org(spec)
    assert h > 0
    import re as _re
    root_xs = [float(x) for x, w in
               _re.findall(r'<rect x="([\d.]+)" y="0" width="([\d.]+)" height="46"', svg)]
    assert len(root_xs) == 2, f"expected 2 root boxes, got {root_xs}"
    assert len(set(root_xs)) == 2, f"roots overlap at same x: {root_xs}"
    # And neither root clips off the content width
    root_rights = [float(x) + float(w) for x, w in
                   _re.findall(r'<rect x="([\d.]+)" y="0" width="([\d.]+)" height="46"', svg)]
    assert max(root_rights) <= MG + CW, f"root clips off page by {max(root_rights) - (MG + CW):.1f}px"
