import os
import sys
import asyncio
from pathlib import Path

# Ensure cairo (Homebrew on Apple Silicon) is discoverable by cairocffi/cairosvg
# before any cairo-backed import happens.
for _p in ("/opt/homebrew/lib", "/usr/local/lib"):
    if Path(_p).is_dir() and _p not in os.environ.get("DYLD_LIBRARY_PATH", ""):
        os.environ["DYLD_LIBRARY_PATH"] = _p + ":" + os.environ.get("DYLD_LIBRARY_PATH", "")

import streamlit as st
import json
import re
from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))

from phase1_pipeline import (
    build_corpus, llm_generate, firewall, retrieve,
    process_large_document, chunk_document, synthesize_master_review,
    process_legal_design, legal_design_generate,
    load_corpus, MODEL, OLLAMA_HOST, estimate_tokens, CHUNK_TOKENS,
)
from svg_renderer import render_folio
from html_renderer import build_rich_html, html_download_bytes
from ollama import Client as OllamaClient
import io

# pdf-inspector (Rust, fast, layout-aware) is an OPTIONAL accelerator. It is
# not a hard dependency: if it is absent the app must still boot and fall back
# to pypdf (and OCR) rather than crash at import time.
try:
    import pdf_inspector
    _PDF_INSPECTOR_ENABLED = True
except Exception:
    _PDF_INSPECTOR_ENABLED = False

# PDF export (optional — requires system libcairo)
try:
    import cairosvg
    from fpdf import FPDF
    _PDF_ENABLED = True
except Exception:
    _PDF_ENABLED = False

try:
    from openlegi_verifier import verify_citations_live
    _OPENLEGI_ENABLED = True
except Exception:
    _OPENLEGI_ENABLED = False


def sanitize_mermaid(code):
    if not code: return "flowchart TD\n  A[Erreur]"
    code = re.sub(r'(?<=[\[\(])"([^"]*)"(?=[\]\)])', r"'\1'", code)
    code = code.replace("\\", "")
    # Strip <script>...</script> blocks: Mermaid runs inside the Streamlit
    # iframe, so LLM output could otherwise inject markup into the DOM.
    # Mermaid's securityLevel:'strict' (set below) also disables HTML labels.
    code = re.sub(r'<script[^>]*>.*?</script>', '', code, flags=re.IGNORECASE | re.DOTALL)
    return code


def _safe_error(exc):
    """Return a user-safe error string that never leaks internal paths or
    stack traces. Only the exception type name and a short message are shown."""
    msg = str(exc).strip()
    # Strip absolute paths and the repo root from any message
    root = str(Path(__file__).resolve().parent)
    msg = msg.replace(root, ".")
    # Strip any absolute path (e.g. /Users/foo/bar.py, line 42)
    msg = re.sub(r"/[A-Za-z0-9_./\-]+\.py(?:, line \d+)?", "", msg)
    msg = re.sub(r"\s+", " ", msg)
    return f"{type(exc).__name__}: {msg[:300]}"


def render_mermaid_html(code, height=450):
    esc = code.replace("\\", "\\\\").replace("`", "\\`").replace("$", "\\$")
    html = f"""
    <html><head><script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
    <style>body{{background:#fff;margin:0;padding:12px;overflow:auto;}}.mermaid{{display:flex;justify-content:center;}}</style>
    </head><body><div class="mermaid">{esc}</div>
    <script>mermaid.initialize({{startOnLoad:true,theme:'neutral',securityLevel:'strict',flowchart:{{useMaxWidth:true,htmlLabels:false,curve:'basis'}}}});</script>
    </body></html>"""
    st.components.v1.html(html, height=height, scrolling=True)


def embed_a4(svg):
    svg = re.sub(r'(<svg[^>]*?)\s+width="[^"]*"', r'\1', svg)
    svg = re.sub(r'(<svg[^>]*?)\s+height="[^"]*"', r'\1', svg)
    svg = svg.replace("<svg", '<svg style="width:100%;height:auto;display:block"', 1)
    st.components.v1.html(
        f"<div style='background:#F0EEE2;padding:8px;border-radius:6px'>{svg}</div>",
        height=1160, scrolling=True)


def embed_interactive_folio(svg_pages, height=2600):
    """Render the review + overview pages in a SINGLE scrollable iframe so that
    SVG in-document anchors (#sec-NN) work: an overview node links to its
    section further down the same document. Per-page expanders remain available
    below, but this view makes the deep-links functional in the web app.
    """
    if not svg_pages:
        return
    # Strip width/height from each <svg> and stack them vertically so anchors
    # resolve within one document.
    styled = []
    for svg in svg_pages:
        s = re.sub(r'(<svg[^>]*?)\s+width="[^"]*"', r'\1', svg)
        s = re.sub(r'(<svg[^>]*?)\s+height="[^"]*"', r'\1', s)
        s = s.replace("<svg", '<svg style="width:100%;height:auto;display:block"', 1)
        styled.append(s)
    body = "".join(styled)
    st.components.v1.html(
        f"<div style='background:#F0EEE2;padding:8px;border-radius:6px'>{body}</div>",
        height=height, scrolling=True)


def folio_to_pdf(svg_pages):
    """Convert list of SVG strings to a single VECTOR PDF (selectable text, small file)."""
    if not _PDF_ENABLED:
        raise RuntimeError("PDF export requires libcairo: brew install cairo")
    from pypdf import PdfWriter, PdfReader
    writer = PdfWriter()
    for svg in svg_pages:
        pdf_bytes = cairosvg.svg2pdf(bytestring=svg.encode('utf-8'))
        reader = PdfReader(io.BytesIO(pdf_bytes))
        writer.add_page(reader.pages[0])
    output_buffer = io.BytesIO()
    writer.write(output_buffer)
    return output_buffer.getvalue()


def extract_pdf_text(uploaded_file):
    """Extract text from PDF using pdf-inspector (Rust, fast, layout-aware).
    Falls back to pypdf, then OCR via pytesseract for scanned PDFs."""
    import tempfile
    import os

    # Save uploaded file to temp
    with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as tmp:
        tmp.write(uploaded_file.getbuffer())
        tmp_path = tmp.name

    def _pypdf_fallback():
        # Re-read from the temp file: the UploadedFile buffer position has
        # already advanced past the start after getbuffer(), so reading it
        # directly yields "startxref not found".
        from pypdf import PdfReader
        with open(tmp_path, "rb") as fh:
            reader = PdfReader(fh)
        return "\n".join(p.extract_text() or "" for p in reader.pages).strip()

    try:
        if not _PDF_INSPECTOR_ENABLED:
            # pdf-inspector not installed: go straight to pypdf. The finally
            # block below still cleans up the temp file.
            return _pypdf_fallback()

        # Classify first (fast, ~20ms)
        classification = pdf_inspector.classify_pdf(tmp_path)

        if classification.pdf_type == "scanned":
            # OCR fallback for scanned PDFs
            try:
                from pdf2image import convert_from_path
                import pytesseract
                st.info("PDF scanne detecte — extraction via OCR en cours...")
                images = convert_from_path(tmp_path)
                ocr_text = "\n".join([pytesseract.image_to_string(img, lang="fra") for img in images])
                if ocr_text.strip():
                    return ocr_text.strip()
                else:
                    st.warning("OCR ne retourne aucun texte.")
            except Exception as ocr_err:
                st.error(f"Erreur OCR (pytesseract/pdf2image requis): {_safe_error(ocr_err)}")
                return ""

        # Extract structured markdown
        result = pdf_inspector.extract_text(tmp_path)
        if result and result.strip():
            return result.strip()

        # Fallback to pypdf (from temp file, not the consumed buffer)
        return _pypdf_fallback()

    except Exception as e:
        # Fallback to pypdf
        st.caption(f"pdf-inspector error ({_safe_error(e)}), fallback to pypdf")
        return _pypdf_fallback()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            # Temp file may already be gone (external cleanup) — never crash
            # the whole flow on a best-effort cleanup.
            pass


# ── Page config ────────────────────────────────────────────────────────
st.set_page_config(page_title="Legal Design Agent", layout="wide", page_icon="⚖️", initial_sidebar_state="collapsed")

# ── Minimalist / Lawyer-Oriented Design System ──────────────────────────
st.markdown("""
<style>
/* ─── Design tokens ─── */
:root {
  --ink:    #1A1D21;   /* near-black ink */
  --body:   #3D4147;   /* body copy (AA on paper) */
  --mute:   #5A6472;   /* captions (AA on white) */
  --rule:   #E4E2DC;   /* hairlines */
  --card:   #FFFFFF;   /* surfaces */
  --paper:  #F4F2ED;   /* warm paper page background */
  --accent: #1F3A5F;   /* deep law navy */
  --accent-soft: #EEF2F7;
  --bad:    #9B1C1C;   /* deep red, only for high risk */
  --bad-soft:#FBF1F1;
  --warn:   #8A5A00;
  --warn-soft:#FAF5E8;
  --ok-soft:#F0F4F8;
  --shadow: 0 1px 2px rgba(16,24,40,.04), 0 1px 3px rgba(16,24,40,.06);
  --radius: 8px;
}
html, body, [data-testid="stAppViewContainer"] {
  background: var(--paper);
  color: var(--ink);
  font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", "Inter", "Segoe UI", Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}
/* ─── Typography ─── */
h1, h2, h3, .stMarkdown h1, .stMarkdown h2, .stMarkdown h3 {
  font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", "Inter", sans-serif;
  color: var(--ink);
  font-weight: 700;
  letter-spacing: -0.02em;
}
/* ─── Header ─── */
.stApp header {
  background: var(--paper);
  border-bottom: 1px solid var(--rule);
}
/* ─── Sidebar ─── */
section[data-testid="stSidebar"] {
  background: var(--card);
  border-right: 1px solid var(--rule);
}
section[data-testid="stSidebar"] > div { padding-top: 1.5rem; }
/* ─── Inputs ─── */
.stTextArea textarea, .stTextInput input, .stSelectbox > div > div,
.stMultiSelect [data-baseweb="select"] > div {
  border: 1px solid var(--rule);
  border-radius: var(--radius);
  background: var(--card);
  color: var(--ink);
  font-size: 14px;
  line-height: 1.6;
  box-shadow: var(--shadow);
}
.stTextArea textarea:focus, .stTextInput input:focus,
.stSelectbox > div > div:focus-within, .stMultiSelect [data-baseweb="select"]:focus-within {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(31,58,95,.12);
  outline: none;
}
/* ─── Buttons ─── */
.stButton > button, .stDownloadButton > button {
  background: var(--accent);
  color: #fff;
  border: none;
  border-radius: var(--radius);
  padding: 10px 22px;
  font-weight: 600;
  font-size: 14px;
  letter-spacing: .01em;
  box-shadow: var(--shadow);
  transition: background 150ms, transform 60ms;
}
.stButton > button:hover, .stDownloadButton > button:hover {
  background: #162B47;
  color: #fff;
}
.stButton > button:active { transform: translateY(1px); }
.stButton > button[kind="primary"] { background: var(--accent); }
/* ─── Mode picker (st.pills — segmented control, no radio dots) ─── */
div[data-testid="stButtonGroup"] {
  display: flex;
  gap: 8px;
  background: #FFFFFF;
  padding: 8px;
  border-radius: 14px;
  border: 1px solid #E2DED5;
  width: fit-content;
  box-shadow: var(--shadow);
}
div[data-testid="stButtonGroup"] button {
  background: #FFFFFF !important;
  color: #3A4453 !important;
  border: 1px solid #D9D5CC !important;
  border-radius: 999px;
  padding: 10px 26px;
  font-weight: 600;
  font-size: 16px;
  font-family: Georgia, 'Times New Roman', 'New York', serif;
  letter-spacing: .01em;
}
div[data-testid="stButtonGroup"] button span,
div[data-testid="stButtonGroup"] button * {
  color: #3A4453 !important;
  font-family: Georgia, 'Times New Roman', 'New York', serif;
}
div[data-testid="stButtonGroup"] button[data-testid="stBaseButton-pillsActive"] {
  background: #1F3A5F !important;
  color: #FFFFFF !important;
  border-color: #1F3A5F !important;
}
div[data-testid="stButtonGroup"] button[data-testid="stBaseButton-pillsActive"] span,
div[data-testid="stButtonGroup"] button[data-testid="stBaseButton-pillsActive"] * {
  color: #FFFFFF !important;
}
/* ─── Uploader: light dropzone, readable navy button ─── */
section[data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] {
  background: #FBFAF7 !important;
  border: 1.5px dashed #C7C2B8 !important;
  border-radius: 10px;
}
section[data-testid="stFileUploader"] p,
section[data-testid="stFileUploader"] span {
  color: #3A4453 !important;
}
section[data-testid="stFileUploader"] button {
  background: #1F3A5F !important;
  color: #FFFFFF !important;
  border: none !important;
  border-radius: 8px;
}
/* Uploaded-file row: readable dark name, visible meta, white remove icon */
section[data-testid="stFileUploader"] [data-testid="stFileUploaderFile"] {
  background: #FFFFFF !important;
  border: 1px solid #E2DED5 !important;
  border-radius: 8px;
  color: #17202B !important;
}
section[data-testid="stFileUploader"] [data-testid="stFileUploaderFileName"] {
  color: #17202B !important;
}
section[data-testid="stFileUploader"] [data-testid="stFileUploaderFileData"] {
  color: #5A6472 !important;
}
section[data-testid="stFileUploader"] [data-testid="stFileUploaderDeleteBtn"] {
  color: #3A4453 !important;
}
section[data-testid="stFileUploader"] [data-testid="stFileUploaderDeleteBtn"] svg path {
  fill: #3A4453 !important;
}

/* ─── Text area + text input: readable text, soft borders ─── */
section[data-testid="stTextArea"] textarea,
section[data-testid="stTextInput"] input {
  background: #FFFFFF !important;
  color: #17202B !important;
  border: 1px solid #D9D5CC !important;
  border-radius: 10px !important;
}
textarea::placeholder,
input::placeholder {
  color: #8A93A0 !important;
  opacity: 1 !important;
}

/* ─── Multiselect: white container, navy chips, dark icons ─── */
section[data-testid="stMultiSelect"] > div:first-of-type {
  background: #FFFFFF !important;
  border: 1px solid #D9D5CC !important;
  border-radius: 10px;
}
section[data-testid="stMultiSelect"] svg path {
  fill: #3A4453 !important;
}
section[data-testid="stMultiSelect"] [data-baseweb="tag"] {
  background: #1F3A5F !important;
  color: #FFFFFF !important;
  border-radius: 6px;
}
section[data-testid="stMultiSelect"] [data-baseweb="tag"] svg path {
  fill: #FFFFFF !important;
}
:root { accent-color: #1F3A5F; }
/* ─── Expandable sections ─── */
details {
  border: 1px solid var(--rule);
  border-radius: var(--radius);
  padding: 12px 16px;
  margin-bottom: 8px;
  background: var(--card);
  box-shadow: var(--shadow);
}
details > summary {
  font-weight: 600;
  color: var(--ink);
  cursor: pointer;
  list-style: none;
  padding: 4px 0;
}
details[open] > summary {
  border-bottom: 1px solid var(--rule);
  padding-bottom: 10px;
  margin-bottom: 12px;
}
/* ─── Status indicators ─── */
.stSuccess, .stError, .stWarning, .stInfo {
  border-radius: var(--radius);
  border-left: 3px solid;
  padding: 10px 14px;
  font-size: 14px;
  box-shadow: var(--shadow);
}
.stSuccess { border-left-color: var(--accent); background: var(--ok-soft); color: var(--ink); }
.stError   { border-left-color: var(--bad);    background: var(--bad-soft); color: var(--ink); }
.stWarning { border-left-color: var(--warn);   background: var(--warn-soft); color: var(--ink); }
.stInfo    { border-left-color: var(--accent); background: var(--card); color: var(--ink); }
/* ─── Caption ─── */
.stCaption { color: var(--mute); font-size: 12px; }
/* ─── Dividers ─── */
hr { border-color: var(--rule); margin: 2rem 0; }
/* ─── Spinner / progress ─── */
.stSpinner > div { border-top-color: var(--accent); }
.stProgress > div > div > div { background: var(--accent); }
/* ─── Hide chrome ─── */
#MainMenu, footer, .stDeployButton { visibility: hidden; }
/* ─── Main column ─── */
.main .block-container {
  padding-top: 2.5rem;
  padding-bottom: 3rem;
  max-width: 980px;
}
h1 { font-size: 28px !important; margin-bottom: .25rem !important; }
</style>
""", unsafe_allow_html=True)


@st.cache_resource
def get_corpus():
    qd = build_corpus()
    ollama = OllamaClient(host=OLLAMA_HOST)
    return qd, ollama


try:
    qd, ollama = get_corpus()
except Exception as e:
    # Qdrant local mode is single-writer: a second app instance (or a stale
    # process from a previous run) holds the storage lock. Surface a clear,
    # actionable message instead of the raw Qdrant error.
    if "already accessed by another instance" in str(e) or "AlreadyLocked" in str(e):
        st.error(
            "Le corpus est déjà ouvert par une autre instance de l'application. "
            "Fermez l'autre fenêtre/processus (ou exécutez `pkill -f streamlit`), "
            "puis rechargez cette page."
        )
    else:
        st.error(f"Erreur de chargement du corpus: {_safe_error(e)}")
    st.stop()

# Load corpus silently for counts
corpus = load_corpus()
by_code = {}
for c in corpus:
    by_code[c["code"]] = by_code.get(c["code"], 0) + 1

# ── Header ─────────────────────────────────────────────────────────────
st.markdown(
    '<div style="display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;">'
    '<h1 style="margin:0;font-size:28px;font-weight:700;color:#1A1D21;">Legal Design Agent</h1>'
    '<span style="font-size:13px;color:#5A6472;letter-spacing:.01em;">'
    'Analyse juridique structurée · Citations vérifiées</span>'
    '</div>'
    '<div style="height:3px;width:56px;background:#1F3A5F;border-radius:2px;margin:10px 0 0 0;"></div>',
    unsafe_allow_html=True
)

# Prominent, always-visible disclaimer. This is a technical control: the
# output is generated analysis, not legal advice. Wording requires counsel
# review before production use (see RESIDUAL_RISK).
st.markdown(
    '<div style="background:#EEF2F7;border-left:3px solid #1F3A5F;border-radius:8px;'
    'padding:10px 14px;font-size:13px;color:#3D4147;margin:14px 0 0 0;">'
    '<b>À titre informatif</b> — Les analyses générées sont des aides à la '
    'compréhension et ne constituent pas un avis juridique. Toute décision '
    'doit être validée par un professionnel du droit.'
    '</div>',
    unsafe_allow_html=True
)

st.markdown("<div style='height:18px'></div>", unsafe_allow_html=True)

# ── Sidebar — Configuration (silent, in collapsed panel) ───────────────
with st.sidebar:
    st.markdown("### Configuration")
    st.markdown(f'<div style="font-size:12px;color:#5A6472">Modèle: <b>{MODEL}</b></div>', unsafe_allow_html=True)
    st.markdown(f'<div style="font-size:12px;color:#5A6472">{len(corpus):,} articles</div>', unsafe_allow_html=True)
    st.markdown(f'<div style="font-size:12px;color:#5A6472">'
                + " · ".join(f"{c} ({n:,})" for c, n in list(by_code.items())[:4])
                + "</div>", unsafe_allow_html=True)

# ── Mode selection — pill tabs, no label line ───────────────────────────
mode = st.pills(
    "",
    ["Contrat", "Concept", "Procédure", "Audit"],
    default="Contrat",
    label_visibility="collapsed",
    help="Contrat: livrable ≤ 5 pages. Concept: fiche 1 page. Procédure: arbre décisionnel. Audit: vérification citations.",
)
is_audit = "Audit" in mode
is_concept = "Concept" in mode
is_procedure = "Procédure" in mode

# ── Mode description (plain-language guidance) ─────────────────────────
_mode_desc = {
    "Audit": "Vérifie les citations d'un texte contre le corpus et signale les incohérences.",
    "Concept": "Explique une notion juridique en langage clair, sur une page.",
    "Contrat": "Génère un livrable illustré (≤ 5 pages) à partir d'un contrat.",
    "Procédure": "Répond à une question de conformité par un arbre décisionnel, fondé sur les textes cités.",
}[mode]
st.markdown(
    f'<div style="font-size:13px;color:#5A6472;margin:-4px 0 14px 0;">{_mode_desc}</div>',
    unsafe_allow_html=True
)

# ── Primary inputs — single column, clean ──────────────────────────────
st.markdown("### Document")

col_pdf, col_help = st.columns([1, 1.4], gap="medium")

with col_pdf:
    uploaded_pdf = st.file_uploader("", type=["pdf"], label_visibility="collapsed")
with col_help:
    if uploaded_pdf:
        st.markdown('<span style="font-size:12px;color:#1F3A5F">✓ PDF importé</span>', unsafe_allow_html=True)
    else:
        st.markdown('<span style="font-size:12px;color:#5A6472">Glissez un PDF ou collez le texte ci-dessous</span>',
                    unsafe_allow_html=True)

pdf_text = ""
if uploaded_pdf is not None:
    try:
        pdf_text = extract_pdf_text(uploaded_pdf)
        if pdf_text:
            st.markdown(f'<div style="font-size:12px;color:#5A6472">{len(pdf_text):,} caractères extraits</div>',
                        unsafe_allow_html=True)
    except Exception as e:
        st.error(f"Erreur: {_safe_error(e)}")

# ── Input text area — dominant ─────────────────────────────────────────
if is_audit:
    placeholder = "Texte à auditer : article, clause, affirmation juridique…"
elif is_concept:
    placeholder = "Notion ou article à expliquer : « Le louage des choses… »"
elif is_procedure:
    placeholder = "Question de conformité : « Dois-je publier immédiatement cette information privilégiée ? »"
else:
    placeholder = "Collez le contrat complet (cession, bail, CGU, NDA…). Document long supporté (map-reduce)."

user_text = st.text_area(
    "",
    height=210,
    value=pdf_text,
    placeholder=placeholder,
    label_visibility="collapsed",
)

# Hard input-size cap: prevents a pathological paste/upload from exhausting
# the LLM context or the map-reduce fan-out. 200k chars is far beyond any
# realistic contract and keeps chunk count bounded.
MAX_INPUT_CHARS = 200_000
if len(user_text) > MAX_INPUT_CHARS:
    st.error(f"Document trop long ({len(user_text):,} caractères). "
             f"Limite : {MAX_INPUT_CHARS:,} caractères. Découpez le document.")
    user_text = user_text[:MAX_INPUT_CHARS]

# ── Optional lawyer steering — only for Legal Design modes ─────────────
lawyer_focus = ""
codes_filter = None
if not is_audit:
    lawyer_focus = st.text_input(
        "",
        placeholder="Consigne spécifique (optionnel) : ex. « insister sur l'earn-out, l'escrow »",
        label_visibility="collapsed",
    )
    available_codes = sorted(by_code.keys())
    selected_codes = st.multiselect(
        "",
        options=available_codes,
        default=available_codes,
        label_visibility="collapsed",
        placeholder="Codes à mobiliser (RAG)",
    )
    codes_filter = selected_codes if selected_codes else None

LARGE_THRESHOLD_TOKENS = CHUNK_TOKENS
is_large = estimate_tokens(user_text) > LARGE_THRESHOLD_TOKENS

st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)

# ── Generate button ────────────────────────────────────────────────────
col_btn, col_meta = st.columns([1, 4], gap="medium")
with col_btn:
    run = st.button("Analyser →", type="primary", use_container_width=True)
with col_meta:
    if user_text:
        silence = f"{len(user_text):,} caractères"
        if is_large:
            chunks_n = max(1, estimate_tokens(user_text) // CHUNK_TOKENS + 1)
            silence += f" · {chunks_n} fragments (parallèle)"
        st.markdown(f'<div style="font-size:12px;color:#5A6472;padding-top:10px;">{silence}</div>',
                    unsafe_allow_html=True)
    else:
        st.markdown('<div style="font-size:12px;color:#5A6472;padding-top:10px;">'
                    'Collez un document ou importez un PDF pour commencer.</div>',
                    unsafe_allow_html=True)

# ── Generate ────────────────────────────────────────────────────────────
if run and user_text:
    for k in ["result", "details", "retrieved", "master_review", "live_results",
              "folio", "folio_dropped", "dropped_sections", "mermaid_failed", "valid", "is_large"]:
        st.session_state.pop(k, None)

    if is_audit:
        spinner = "Audit map-reduce…" if is_large else "Analyse et vérification…"
        with st.spinner(spinner):
            try:
                if is_large:
                    result = process_large_document(ollama, qd, user_text, mode="simplify", filter_codes=codes_filter)
                    citations = result.get("citations", [])
                    agg_retrieved = result.get("retrieved_articles", [])
                    all_valid, details = firewall(qd, citations, retrieved_articles=agg_retrieved)
                    st.session_state.retrieved = agg_retrieved
                    master = synthesize_master_review(ollama, result)
                    st.session_state.master_review = master
                else:
                    retrieved = retrieve(ollama, qd, user_text, top_k=5, filter_codes=codes_filter)
                    result = llm_generate(ollama, user_text, retrieved, mode="simplify")
                    citations = result.get("citations", [])
                    all_valid, details = firewall(qd, citations, retrieved_articles=retrieved)
                    st.session_state.retrieved = retrieved
                st.session_state.result = result
                st.session_state.details = details
                st.session_state.valid = all_valid
                st.session_state.is_large = is_large
            except Exception as e:
                st.error(f"Erreur: {_safe_error(e)}")
    else:
        submode = "procedure" if is_procedure else ("concept" if is_concept else "contract")
        spinner = {"procedure": "Construction de l'arbre décisionnel…",
                   "concept": "Explication en cours…"}.get(submode, "Génération du livrable…")
        with st.spinner(spinner):
            try:
                from phase1_pipeline import process_legal_design_async, chunk_document

                if submode == "contract" and is_large:
                    chunks = chunk_document(user_text, max_tokens=CHUNK_TOKENS)
                    progress_bar = st.progress(0, text=f"Traitement parallèle de {len(chunks)} fragments…")

                    async def run_async():
                        import asyncio
                        result = await process_legal_design_async(
                            ollama, qd, user_text, mode=submode,
                            filter_codes=codes_filter, lawyer_focus=lawyer_focus
                        )
                        return result

                    result = asyncio.run(run_async())
                    progress_bar.progress(1.0, text="Synthèse finale terminée")
                else:
                    result = process_legal_design(ollama, qd, user_text, mode=submode,
                                                  filter_codes=codes_filter, lawyer_focus=lawyer_focus)

                st.session_state.result = result

                # Procedure mode: the tree's value is its legal basis, so the
                # firewall runs on the outcome citations and the verdict lands
                # on the page. Refusal pages (grounded False) carry no chip.
                if submode == "procedure" and result.get("grounded", True):
                    proc_cites = [
                        c for node in result.get("nodes", [])
                        for c in node.get("citations", [])
                    ]
                    fw_valid, fw_details = firewall(
                        qd, proc_cites,
                        retrieved_articles=result.get("retrieved_articles", []),
                    )
                    result["firewall_valid"] = fw_valid
                    st.session_state.details = fw_details

                # Contract mode (P0): the deliverable now carries citations
                # derived from its verified claims — the same 3-check firewall
                # runs over them and the verdict lands on the folio footnote.
                if submode == "contract" and result.get("grounded", True):
                    contract_cites = result.get("citations", []) or []
                    if contract_cites:
                        fw_valid, fw_details = firewall(
                            qd, contract_cites,
                            retrieved_articles=result.get("retrieved_articles", []),
                        )
                        result["firewall_valid"] = fw_valid
                        st.session_state.details = fw_details

                pages, dropped, mermaid_failed = render_folio(result)
                st.session_state.folio = pages
                st.session_state.folio_dropped = dropped
                st.session_state.dropped_sections = []
                st.session_state.mermaid_failed = mermaid_failed
            except Exception as e:
                st.error(f"Erreur: {_safe_error(e)}")

# ── AUDIT OUTPUT ────────────────────────────────────────────────────────
if is_audit and "result" in st.session_state:
    st.markdown("---")

    # Verdict headline
    valid = st.session_state.valid
    color = "#1F3A5F" if valid else "#9B1C1C"
    icon = "✓" if valid else "✕"
    label = "Citations validées" if valid else "Citations invalides — vérifiez"
    st.markdown(
        f'<div style="padding:14px 18px; border-left:3px solid {color}; background:{"#F0F4F8" if valid else "#FBF1F1"};'
        f'border-radius:4px; margin-bottom:12px;">'
        f'<span style="font-size:16px;font-weight:600;color:{color}">{icon} {label}</span></div>',
        unsafe_allow_html=True
    )

    retrieved = st.session_state.get("retrieved", [])
    seen = set()
    unique = [r for r in retrieved if (r["code"], r["article"]) not in seen and not seen.add((r["code"], r["article"]))]
    if st.session_state.get("is_large"):
        st.caption(f"Map-reduce : {st.session_state.result.get('chunk_count', '?')} fragments analysés")

    if unique:
        with st.expander(f"Articles mobilisés ({len(unique)})", expanded=False):
            for r in unique:
                st.markdown(f"**{r['code']} · Art. {r['article']}**  "
                            f'<span style="color:#5A6472;font-size:12px">score {r.get("score",0):.3f}</span>',
                            unsafe_allow_html=True)
                st.caption(r["text"][:280] + "…")

    # Firewall detail
    if st.session_state.details:
        st.markdown("### Citations vérifiées")
        st.caption("Contrôle d'existence et de récupération RAG. Anomalies signalées ci-dessous.")
        for d in st.session_state.details:
            lbl = f"{d['code']} · Art. {d['article']}"
            if d["valid"]:
                st.success(f"**{lbl}** — vérifiée")
            else:
                reasons = []
                if not d["exists"]: reasons.append("inexistante")
                if not d["retrieved"]: reasons.append("non récupérée")
                if not d["quote_valid"] and d.get("quote_error"): reasons.append(d["quote_error"])
                st.error(f"**{lbl}** — {'; '.join(reasons)}")

    alerts = st.session_state.result.get("legal_alerts", [])
    if alerts:
        st.markdown("### Incohérences evidentes (heuristique)")
        st.caption("Signalement par heuristique. Ne remplace pas une relecture humaine.")
        for a in alerts:
            st.warning(a)

    if st.session_state.get("master_review"):
        st.markdown("---")
        st.markdown("### Vue d'ensemble")
        master = st.session_state.master_review
        if master.get("executive_summary"):
            st.info(f"**Résumé exécutif —** {master['executive_summary']}")
        if master.get("master_diagram"):
            render_mermaid_html(sanitize_mermaid(master["master_diagram"].get("code", "")), height=550)
        if master.get("risk_matrix"):
            import pandas as pd
            st.dataframe(pd.DataFrame(master["risk_matrix"]), use_container_width=True, hide_index=True)

    if _OPENLEGI_ENABLED and st.session_state.get("valid"):
        valid_cits = [d for d in st.session_state.details if d["valid"]]
        if valid_cits:
            with st.expander(f"Vérification Légifrance · {len(valid_cits)} articles", expanded=False):
                if st.button("Interroger Légifrance", key="live"):
                    with st.spinner("Interrogation Légifrance…"):
                        try:
                            st.session_state.live_results = verify_citations_live(valid_cits)
                        except Exception as e:
                            st.error(f"Erreur: {_safe_error(e)}")
                if "live_results" in st.session_state:
                    for lr in st.session_state.live_results:
                        lbl = f"{lr['code']} · Art. {lr['article']}"
                        if lr.get("live_found"):
                            etat = lr.get("live_etat", "?")
                            icon = "✓" if etat == "VIGUEUR" else "!"
                            st.markdown(f"{icon}  {lbl} — {etat} · [Légifrance]({lr.get('live_url', '')})")
                        else:
                            st.error(f"✕  {lbl} — introuvable")

    sections = st.session_state.result.get("sections", [])
    if sections:
        with st.expander(f"Analyse détaillée · {len(sections)} fragments", expanded=False):
            if st.session_state.result.get("summary"):
                st.info(f"**Résumé —** {st.session_state.result['summary']}")
            for s in sections:
                st.markdown(f"#### {s['title']}")
                st.markdown(s["text"])

# ── LEGAL DESIGN OUTPUT ─────────────────────────────────────────────────
if not is_audit and "folio" in st.session_state:
    st.markdown("---")
    result = st.session_state.result
    pages = st.session_state.folio
    dropped = st.session_state.folio_dropped
    dropped_sections = st.session_state.get("dropped_sections", [])
    mermaid_failed = st.session_state.mermaid_failed

    # P0/P1 verdict banner: the same headline audit mode shows, driven by the
    # claim-derived firewall run, plus the deterministic number/date flags.
    fw = result.get("firewall_valid")
    if fw is not None:
        _ok = bool(fw)
        _color = "#1F3A5F" if _ok else "#9B1C1C"
        _icon = "✓" if _ok else "⚠"
        _label = "Citations validées" if _ok else "Citations invalides — vérifiez"
        _g = result.get("grounding") or {}
        if _g.get("claims_total"):
            _label += f" · {_g.get('claims_supported', 0)}/{_g['claims_total']} affirmations sourcées"
        st.markdown(
            f'<div style="padding:14px 18px; border-left:3px solid {_color}; background:{"#F0F4F8" if _ok else "#FBF1F1"};'
            f'border-radius:4px; margin-bottom:12px;">'
            f'<span style="font-size:16px;font-weight:600;color:{_color}">{_icon} {_label}</span></div>',
            unsafe_allow_html=True
        )
    # Template-state honesty (2026-08-30): an unfilled template must be
    # flagged before anything else — it qualifies the whole deliverable.
    if _tpl := result.get("template_placeholders"):
        st.warning(
            f"**Modèle non rempli** : {_tpl} champs à compléter "
            f"([MONTANT], [DATE], [CIBLE]…) — le document analysé est un "
            f"modèle, pas un contrat signé. À ne pas signer en l'état."
        )
    if _rg := result.get("regime_gap"):
        st.warning(
            f"**Régime non couvert** : le document relève de « {_rg.get('regime')} », "
            f"absent du corpus chargé. L'analyse est restreinte au droit commun "
            f"(Code civil) — les règles spécifiques à ce régime NE sont PAS citées."
        )
    # Deterministic number/date flags (flag, don't block).
    for _w in (result.get("number_warnings") or [])[:6]:
        st.warning(
            f"Chiffre à vérifier : **{_w.get('value')}** — absent du contrat source. "
            f"(« {_w.get('context', '')} »)"
        )

    st.subheader(f"Livrable A4 - {len(pages)} page(s)")

    # ZIP download (valid multi-file archive)
    import zipfile
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        for i, svg in enumerate(pages):
            zf.writestr(f"page_{i+1}.svg", svg.encode('utf-8'))
    st.download_button("Telecharger les pages (ZIP SVG)", zip_buffer.getvalue(), file_name="livrable_legal_design.zip", mime="application/zip")

    # PDF download (all pages in one PDF)
    if _PDF_ENABLED:
        try:
            pdf_bytes = folio_to_pdf(pages)
            st.download_button("Telecharger le folio (PDF)", pdf_bytes, file_name="livrable_legal_design.pdf", mime="application/pdf")
        except Exception as e:
            st.caption(f"Export PDF indisponible: {_safe_error(e)}")
    else:
        st.caption("Export PDF: installez cairo (brew install cairo) puis redemarrez.")

    # Rich HTML viewer + download: native HTML/CSS rendering of the SAME source
    # data as the PDF (`result`), with diagram-design-style visuals and an
    # intelligent firewall review section.
    try:
        # Firewall details: mode Audit has them in session_state; mode Contrat
        # passes the citations as-is (presented, not firewall-verified).
        if st.session_state.get("details"):
            _review_details = st.session_state.details
        else:
            _review_details = None
        rich_html = build_rich_html(result, details=_review_details)
        st.download_button(
            "Télécharger la vue HTML (interactif)",
            html_download_bytes(rich_html),
            file_name="livrable_legal_design.html",
            mime="text/html",
        )
        st.components.v1.html(rich_html, height=1200, scrolling=True)
    except Exception as e:
        st.caption(f"Vue HTML indisponible: {_safe_error(e)}")

    # Interactive single-document view: overview nodes deep-link to sections
    # (works because all pages share one iframe). Falls back to per-page
    # expanders below.
    embed_interactive_folio(pages)

    for i, page in enumerate(pages):
        with st.expander(f"Page {i+1} / {len(pages)}", expanded=(i == 0)):
            embed_a4(page)

    if mermaid_failed and result.get("overview_mermaid"):
        st.info("Vue d'ensemble (mode interactif - hors-ligne):")
        render_mermaid_html(sanitize_mermaid(result["overview_mermaid"]), height=550)

    # Dropped items now embedded in page chrome via footnote_text
    if dropped or st.session_state.get("dropped_sections"):
        msgs = []
        if st.session_state.get("dropped_sections"):
            msgs.append(f"Sections omises : {', '.join(st.session_state.dropped_sections[:3])}")
        if dropped:
            msgs.append(f"Visuels omis : {', '.join(v.get('type', '?') for v in dropped)}")
        st.caption(" \u00b7 ".join(msgs))

    with st.expander("Texte structure (accessible)"):
        if result.get("summary"):
            st.info(f"**Resume:** {result['summary']}")
        for sec in result.get("sections", []):
            st.markdown(f"#### {sec.get('title','')}")
            st.markdown(sec.get("text", ""))
            for kp in sec.get("key_points", []):
                st.markdown(f"- {kp}")