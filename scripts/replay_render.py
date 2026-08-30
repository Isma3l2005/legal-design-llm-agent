#!/usr/bin/env python3
"""Re-render a procedure deliverable from its persisted generation JSON.

proof_procedure.py saves the full generation result next to every SVG
(<name>.json). render_folio is deterministic, so a renderer fix never needs a
new LLM call: replay the stored JSON instead.

Usage:
    python scripts/replay_render.py outputs/demo_rupture_brutale.svg
    python scripts/replay_render.py outputs/*.svg
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from svg_renderer import render_folio


def replay(svg_path: str) -> int:
    svg = Path(svg_path)
    # Accept either the .svg or its sibling .json — but NEVER let the output
    # alias the input: called with a .json path, with_suffix('.json') is a
    # no-op and write_text used to CLOBBER the persisted result with an SVG
    # page (observed 2026-08-30: pipeline_result.json destroyed mid-review).
    if svg.suffix == ".json":
        svg = svg.with_suffix(".svg")
    jsn = svg.with_suffix(".json")
    if not jsn.exists():
        print(f"SKIP {svg.name}: no {jsn.name} next to it")
        return 1
    if svg.resolve() == jsn.resolve():
        print(f"REFUSE {svg.name}: output would overwrite the source JSON")
        return 1
    result = json.loads(jsn.read_text(encoding="utf-8"))
    pages, dropped, mermaid_failed = render_folio(result)
    svg.write_text(pages[0], encoding="utf-8")
    # Multi-page folios (contract mode renders up to 5): pages 2+ go to
    # <stem>_p2.svg, <stem>_p3.svg… — replaying only page 1 silently lost
    # the rest of the deliverable.
    for i, extra in enumerate(pages[1:], start=2):
        svg.with_name(f"{svg.stem}_p{i}.svg").write_text(extra, encoding="utf-8")
    print(f"replayed {jsn.name} -> {svg.name}"
          f"{' + _p2.._p%d' % len(pages) if len(pages) > 1 else ''} "
          f"({len(pages)} page(s), {dropped} dropped, "
          f"mermaid_failed={mermaid_failed})")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    rc = 0
    for arg in sys.argv[1:]:
        rc = replay(arg) or rc
    sys.exit(rc)