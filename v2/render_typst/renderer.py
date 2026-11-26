"""Typst A4 PDF & PNG renderer for ContractIR v2.

Compiles `v2/render_typst/brief.typ` directly against a ContractIR JSON file
via Typst's native `sys_inputs={"ir": ...}` mechanism (zero string escaping or
code generation). Uses the in-process Rust `typst` Python wheel when available,
with automatic fallback to the `typst` CLI binary.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

TEMPLATE_PATH = Path(__file__).resolve().parent / "brief.typ"
DEFAULT_TYPST_BINS = ("/opt/homebrew/bin/typst", "/usr/local/bin/typst", "typst")
A4_WIDTH_PT = 595.28
A4_HEIGHT_PT = 841.89
A4_TOLERANCE_PT = 3.0


@dataclass(frozen=True)
class RenderResult:
    pdf_path: Path
    compile_ms: float
    typst_version: str
    backend: str = "python-wheel"


def _compute_root_and_ir_input(tpl_abs: Path, ir_abs: Path) -> Tuple[Path, str]:
    """Compute narrowest common --root and root-relative `/...` IR path."""
    common_root = Path(os.path.commonpath([str(tpl_abs.parent), str(ir_abs.parent)]))
    ir_rel = "/" + ir_abs.relative_to(common_root).as_posix()
    return common_root, ir_rel


def _resolve_typst_binary() -> str:
    for candidate in DEFAULT_TYPST_BINS:
        found = shutil.which(candidate)
        if found:
            return found
    raise FileNotFoundError(
        "Neither Python `typst` package nor `typst` CLI binary was found."
    )


def _import_typst() -> Optional[Any]:
    try:
        import typst  # type: ignore[import-untyped]

        return typst
    except ImportError:
        return None


def _compile_cli(
    typst_bin: str, common_root: Path, ir_rel: str, tpl_abs: Path, out_abs: Path
) -> float:
    cmd = [
        typst_bin,
        "compile",
        "--root",
        str(common_root),
        "--input",
        f"ir={ir_rel}",
        str(tpl_abs),
        str(out_abs),
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True)
    compile_ms = (time.perf_counter() - t0) * 1000.0
    if proc.returncode != 0:
        raise RuntimeError(
            f"Typst compile failed (exit {proc.returncode}):\n"
            f"CMD: {' '.join(cmd)}\n"
            f"STDERR:\n{proc.stderr}\n"
            f"STDOUT:\n{proc.stdout}"
        )
    return compile_ms


def render_pdf(ir_path: Union[str, Path], out_pdf: Union[str, Path]) -> RenderResult:
    """Compile a ContractIR JSON file to an A4 PDF using Typst.

    Args:
        ir_path: Path to the ContractIR v2 JSON file.
        out_pdf: Destination path for the generated PDF.

    Returns:
        RenderResult containing the output PDF path, measured compile time in
        milliseconds, Typst version string, and execution backend.
    """
    ir_abs = Path(ir_path).resolve()
    out_abs = Path(out_pdf).resolve()
    tpl_abs = TEMPLATE_PATH.resolve()

    if not ir_abs.is_file():
        raise FileNotFoundError(f"ContractIR JSON not found: {ir_abs}")
    if not tpl_abs.is_file():
        raise FileNotFoundError(f"Typst template not found: {tpl_abs}")

    out_abs.parent.mkdir(parents=True, exist_ok=True)
    common_root, ir_rel = _compute_root_and_ir_input(tpl_abs, ir_abs)

    typst = _import_typst()
    if typst is not None:
        t0 = time.perf_counter()
        typst.compile(
            input=str(tpl_abs),
            output=str(out_abs),
            root=str(common_root),
            sys_inputs={"ir": ir_rel},
            ignore_system_fonts=False,
        )
        compile_ms = (time.perf_counter() - t0) * 1000.0
        version = getattr(typst, "__version__", "unknown")
        return RenderResult(
            pdf_path=out_abs,
            compile_ms=compile_ms,
            typst_version=f"typst-py {version}",
            backend="python-wheel",
        )

    typst_bin = _resolve_typst_binary()
    compile_ms = _compile_cli(typst_bin, common_root, ir_rel, tpl_abs, out_abs)
    ver_proc = subprocess.run(
        [typst_bin, "--version"], check=True, capture_output=True, text=True
    )
    return RenderResult(
        pdf_path=out_abs,
        compile_ms=compile_ms,
        typst_version=ver_proc.stdout.strip(),
        backend="cli",
    )


def render_pdf_bytes(ir_data: Dict[str, Any]) -> Tuple[bytes, float]:
    """Compile an in-memory ContractIR dict to A4 PDF bytes without saving artifacts.

    Writes ``ir_data`` to a unique temporary JSON file under
    ``v2/samples/_tmp`` so Typst ``--root`` resolution works cleanly, compiles
    directly to in-memory PDF bytes (with CLI fallback via temp PDF), and cleans
    up temporary files in a ``finally`` block.
    """
    tpl_abs = TEMPLATE_PATH.resolve()
    if not tpl_abs.is_file():
        raise FileNotFoundError(f"Typst template not found: {tpl_abs}")

    tmp_dir = tpl_abs.parent.parent / "samples" / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    token = uuid.uuid4().hex
    tmp_json = tmp_dir / f"ir_{token}.json"
    tmp_pdf: Optional[Path] = None

    payload = ir_data.model_dump(mode="json") if hasattr(ir_data, "model_dump") else ir_data
    try:
        tmp_json.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        common_root, ir_rel = _compute_root_and_ir_input(tpl_abs, tmp_json.resolve())

        typst = _import_typst()
        if typst is not None:
            t0 = time.perf_counter()
            pdf_bytes = typst.compile(
                input=str(tpl_abs),
                root=str(common_root),
                sys_inputs={"ir": ir_rel},
                ignore_system_fonts=False,
                format="pdf",
            )
            compile_ms = (time.perf_counter() - t0) * 1000.0
            if not isinstance(pdf_bytes, bytes):
                raise RuntimeError(
                    "Expected bytes from typst.compile(..., format='pdf'), "
                    f"got {type(pdf_bytes).__name__}"
                )
            return pdf_bytes, compile_ms

        typst_bin = _resolve_typst_binary()
        tmp_pdf = tmp_dir / f"out_{token}.pdf"
        compile_ms = _compile_cli(
            typst_bin, common_root, ir_rel, tpl_abs, tmp_pdf.resolve()
        )
        return tmp_pdf.read_bytes(), compile_ms
    finally:
        tmp_json.unlink(missing_ok=True)
        if tmp_pdf is not None:
            tmp_pdf.unlink(missing_ok=True)


def render_pngs(
    ir_path: Union[str, Path],
    out_dir: Union[str, Path],
    prefix: str = "typst_p",
    ppi: int = 200,
) -> List[Path]:
    """Render each page directly to PNG via Typst at the requested PPI."""
    import typst  # type: ignore[import-untyped]

    ir_abs = Path(ir_path).resolve()
    tpl_abs = TEMPLATE_PATH.resolve()
    out_dir_abs = Path(out_dir).resolve()
    out_dir_abs.mkdir(parents=True, exist_ok=True)
    common_root, ir_rel = _compute_root_and_ir_input(tpl_abs, ir_abs)

    pages = typst.compile(
        input=str(tpl_abs),
        root=str(common_root),
        sys_inputs={"ir": ir_rel},
        ignore_system_fonts=False,
        format="png",
        ppi=ppi,
    )
    if isinstance(pages, bytes):
        pages = [pages]

    # Remove stale PNGs for this prefix so page count decreases never leave orphans
    for old_png in out_dir_abs.glob(f"{prefix}-*.png"):
        old_png.unlink()

    written: List[Path] = []
    for idx, png_bytes in enumerate(pages, start=1):
        out_path = out_dir_abs / f"{prefix}-{idx}.png"
        out_path.write_bytes(png_bytes)
        written.append(out_path)
    return written


def verify_pdf(pdf_path: Union[str, Path]) -> Dict[str, Any]:
    """Inspect a generated PDF with pypdf and validate A4 geometry & text health."""
    from pypdf import PdfReader

    path = Path(pdf_path)
    errors: List[str] = []
    page_sizes_pt: List[Tuple[float, float]] = []

    if not path.is_file():
        return {
            "ok": False,
            "pages": 0,
            "page_sizes_pt": [],
            "is_a4": False,
            "bytes": 0,
            "text_chars": 0,
            "errors": [f"PDF file not found: {path}"],
        }

    raw = path.read_bytes()
    num_bytes = len(raw)
    if not raw.startswith(b"%PDF-"):
        errors.append("Missing %PDF- magic header")

    pages = 0
    text_chars = 0
    all_a4 = True

    try:
        reader = PdfReader(str(path))
        pages = len(reader.pages)
        if pages < 1:
            errors.append("PDF contains 0 pages")
            all_a4 = False

        for idx, page in enumerate(reader.pages, start=1):
            box = page.mediabox
            width_pt = float(box.width)
            height_pt = float(box.height)
            page_sizes_pt.append((round(width_pt, 2), round(height_pt, 2)))

            if (
                abs(width_pt - A4_WIDTH_PT) > A4_TOLERANCE_PT
                or abs(height_pt - A4_HEIGHT_PT) > A4_TOLERANCE_PT
            ):
                all_a4 = False
                errors.append(
                    f"Page {idx} MediaBox {width_pt:.2f}x{height_pt:.2f} pt "
                    f"is outside A4 portrait ({A4_WIDTH_PT}x{A4_HEIGHT_PT} ±{A4_TOLERANCE_PT} pt)"
                )

            extracted = page.extract_text() or ""
            text_chars += len(extracted)
            if "\u25a1" in extracted or "\ufffd" in extracted:
                errors.append(f"Page {idx} contains replacement/tofu character(s)")
    except Exception as exc:  # noqa: BLE001
        all_a4 = False
        errors.append(f"PdfReader failed: {type(exc).__name__}: {exc}")

    if text_chars < 40:
        errors.append(f"Extracted text too short ({text_chars} chars < 40)")

    is_a4 = bool(pages >= 1 and all_a4)
    return {
        "ok": len(errors) == 0,
        "pages": pages,
        "page_sizes_pt": page_sizes_pt,
        "is_a4": is_a4,
        "bytes": num_bytes,
        "text_chars": text_chars,
        "errors": errors,
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Render a ContractIR v2 JSON file to A4 PDF via Typst."
    )
    parser.add_argument("ir_path", help="Path to ContractIR v2 JSON file")
    parser.add_argument("out_pdf", help="Output PDF file path")
    parser.add_argument(
        "--png-prefix",
        default="",
        help="Optional filename prefix (e.g. typst_p) to also export 200 dpi PNGs",
    )
    parser.add_argument("--ppi", type=int, default=200, help="PNG resolution (PPI)")
    args = parser.parse_args()

    result = render_pdf(args.ir_path, args.out_pdf)
    print(
        f"Rendered {result.pdf_path} in {result.compile_ms:.1f} ms "
        f"({result.typst_version}, {result.backend})"
    )
    if args.png_prefix:
        pngs = render_pngs(
            args.ir_path, Path(args.out_pdf).parent, prefix=args.png_prefix, ppi=args.ppi
        )
        print(f"Rendered {len(pngs)} PNG page(s): {[p.name for p in pngs]}")


if __name__ == "__main__":
    main()
