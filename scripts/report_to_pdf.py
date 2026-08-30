#!/usr/bin/env python3
"""
Render UPGRADE_REPORT.md to a readable A4 PDF — fully in-process, no subprocess.

Uses fpdf2 (already a project dependency via [pdf]) + system fonts:
  - body: Arial quartet (falls back to Arial Unicode if glyphs are missing)
  - code/diagrams: Menlo Regular, extracted from Menlo.ttc at runtime

Usage:
    python3 scripts/report_to_pdf.py            # UPGRADE_REPORT.md -> UPGRADE_REPORT.pdf
    python3 scripts/report_to_pdf.py OTHER.md   # any markdown file -> same-name .pdf
"""
import re
import sys
import tempfile
from pathlib import Path

from fpdf import FPDF
from fontTools.ttLib import TTCollection, TTFont

ROOT = Path(__file__).resolve().parent.parent
FONT_DIR = Path("/System/Library/Fonts")

NAVY = (31, 58, 95)
BODY_C = (26, 35, 50)
GRAY = (96, 106, 122)
CODE_BG = (246, 248, 251)
RULE_C = (216, 224, 234)
HEAD_BG = (238, 242, 248)

CODE_RE = re.compile(r"`([^`]+)`")
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
ITAL_RE = re.compile(r"\*(.+?)\*")


# ── fonts ────────────────────────────────────────────────────────────────────
def pick_body_fonts(text: str) -> dict:
    """Arial quartet if it covers every non-ASCII char in the document,
    else Arial Unicode for every style."""
    needed = {ord(c) for c in text if ord(c) > 127}
    quartet = {
        "": "Supplemental/Arial.ttf",
        "B": "Supplemental/Arial Bold.ttf",
        "I": "Supplemental/Arial Italic.ttf",
        "BI": "Supplemental/Arial Bold Italic.ttf",
    }
    try:
        covered: set = set()
        for rel in quartet.values():
            covered |= set(TTFont(str(FONT_DIR / rel), lazy=True).getBestCmap().keys())
        if needed <= covered:
            return {k: str(FONT_DIR / v) for k, v in quartet.items()}
    except Exception:
        pass
    uni = str(FONT_DIR / "Supplemental/Arial Unicode.ttf")
    return {k: uni for k in ("", "B", "I", "BI")}


def extract_menlo() -> str:
    """Menlo.ttc is a TrueType collection — save face 0 (Regular) as a plain
    ttf so fpdf2 can embed it."""
    out = Path(tempfile.mkdtemp(prefix="menlo-")) / "Menlo-Regular.ttf"
    TTCollection(str(FONT_DIR / "Menlo.ttc")).fonts[0].save(str(out))
    return str(out)


# ── inline markdown → styled runs ───────────────────────────────────────────
def parse_inline(text, mono=False, bold=False, italic=False, link=None, out=None):
    """Flatten markdown inline syntax to runs:
    dicts of {mono, bold, italic, link, text}.

    Cascade order matters: emphasis first (a **/* span may wrap links and
    code), then links (a link's text may contain code), code last (code
    content is never re-parsed)."""
    out = [] if out is None else out
    _stage(text, mono, bold, italic, link, out)
    return out


def _emit(text, mono, bold, italic, link, out):
    if text:
        out.append(dict(mono=mono, bold=bold, italic=italic, link=link, text=text))


def _stage(text, mono, bold, italic, link, out):
    if not text:
        return
    if not bold and "**" in text:
        chunks = BOLD_RE.split(text)
        if len(chunks) > 1:
            for i, ch in enumerate(chunks):
                _stage(ch, mono, bool(i % 2), italic, link, out)
            return
    if not italic and "*" in text:
        chunks = ITAL_RE.split(text)
        if len(chunks) > 1:
            for i, ch in enumerate(chunks):
                _stage(ch, mono, bold, bool(i % 2), link, out)
            return
    if not link and "[" in text:
        segs = LINK_RE.split(text)
        if len(segs) > 1:
            pending = None
            for idx, seg in enumerate(segs):
                m = idx % 3
                if m == 0 and seg:
                    _stage(seg, mono, bold, italic, link, out)
                elif m == 1:
                    pending = seg
                elif m == 2 and pending is not None:
                    _stage(pending, mono, bold, italic, seg, out)
                    pending = None
            return
    if "`" in text:
        parts = CODE_RE.split(text)
        if len(parts) > 1:
            for i, ch in enumerate(parts):
                if ch:
                    _emit(ch, mono or bool(i % 2), bold, italic, link, out)
            return
    _emit(text, mono, bold, italic, link, out)


def strip_inline(s: str) -> str:
    s = CODE_RE.sub(r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    return s.replace("**", "").replace("*", "")


# ── the PDF ──────────────────────────────────────────────────────────────────
class ReportPDF(FPDF):
    def __init__(self, body_fonts, mono_font, doc_title):
        super().__init__(unit="mm", format="A4")
        self.doc_title = doc_title
        self.set_margins(16, 15, 16)
        self.set_auto_page_break(True, margin=18)
        self.set_title(doc_title)
        self.set_creator("legal-design-agent scripts/report_to_pdf.py")
        self.alias_nb_pages()
        self.add_font("body", "", body_fonts[""])
        self.add_font("body", "B", body_fonts["B"])
        self.add_font("body", "I", body_fonts["I"])
        self.add_font("body", "BI", body_fonts["BI"])
        self.add_font("mono", "", mono_font)
        self.add_font("mono", "B", mono_font)  # Menlo face 0 reused for bold

    # footer with page numbers (skip page 1) -----------------------------------
    def footer(self):
        if self.page_no() == 1:
            return
        self.set_y(-11)
        self.set_font("body", "", 7.5)
        self.set_text_color(*GRAY)
        self.cell(90, 5, self.doc_title, align="L")
        self.set_x(self.w - self.r_margin - 32)
        self.cell(32, 5, f"Page {self.page_no()}/{{nb}}", align="R")

    # primitives ---------------------------------------------------------------
    def _ensure(self, space_mm):
        if self.will_page_break(space_mm):
            self.add_page()

    def _rule(self, weight=0.25, color=RULE_C):
        self.set_draw_color(*color)
        self.set_line_width(weight)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())

    def heading(self, text, level):
        size = {1: 16.5, 2: 12.5, 3: 10.5}[level]
        self._ensure(size * 0.7 + 16)
        self.ln(0 if level == 1 else (4.5 if level == 2 else 3))
        self.set_font("body", "B", size)
        self.set_text_color(*NAVY)
        self.write(size * 0.55, strip_inline(text))
        # write() leaves the pen mid-line: end the line, then space before rule
        self.ln(size * 0.55 + 1.2)
        if level == 1:
            self._rule(0.8, NAVY)
        elif level == 2:
            self._rule(0.25, RULE_C)
        self.ln(2.6)

    def paragraph(self, text):
        self._ensure(14)
        self.set_font("body", "", 9.3)
        self.set_text_color(*BODY_C)
        write_runs(self, parse_inline(text), 9.3, line_h=4.7)
        self.ln(4.7 + 1.6)  # end the last written line + paragraph gap

    def hr(self):
        self.ln(1.5)
        self._rule()
        self.ln(3)

    def bullet(self, text, num=None):
        self._ensure(12)
        indent = 5.5
        x0 = self.l_margin
        self.set_left_margin(x0 + indent)
        self.set_x(x0 + indent)
        if num:
            self.set_font("body", "B", 9.3)
            self.set_text_color(*NAVY)
            self.write(4.6, f"{num}. ")
        else:
            self.set_font("body", "", 9.3)
            self.set_text_color(*GRAY)
            self.write(4.6, "•  ")
        self.set_font("body", "", 9.3)
        self.set_text_color(*BODY_C)
        write_runs(self, parse_inline(text), 9.3, line_h=4.6)
        self.ln(4.6 + 1.0)  # end the last written line + item gap
        self.set_left_margin(x0)

    def code_block(self, lines):
        lh, size = 3.7, 7.0
        self.set_fill_color(*CODE_BG)
        self.set_text_color(*BODY_C)
        self.ln(1.2)
        self._ensure(3 * lh)
        self.set_x(self.l_margin)
        self.cell(0, 1.4, "", fill=True)
        self.ln(1.4)
        avail = self.w - self.l_margin - self.r_margin - 4
        for raw in lines:
            self.set_font("mono", "", size)
            line = raw.rstrip()
            while line and self.get_string_width(line) > avail:
                line = line[:-1]
            if line != raw.rstrip():
                line += "…"
            self._ensure(lh + 1)
            self.set_x(self.l_margin + 2)
            self.set_font("mono", "", size)
            self.cell(0, lh, " " + line, fill=True)
            self.ln(lh)
        self.set_x(self.l_margin)
        self.cell(0, 1.4, "", fill=True)
        self.ln(1.4)
        self.ln(1.6)

    def table(self, rows):
        ncol = max(len(r) for r in rows)
        rows = [r + [""] * (ncol - len(r)) for r in rows]
        plain = [[strip_inline(c) for c in r] for r in rows]
        avail = self.w - self.l_margin - self.r_margin
        weights = [max(8, max(len(r[c]) for r in plain)) for c in range(ncol)]
        widths = [avail * w / sum(weights) for w in weights]
        self.ROW_LH, size = 4.2, 8.6
        self.ln(1)

        def row_height(cells, style):
            self.set_font("body", style, size)
            return max(
                self.multi_cell(w, self.ROW_LH, c, dry_run=True, output="HEIGHT") or self.ROW_LH
                for c, w in zip(cells, widths)
            )

        for ri, cells in enumerate(plain):
            header = ri == 0
            h = row_height(cells, "B" if header else "")
            if not header and self.will_page_break(h + 2):
                self.add_page()
                self._draw_row(plain[0], widths, row_height, header=True)  # repeat header
            self._draw_row(cells, widths, row_height, header=header)
        self.ln(2.5)

    def _draw_row(self, cells, widths, row_height, header):
        style = "B" if header else ""
        h = row_height(cells, style)
        y0 = self.get_y()
        x = self.l_margin
        self.set_draw_color(*RULE_C)
        self.set_line_width(0.15)
        max_y = y0
        for c, w in zip(cells, widths):
            if header:
                self.set_fill_color(*HEAD_BG)
                self.set_text_color(*NAVY)
            else:
                self.set_text_color(*BODY_C)
            self.set_xy(x, y0)
            self.multi_cell(w, self.ROW_LH, c, border=0, fill=header, align="L")
            max_y = max(max_y, self.get_y())
            x += w
        # grid drawn after all cells so every border spans the full row
        x = self.l_margin
        for w in widths:
            self.rect(x, y0, w, max_y - y0)
            x += w
        self.set_y(max_y)


def write_runs(pdf, runs, size, color=BODY_C, line_h=4.6):
    for r in runs:
        style = ("B" if r["bold"] else "") + ("I" if r["italic"] else "")
        family = "mono" if r["mono"] else "body"
        if family == "mono":
            # Menlo face 0 is regular-only: clamp italic to regular/bold
            style = "B" if "B" in style else ""
        if r["link"]:
            pdf.set_text_color(*NAVY)
            pdf.set_font(family, (style or "") + "U", size)
            pdf.write(line_h, r["text"], link=r["link"])
        else:
            pdf.set_text_color(*color)
            pdf.set_font(family, style or "", size)
            pdf.write(line_h, r["text"])
    pdf.set_text_color(*BODY_C)


# ── block-level markdown parser ──────────────────────────────────────────────
def _is_block_start(s: str) -> bool:
    return bool(
        not s
        or s == "---"
        or s.startswith(("#", "```", "|"))
        or re.match(r"^-\s+", s)
        or re.match(r"^\d+\.\s+", s)
    )


def tokenize(md_text: str):
    """Group raw lines into logical blocks. Wrapped continuation lines of a
    list item or paragraph are joined into a single text."""
    lines = md_text.split("\n")
    blocks, i = [], 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith("```"):
            i += 1
            buf = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            blocks.append(("code", buf))
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        if m:
            blocks.append((f"h{len(m.group(1))}", m.group(2).strip()))
            i += 1
            continue
        if stripped == "---":
            blocks.append(("hr", None))
            i += 1
            continue
        if stripped.startswith("|"):
            tbl = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    tbl.append(cells)
                i += 1
            if tbl:
                blocks.append(("table", tbl))
            continue
        m = re.match(r"^-\s+(.*)$", stripped)
        if m:
            text = m.group(1)
            i += 1
            while i < len(lines) and not _is_block_start(lines[i].strip()):
                text += " " + lines[i].strip()
                i += 1
            blocks.append(("bullet", text))
            continue
        m = re.match(r"^(\d+)\.\s+(.*)$", stripped)
        if m:
            num, text = m.group(1), m.group(2)
            i += 1
            while i < len(lines) and not _is_block_start(lines[i].strip()):
                text += " " + lines[i].strip()
                i += 1
            blocks.append(("numitem", (num, text)))
            continue
        if not stripped:
            i += 1
            continue
        para = [stripped]
        i += 1
        while i < len(lines) and not _is_block_start(lines[i].strip()):
            para.append(lines[i].strip())
            i += 1
        blocks.append(("para", " ".join(para)))
    return blocks


def render(md_text: str, out_path: Path):
    title = "Upgrade report — contract analysis"
    pdf = ReportPDF(pick_body_fonts(md_text), extract_menlo(), title)
    pdf.add_page()

    for kind, payload in tokenize(md_text):
        if kind == "code":
            pdf.code_block(payload)
        elif kind == "hr":
            pdf.hr()
        elif kind.startswith("h"):  # h1/h2/h3 (checked after "hr")
            pdf.heading(payload, int(kind[1]))
        elif kind == "table":
            pdf.table(payload)
        elif kind == "bullet":
            pdf.bullet(payload)
        elif kind == "numitem":
            num, text = payload
            pdf.bullet(text, num=num)
        elif kind == "para":
            pdf.paragraph(payload)

    pdf.output(str(out_path))


def main() -> None:
    md_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "UPGRADE_REPORT.md"
    out_path = md_path.with_suffix(".pdf")
    render(md_path.read_text(encoding="utf-8"), out_path)
    from pypdf import PdfReader

    n = len(PdfReader(str(out_path)).pages)
    print(f"{out_path.name}: {n} pages, {out_path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()