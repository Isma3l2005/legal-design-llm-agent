#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from bs4 import BeautifulSoup

BASE = "https://contract-design.worldcc.foundation"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "worldcc-library"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) legal-design-library-archive"

FAMILIES = [
    ("emphasis", "Emphasis"),
    ("explainers", "Explainers"),
    ("layering", "Layering"),
    ("layout", "Layout"),
    ("navigation", "Navigation"),
    ("organizing", "Organizing"),
    ("reviewing", "Reviewing"),
    ("summarizing", "Summarizing"),
    ("tone-of-voice", "Tone of voice"),
    ("visuals", "Visuals"),
]

GUIDES = [
    ("library", "Explore the Library", "/library"),
    ("intro", "Introduction", "/intro"),
    ("usability", "Why use this Library?", "/usability"),
    ("design-patterns", "A design pattern approach", "/design-patterns"),
    ("how-to", "Get started", "/how-to"),
    ("browsing", "Browsing the Library", "/browsing"),
    ("start-from-users", "Start from the contract users", "/start-from-users"),
    ("using-the-patterns", "Using the patterns", "/using-the-patterns"),
    ("families-overview", "Pattern families in brief", "/families-overview"),
    ("for-whom", "Who is this Library for?", "/for-whom"),
    ("faq", "FAQ", "/faq"),
]

LATEX_HOOK = {
    "accordion": "Print fallback: summary row plus appendix, or optional content groups (ocgx2) for screen PDFs.",
    "business-first": "Order sections by business consequence; fixed section order in the data file.",
    "checkboxes": "enumitem checklist with square labels; static PDF boxes, no form fields.",
    "chronological-order": "Dated sequence list or TikZ axis; dates and order come from typed data.",
    "clause-summaries": "Margin summary box (sidenotes/marginnote) or full-width key box; summary field per clause.",
    "comic-contracts": "Commissioned vector art only; alt text and tagged PDF; not a text-only pattern.",
    "companion-icons": "One inline SVG/PDF icon set; fixed stroke; alt text carried into tagged PDF.",
    "contract-doc-map": "TikZ node map or hyperlinked contents; fixed grid coordinates.",
    "conversational-style": "Tone macros and a style guide; no layout change.",
    "delivery-dia": "TikZ delivery chain with fixed node order and labelled hand-offs.",
    "exemplar": "Worked-example box (tcolorbox) with a fixed title and source line.",
    "FAQ-headings": "Question-shaped headings; bookmark level preserved.",
    "flowchart": "TikZ flowchart; decision nodes with one trigger per edge; no auto-layout.",
    "guidance-notes": "Margin note or callout box keyed to the clause; source marker beside it.",
    "highlights": "One accent rule or tinted key box; contrast checked in print and grayscale.",
    "icon-system": "Fixed SVG icon family loaded once; same stroke weight everywhere.",
    "levity": "Tone and optional illustration; legal wording unchanged.",
    "prominent-section-start": "titlesec opener with number, rule and a short standfirst.",
    "skimmable-headings": "Descriptive headings mapped to PDF bookmarks; no clever numbering.",
    "split-declaration": "Two-column declaration with paracol or minipage; source links kept.",
    "swimlanes": "TikZ lanes with fixed widths and role colours plus labels.",
    "table": "tabularx/booktabs, typed columns, no vertical rules.",
    "termsheet": "longtable key-terms sheet; two-column layout with page breaks.",
    "time-series-graph": "pgfplots from a fixed CSV; fixed axis and no random jitter.",
    "timeline": "TikZ timeline at a fixed scale; typed dates and durations.",
    "toc": "Custom table of contents generated from the same section labels; hyperlinked.",
    "user-guide-format": "Standalone guide class; layered sections; one data model for all outputs.",
}


def api_key() -> str:
    for name in ("OLLAMA_API_KEY", "LDA_API_KEY"):
        val = os.environ.get(name)
        if val:
            return val
    raise SystemExit("Set OLLAMA_API_KEY or LDA_API_KEY (the Ollama cloud key).")


def web_fetch(url: str, key: str) -> dict:
    req = urllib.request.Request(
        "https://ollama.com/api/web_fetch",
        data=json.dumps({"url": url}).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)
        except Exception as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"web_fetch failed for {url}: {last}")


def html(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def clean_content(text: str, title: str) -> str:
    lines = [ln.rstrip() for ln in (text or "").splitlines()]
    nav = {
        "MENU",
        "Home",
        "About this Library",
        "Introduction",
        "Why use this Library?",
        "A design pattern approach",
        "Who is this Library for?",
        "How to use this Library",
        "Get started",
        "Browsing the Library",
        "Start from the contract users",
        "Using the patterns",
        "Explore the Library",
        "Pattern families",
        "Pattern families in brief",
        "Emphasis",
        "Explainers",
        "Layering",
        "Layout",
        "Navigation",
        "Organizing",
        "Reviewing",
        "Summarizing",
        "Tone of voice",
        "Visuals",
        "Contribute",
        "FAQ",
        "About the team",
        "About WorldCC Foundation",
        "Contact",
        "WorldCC Contract Library",
    }
    out = [ln for ln in lines if ln.strip() not in nav]
    while out and not out[0].strip():
        out.pop(0)

    while out and out[0].strip().lstrip("# ").strip().lower() == title.lower():
        out.pop(0)
        while out and not out[0].strip():
            out.pop(0)
    text = "\n".join(out).strip()

    return re.sub(r"\n{3,}", "\n\n", text)


def slugify(s: str) -> str:
    s = urllib.parse.unquote(s)
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    return s[:90] or "image"


def caption_after(img) -> str:
    node = img
    for _ in range(25):
        node = node.find_next()
        if node is None:
            break
        if node.name == "img" and "/files/" in (node.get("src") or ""):
            break
        if node.name == "div" and "background-color" in (node.get("style") or ""):
            return node.get_text("\n", strip=True)
        if node.name == "p" and re.search(
            r"Example\s+\d+", node.get_text(" ", strip=True)
        ):
            return (
                node.parent.get_text("\n", strip=True)
                if node.parent
                else node.get_text("\n", strip=True)
            )
    return ""


def parse_caption(text: str) -> dict:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out = {"example": "", "title": "", "description": "", "source": "", "rights": ""}
    if not lines:
        return out
    m = re.search(r"Example\s+(\d+)", "\n".join(lines))
    if m:
        out["example"] = m.group(1)

    idx = 0
    for i, ln in enumerate(lines):
        if re.search(r"Example\s+\d+", ln):
            idx = i + 1
            break
    candidates = lines[idx : idx + 3]
    if candidates:
        out["title"] = candidates[0]
    desc = []
    for ln in lines[idx + 1 :]:
        low = ln.lower()
        if (
            low.startswith("source:")
            or "©" in ln
            or "copyright" in low
            or "designer:" in low
            or "licensed under" in low
            or low.startswith("http")
            or "creativecommons" in low
        ):
            continue
        desc.append(ln)
    desc_text = " ".join(desc).strip()
    desc_text = re.sub(
        r"\s*(This work is licensed under.*|Creative Commons.*|Designer:.*)$",
        "",
        desc_text,
        flags=re.I,
    )
    out["description"] = desc_text.strip()
    sm = re.search(r"Source:\s*(\S+)", text, re.I)
    if sm:
        out["source"] = sm.group(1)
    rights = []
    for i, ln in enumerate(lines):
        low = ln.lower()
        if "©" in ln or "copyright" in low:
            piece = ln
            if (
                len(ln) < 24 or re.fullmatch(r"©?\s*\d{4}", ln.strip())
            ) and i + 1 < len(lines):
                piece += " " + lines[i + 1]
            rights.append(piece)
        elif low.startswith("designer:"):
            piece = ln
            if ln.strip().lower() == "designer:" and i + 1 < len(lines):
                piece += " " + lines[i + 1]
            rights.append(piece)
    out["rights"] = " ".join(rights)
    return out


def download(url: str, dest: Path) -> bool:
    try:
        safe = urllib.parse.quote(url, safe=":/?&=#%+,")
        req = urllib.request.Request(safe, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        if len(data) < 200:
            return False
        dest.write_bytes(data)
        return True
    except Exception:
        return False


def front_matter(title, slug, url, families, images, examples):
    fams = ", ".join(f'"{f}"' for f in families)
    return (
        "---\n"
        f'title: "{title}"\n'
        f"slug: {slug}\n"
        f'source: "{url}"\n'
        f"families: [{fams}]\n"
        f"fetched: {date.today().isoformat()}\n"
        f"images: {images}\n"
        f"examples: {examples}\n"
        "---\n\n"
    )


def write_page(
    kind: str,
    slug: str,
    title: str,
    url: str,
    key: str,
    families: list[str] | None = None,
    pattern_titles: set[str] | None = None,
) -> dict:
    page = web_fetch(url, key)
    raw = html(url)
    soup = BeautifulSoup(raw, "html.parser")
    folder = OUT / kind / slug
    img_dir = folder / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    for old in img_dir.glob("*"):
        if old.is_file():
            old.unlink()

    content = clean_content(page.get("content", ""), title)
    imgs = [
        i
        for i in soup.find_all("img")
        if (i.get("src") or "").startswith("http") and "/files/" in i.get("src", "")
    ]
    media = []
    examples = []
    seen = set()
    for idx, img in enumerate(imgs, 1):
        src = img["src"]
        if src in seen:
            continue
        seen.add(src)
        base = urllib.parse.unquote(urllib.parse.urlparse(src).path.rsplit("/", 1)[-1])
        ext = Path(base).suffix.lower() or ".png"
        name = f"{idx:02d}-{slugify(Path(base).stem)}{ext}"
        cap_text = caption_after(img)
        cap = parse_caption(cap_text)
        if "share an example" in (cap.get("title") or "").lower():
            continue
        ok = download(src, img_dir / name)
        if not ok:
            continue
        alt = (img.get("alt") or "").strip()
        entry = {"file": name, "url": src, "alt": alt, **cap}
        media.append(entry)
        if cap.get("example") or cap.get("title"):
            examples.append(entry)

    structural = {
        "what is it?",
        "what problems does it solve?",
        "when to use it?",
        "why use it?",
        "where to use it?",
        "how to use it?",
        "benefits",
        "risks",
        "examples",
        "related patterns",
        "related",
    }
    cut = len(content)
    for line in content.splitlines():
        m = re.match(r"^####\s+(.+)$", line.strip())
        if m and m.group(1).strip().lower() not in structural:
            pos = content.find(line)
            if pos > 100:
                cut = min(cut, pos)
    content = content[:cut].rstrip()

    if kind == "families" and pattern_titles:
        lines = content.splitlines()
        hits = [i for i, ln in enumerate(lines) if ln.strip() in pattern_titles]
        if len(hits) >= 3:
            content = "\n".join(lines[: hits[0]]).rstrip()

    md = [front_matter(title, slug, url, families or [], len(media), len(examples))]
    md.append(f"# {title}\n\n")
    if families:
        links = " · ".join(
            f"[{f}](../../families/{f.lower().replace(' ', '-')}/README.md)"
            for f in families
        )
        md.append(f"**Families:** {links}\n\n")
    md.append(f"**Source:** <{url}>\n\n")
    md.append("## Description\n\n")
    md.append(content + "\n\n")

    if media:
        md.append("## Examples\n\n")
        for i, m in enumerate(media, 1):
            label = f"Example {m['example']}" if m.get("example") else "Overview image"
            heading = m.get("title") or m.get("alt") or f"Image {i}"
            md.append(f"### {label} — {heading}\n\n")
            md.append(f"![{heading}](images/{m['file']})\n\n")
            if m.get("description"):
                md.append(m["description"] + "\n\n")
            if m.get("source"):
                md.append(f"- Source: {m['source']}\n")
            if m.get("rights"):
                md.append(f"- Rights: {m['rights']}\n")
            md.append("\n")

    if kind == "patterns":
        hook = LATEX_HOOK.get(slug)
        if hook:
            md.append("## LaTeX hook\n\n")
            md.append(hook + "\n\n")
    md.append("---\n")
    md.append(
        "Extracted from the WorldCC Contract Design Pattern Library for internal reference. "
        "Example images remain the property of their credited authors; check the rights line "
        "on each example before reuse.\n"
    )

    (folder / "README.md").write_text("".join(md), encoding="utf-8")
    (folder / "metadata.json").write_text(
        json.dumps(
            {
                "kind": kind,
                "slug": slug,
                "title": title,
                "url": url,
                "families": families or [],
                "images": media,
                "source_links": page.get("links", []),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"{kind:8} {slug:24} images={len(media):2} examples={len(examples):2}")
    return {
        "kind": kind,
        "slug": slug,
        "title": title,
        "families": families or [],
        "images": len(media),
        "examples": len(examples),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patterns", default="", help="comma-separated subset")
    args = ap.parse_args()
    key = api_key()
    OUT.mkdir(parents=True, exist_ok=True)

    catalog = []
    family_patterns = {}
    for fam, fam_title in FAMILIES:
        raw = html(f"{BASE}/library/{fam}")
        pats = sorted(
            set(
                re.findall(
                    r'href="/([A-Za-z0-9\-]+)\?category%5B0%5D=' + re.escape(fam) + '"',
                    raw,
                )
            )
        )
        family_patterns[fam] = pats

    for slug, title, path in GUIDES:
        catalog.append(write_page("guide", slug, title, BASE + path, key))
        time.sleep(0.2)

    page_titles = set()
    for pslug in sorted({p for v in family_patterns.values() for p in v}):
        h1 = BeautifulSoup(html(f"{BASE}/{pslug}?"), "html.parser").find("h1")
        page_titles.add(h1.get_text(" ", strip=True) if h1 else pslug)
    for fam, fam_title in FAMILIES:
        catalog.append(
            write_page(
                "families",
                fam,
                fam_title,
                f"{BASE}/library/{fam}",
                key,
                pattern_titles=page_titles,
            )
        )
        time.sleep(0.2)

    patterns = sorted({p for v in family_patterns.values() for p in v})
    if args.patterns:
        keep = {p.strip() for p in args.patterns.split(",") if p.strip()}
        patterns = [p for p in patterns if p in keep]
    for p in patterns:
        soup = BeautifulSoup(html(f"{BASE}/{p}?"), "html.parser")
        h1 = soup.find("h1")
        title = h1.get_text(" ", strip=True) if h1 else p
        fams = [f for f, ps in family_patterns.items() if p in ps]
        catalog.append(write_page("patterns", p, title, f"{BASE}/{p}?", key, fams))
        time.sleep(0.2)

    titles = {c["slug"]: c["title"] for c in catalog if c["kind"] == "patterns"}
    for fam, slugs in family_patterns.items():
        path = OUT / "families" / fam / "README.md"
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        links = "\n".join(
            f"- [{titles.get(s, s)}](../../patterns/{s}/README.md)" for s in slugs
        )
        block = f"## Patterns in this family\n\n{links}\n\n"
        text = text.replace(
            "\n---\nExtracted from", "\n" + block + "---\nExtracted from"
        )
        path.write_text(text, encoding="utf-8")

    (OUT / "catalog.json").write_text(
        json.dumps(
            {
                "source": BASE + "/library",
                "fetched": date.today().isoformat(),
                "families": family_patterns,
                "pages": catalog,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"done: {len(catalog)} pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
