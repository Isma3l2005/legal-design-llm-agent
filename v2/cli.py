"""Unified CLI for Legal Design v2 (Swiss Fedlex + Typst + Split-Pane Workspace).

Commands:
    python -m v2.cli analyze <input> --out-dir <dir> [--jurisdiction CH|FR|CONTRACT_ONLY]
    python -m v2.cli render <ir_json> <out_pdf> [--png-prefix typst_p]
    python -m v2.cli verify <ir_json> [--contract <path>] [--strict]
    python -m v2.cli serve [--host 127.0.0.1] [--port 8765] [--ir <ir_json>]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from v2.extract import analyze_document
from v2.ingest import ingest_bytes
from v2.render_typst.renderer import render_pdf, render_pngs, verify_pdf
from v2.schema import ContractIR
from v2.verify import verify_ir_report
from v2.web.server import DEFAULT_IR_PATH, create_server


def _cmd_analyze(args: argparse.Namespace) -> int:
    src_path = Path(args.input).resolve()
    if not src_path.is_file():
        print(f"Erreur : fichier introuvable : {src_path}", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.name or src_path.stem

    t0 = time.perf_counter()
    ir = analyze_document(
        src_path,
        jurisdiction=args.jurisdiction,
        model=args.model,
        execution_mode="local" if args.local else "auto",
        anonymize=bool(args.anonymize),
        run_ocr=not args.no_ocr,
        verify_entailment=bool(args.entailment),
    )
    extract_s = time.perf_counter() - t0

    ir_path = out_dir / f"{stem}_ir.json"
    ir_path.write_text(
        json.dumps(ir.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    pdf_msg = "PDF désactivé (--no-pdf)"
    if not args.no_pdf:
        pdf_path = out_dir / f"{stem}_brief.pdf"
        res = render_pdf(ir_path, pdf_path)
        check = verify_pdf(pdf_path)
        pdf_msg = (
            f"{pdf_path.name} ({check['pages']} p., A4={check['is_a4']}, "
            f"{res.compile_ms:.1f} ms, ok={check['ok']})"
        )
        if args.png:
            pngs = render_pngs(ir_path, out_dir, prefix=f"{stem}_p", ppi=args.ppi)
            pdf_msg += f" · {len(pngs)} PNG(s)"

    print(
        f"[{ir.doc_id}] {extract_s:.2f}s · modèle={ir.audit.model} ({ir.audit.execution_mode}) · "
        f"vérifiés={ir.audit.verified_contract_claims} · non-liés={ir.audit.unbound_claims} · "
        f"lois={ir.audit.verified_statutes} · champs-vides={ir.template_placeholders} · {pdf_msg}"
    )
    if ir.unresolved_notes:
        for note in ir.unresolved_notes:
            print(f"  [!] {note}")
    return 1 if (args.strict and ir.audit.unbound_claims > 0) else 0


def _cmd_render(args: argparse.Namespace) -> int:
    ir_path = Path(args.ir_json).resolve()
    out_pdf = Path(args.out_pdf).resolve()
    res = render_pdf(ir_path, out_pdf)
    check = verify_pdf(out_pdf)
    print(
        f"Rendered {res.pdf_path} in {res.compile_ms:.1f} ms "
        f"({res.typst_version}, pages={check['pages']}, a4={check['is_a4']}, ok={check['ok']})"
    )
    if args.png_prefix:
        pngs = render_pngs(ir_path, out_pdf.parent, prefix=args.png_prefix, ppi=args.ppi)
        print(f"Rendered {len(pngs)} PNG(s): {[p.name for p in pngs]}")
    return 0 if check["ok"] else 1


def _cmd_verify(args: argparse.Namespace) -> int:
    ir_path = Path(args.ir_json).resolve()
    ir = ContractIR.model_validate(json.loads(ir_path.read_text(encoding="utf-8")))
    contract_text = None
    if args.contract:
        cpath = Path(args.contract).resolve()
        contract_text = ingest_bytes(cpath.read_bytes(), filename=cpath.name, run_ocr=False).text
    verified, issues = verify_ir_report(ir, contract_text=contract_text)
    print(
        f"Verify {verified.doc_id}: verified_claims={verified.audit.verified_contract_claims}, "
        f"unbound={verified.audit.unbound_claims}, verified_statutes={verified.audit.verified_statutes}, "
        f"placeholders={verified.template_placeholders}, status={verified.status}"
    )
    for iss in issues:
        print(f"  - [{iss.kind}] {iss.item_type} {iss.item_label!r} ({iss.clause_id}): {iss.detail}")
    return 1 if (args.strict and verified.audit.unbound_claims > 0) else 0


def _cmd_serve(args: argparse.Namespace) -> int:
    server = create_server(
        host=args.host,
        port=args.port,
        ir_path=Path(args.ir).resolve() if args.ir else DEFAULT_IR_PATH,
        load_edited=not args.fresh,
    )
    actual_host, actual_port = server.server_address[:2]
    print(f"Legal Design v2 · Split-Pane Lawyer Workspace -> http://{actual_host}:{actual_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down workspace server.")
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Legal Design v2 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_an = sub.add_parser("analyze", help="Ingest, extract, verify, and render a contract")
    p_an.add_argument("input", help="Path to PDF, DOCX, TXT, or MD contract")
    p_an.add_argument("--out-dir", default="outputs/v2_run", help="Output directory")
    p_an.add_argument("--name", default="", help="Optional output file stem")
    p_an.add_argument(
        "--jurisdiction",
        default=None,
        choices=["CH", "FR", "CONTRACT_ONLY", "ALL"],
        help="Target corpus (default: auto-detect)",
    )
    p_an.add_argument("--model", default=None, help="LLM model name (e.g. gemma4:31b-cloud)")
    p_an.add_argument("--local", action="store_true", help="Force local Ollama execution")
    p_an.add_argument(
        "--anonymize",
        action="store_true",
        help="Mask party entities, IBANs, UIDs, emails, and phones locally (Art. 321 CP)",
    )
    p_an.add_argument("--no-ocr", action="store_true", help="Disable OCR fallback on scanned PDFs")
    p_an.add_argument("--entailment", action="store_true", help="Enable Stage-2 LLM entailment check")
    p_an.add_argument("--no-pdf", action="store_true", help="Skip Typst PDF compilation")
    p_an.add_argument("--png", action="store_true", help="Also render PNG previews")
    p_an.add_argument("--ppi", type=int, default=180, help="PNG DPI when --png is set")
    p_an.add_argument("--strict", action="store_true", help="Exit 1 if any claim is unbound")
    p_an.set_defaults(func=_cmd_analyze)

    p_ren = sub.add_parser("render", help="Render an existing ContractIR JSON to Typst A4 PDF")
    p_ren.add_argument("ir_json", help="Path to ContractIR JSON")
    p_ren.add_argument("out_pdf", help="Output PDF path")
    p_ren.add_argument("--png-prefix", default="", help="Optional PNG prefix")
    p_ren.add_argument("--ppi", type=int, default=200, help="PNG PPI")
    p_ren.set_defaults(func=_cmd_render)

    p_ver = sub.add_parser("verify", help="Verify an existing ContractIR JSON")
    p_ver.add_argument("ir_json", help="Path to ContractIR JSON")
    p_ver.add_argument("--contract", default="", help="Optional original contract file")
    p_ver.add_argument("--strict", action="store_true", help="Exit 1 if any claim is unbound")
    p_ver.set_defaults(func=_cmd_verify)

    p_srv = sub.add_parser("serve", help="Start the Split-Pane Lawyer Workspace HTTP server")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--ir", default="", help="Optional starting ContractIR JSON path")
    p_srv.add_argument("--fresh", action="store_true", help="Ignore prior *_edited.json")
    p_srv.set_defaults(func=_cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
