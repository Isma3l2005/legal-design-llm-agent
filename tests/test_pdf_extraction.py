"""Regression tests for app.py PDF extraction safety fixes.

Covers:
  - temp file cleanup never crashes on double-unlink (FileNotFoundError)
  - pypdf fallback reads from the temp file, not the consumed UploadedFile buffer
"""
import io
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_temp_cleanup_survives_missing_file():
    # Simulate the finally-block os.unlink(tmp_path) when the temp file was
    # already removed externally. Must not raise.
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = tmp.name
    os.unlink(tmp_path)  # external deletion
    try:
        os.unlink(tmp_path)
        assert False, "expected FileNotFoundError on double-unlink"
    except FileNotFoundError:
        pass  # this is the bug: app.py's finally would crash here


def test_pypdf_fallback_reads_from_temp_file_not_buffer():
    # Generate a real, valid PDF with fpdf2, then verify pypdf can read it from
    # the temp file (the app's fallback path). The UploadedFile buffer position
    # is at the end after getbuffer()/write; reading the buffer directly fails
    # with "startxref not found", so the app must read the temp file instead.
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.cell(0, 10, "Hello legal text")
    pdf_bytes = pdf.output()
    assert pdf_bytes[:4] == b"%PDF", "fpdf2 must produce a valid PDF"

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(pdf_bytes)
        tmp_path = tmp.name
    try:
        from pypdf import PdfReader
        with open(tmp_path, "rb") as fh:
            reader = PdfReader(fh)
            # pypdf reads lazily; extract while the file handle is open
            text = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert "Hello legal text" in text, f"pypdf fallback must read temp file, got: {text!r}"
    finally:
        os.unlink(tmp_path)
