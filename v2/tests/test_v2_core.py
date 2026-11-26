"""Core unit & HTTP API smoke tests for Legal Design v2."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest
from pydantic import ValidationError

from v2.corpus import SwissCorpusDB
from v2.schema import SCHEMA_VERSION, ContractIR, Evidence
from v2.verify import verify_ir
from v2.web.server import create_server

ROOT = Path(__file__).resolve().parent.parent.parent
SAMPLE_IR_PATH = ROOT / "v2" / "samples" / "mandat_suisse_ir.json"


def _load_sample_ir() -> ContractIR:
    raw = json.loads(SAMPLE_IR_PATH.read_text(encoding="utf-8"))
    return ContractIR.model_validate(raw)


def _http_request(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: Dict[str, Any] | None = None,
) -> Tuple[int, str, bytes]:
    url = f"{base_url}{path}"
    data = None
    headers: Dict[str, str] = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


# ---------------------------------------------------------------------------
# 1. ContractIR validation & round-trip JSON determinism
# ---------------------------------------------------------------------------


def test_contract_ir_validation_and_roundtrip_determinism() -> None:
    ir = _load_sample_ir()

    assert ir.schema_version == SCHEMA_VERSION
    assert ir.jurisdiction == "CH"
    assert len(ir.clauses) == 6
    assert [c.id for c in ir.clauses] == ["C1", "C2", "C3", "C4", "C5", "C6"]
    assert ir.audit.verified_contract_claims == 17
    assert ir.audit.verified_statutes == 8
    assert ir.audit.unbound_claims == 0

    # Round-trip JSON determinism
    dumped_1 = json.dumps(ir.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    reloaded = ContractIR.model_validate_json(dumped_1)
    dumped_2 = json.dumps(reloaded.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    assert dumped_1 == dumped_2
    assert reloaded == ir


def test_contract_ir_rejects_invalid_enum_values() -> None:
    raw = json.loads(SAMPLE_IR_PATH.read_text(encoding="utf-8"))
    raw["status"] = "invalid_status_value"
    with pytest.raises(ValidationError):
        ContractIR.model_validate(raw)


# ---------------------------------------------------------------------------
# 2. SwissCorpusDB exact lookups & FTS5 BM25 search
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "article", "expected_short"),
    [
        ("CO", "404", "CO"),
        ("CO", "685b", "CO"),
        ("LPD", "9", "LPD"),
        ("LCD", "8", "LCD"),
    ],
)
def test_swiss_corpus_exact_lookups(code: str, article: str, expected_short: str) -> None:
    db = SwissCorpusDB()
    row = db.get_article(code, article)
    assert row is not None, f"Expected {code} art. {article} in Fedlex SQLite DB"
    assert row["short_code"] == expected_short
    assert row["article"] == article
    assert "fedlex.admin.ch" in row["official_url"]
    assert row["version_date"]
    assert len(row["text"]) > 15


def test_swiss_corpus_alias_normalization_and_fts5_search() -> None:
    db = SwissCorpusDB()

    # Alias & paragraph stripping
    row_alias = db.get_article("RS 220", "art. 404 al. 1")
    assert row_alias is not None
    assert row_alias["article"] == "404"

    row_nlpd = db.get_article("nLPD", "Art. 9")
    assert row_nlpd is not None
    assert row_nlpd["short_code"] == "LPD"

    # FTS5 BM25 search across CO
    hits_mandat = db.search("mandat révoqué répudié temps inopportun", limit=8, codes=["CO"])
    assert hits_mandat
    assert any(h["article"] == "404" and h["short_code"] == "CO" for h in hits_mandat)

    # FTS5 BM25 search across LPD
    hits_lpd = db.search("violation sécurité données", limit=8, codes=["LPD"])
    assert hits_lpd
    assert all(h["short_code"] == "LPD" for h in hits_lpd)
    assert any(h["article"] == "24" for h in hits_lpd)

    # Stats check
    stats = db.stats()
    assert stats["total"] > 2000
    short_codes = {c["short_code"] for c in stats["codes"]}
    assert {"CO", "CC", "LPD", "LCD", "LSFin"}.issubset(short_codes)


# ---------------------------------------------------------------------------
# 3. Deterministic verification: unbound quotes & template placeholders
# ---------------------------------------------------------------------------


def test_verify_ir_catches_hallucinated_quote_as_unbound() -> None:
    ir = _load_sample_ir()
    ir.money_terms[0].quote = "Les honoraires inventés s'élèvent à CHF 999'999.- hors TVA."
    ir.statutes.append(
        Evidence(
            kind="statute",
            label="CO art. 99999",
            code="CO",
            article="99999",
            state="verified_statute",
        )
    )

    verified = verify_ir(ir)
    assert verified.money_terms[0].state == "unbound"
    assert verified.audit.unbound_claims == 1
    assert verified.audit.verified_contract_claims == 16
    assert verified.statutes[-1].state == "cited_unverified"
    assert verified.audit.verified_statutes == 8


def test_verify_ir_flags_unfilled_placeholders_as_draft_template() -> None:
    ir = _load_sample_ir()
    ir.status = "review_ready"
    template_contract = (
        "Article 1 — Objet\n"
        "Le présent contrat est conclu entre [NOM_MANDANT] et [NOM_MANDATAIRE] "
        "pour un montant forfaitaire de [MONTANT_CHF].\n"
    )

    verified = verify_ir(ir, contract_text=template_contract)
    assert verified.template_placeholders == 3
    assert verified.audit.template_placeholders == 3
    assert verified.status == "draft_template"
    assert len(verified.audit.document_sha256) == 16


# ---------------------------------------------------------------------------
# 4. Live HTTP API smoke test (ephemeral port, hermetic temp edited file)
# ---------------------------------------------------------------------------


@pytest.fixture()
def live_server(tmp_path: Path):
    edited_path = tmp_path / "mandat_suisse_ir_edited.json"
    bakeoff_dir = tmp_path / "bakeoff"
    bakeoff_dir.mkdir(parents=True, exist_ok=True)
    # Create a tiny valid PDF stub for html export test
    (bakeoff_dir / "html_brief.pdf").write_bytes(b"%PDF-1.4\n%stub\n%%EOF\n")

    server = create_server(
        host="127.0.0.1",
        port=0,
        ir_path=SAMPLE_IR_PATH,
        edited_path=edited_path,
        bakeoff_dir=bakeoff_dir,
        load_edited=False,
        quiet=True,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {
            "base_url": f"http://127.0.0.1:{port}",
            "edited_path": edited_path,
            "bakeoff_dir": bakeoff_dir,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_http_api_smoke_and_audit_trail(live_server: Dict[str, Any]) -> None:
    base_url = live_server["base_url"]
    edited_path: Path = live_server["edited_path"]
    pristine_before = SAMPLE_IR_PATH.read_text(encoding="utf-8")

    # 1. GET / serves index.html
    status, ctype, body = _http_request(base_url, "/")
    assert status == 200
    assert "text/html" in ctype
    assert b"Legal Design v2" in body

    # 2. GET /api/ir returns validated ContractIR
    status, ctype, body = _http_request(base_url, "/api/ir")
    assert status == 200
    assert "application/json" in ctype
    ir_data = json.loads(body.decode("utf-8"))
    validated = ContractIR.model_validate(ir_data)
    assert validated.doc_id == "mandat-suisse-conseil-chf-01"
    assert validated.audit.edits == []

    # 3. GET /api/corpus/search?q=...
    qs = urllib.parse.urlencode({"q": "CO 404"})
    status, _, body = _http_request(base_url, f"/api/corpus/search?{qs}")
    assert status == 200
    search_data = json.loads(body.decode("utf-8"))
    assert search_data["count"] >= 1
    top = search_data["results"][0]
    assert top["short_code"] == "CO"
    assert top["article"] == "404"
    assert "fedlex.admin.ch" in top["official_url"]
    assert top["version_date"]

    # 4. GET /api/corpus/article?code=CO&article=404
    status, _, body = _http_request(base_url, "/api/corpus/article?code=CO&article=404")
    assert status == 200
    art = json.loads(body.decode("utf-8"))
    assert art["label"] == "CO art. 404"
    assert "fedlex.admin.ch" in art["official_url"]

    # Missing params -> 400; nonexistent article -> 404
    status, _, _ = _http_request(base_url, "/api/corpus/article?code=CO")
    assert status == 400
    status, _, _ = _http_request(base_url, "/api/corpus/article?code=CO&article=999999")
    assert status == 404

    # 5. POST /api/ir/edit updates executive_answer & nested fields and logs immutable audit trail
    old_exec = ir_data["executive_answer"]
    new_exec = "Mandat suisse CHF 85'000.- HT validé après revue avocat (CO art. 404 et LPD art. 9/24)."
    status, _, body = _http_request(
        base_url,
        "/api/ir/edit",
        method="POST",
        payload={
            "path": "executive_answer",
            "value": new_exec,
            "reviewer": "Me. Claire Rochat",
        },
    )
    assert status == 200
    updated_1 = json.loads(body.decode("utf-8"))
    assert updated_1["executive_answer"] == new_exec
    assert len(updated_1["audit"]["edits"]) == 1
    edit_0 = updated_1["audit"]["edits"][0]
    assert edit_0["reviewer"] == "Me. Claire Rochat"
    assert edit_0["path"] == "executive_answer"
    assert edit_0["old_value"] == old_exec
    assert edit_0["new_value"] == new_exec
    assert edit_0["ts"].endswith("Z")

    # Nested list edit: obligations.0.action
    old_action = updated_1["obligations"][0]["action"]
    new_action = "Verser CHF 85'000.- HT en 3 tranches sur facture conforme."
    status, _, body = _http_request(
        base_url,
        "/api/ir/edit",
        method="POST",
        payload={
            "path": "obligations.0.action",
            "value": new_action,
            "reviewer": "Me. Claire Rochat",
        },
    )
    assert status == 200
    updated_2 = json.loads(body.decode("utf-8"))
    assert updated_2["obligations"][0]["action"] == new_action
    assert len(updated_2["audit"]["edits"]) == 2
    assert updated_2["audit"]["edits"][1]["old_value"] == old_action
    assert updated_2["audit"]["edits"][1]["new_value"] == new_action

    # No-op re-POST of unchanged value must not append a duplicate audit entry
    status, _, body = _http_request(
        base_url,
        "/api/ir/edit",
        method="POST",
        payload={
            "path": "obligations.0.action",
            "value": new_action,
            "reviewer": "Me. Claire Rochat",
        },
    )
    assert status == 200
    noop_resp = json.loads(body.decode("utf-8"))
    assert len(noop_resp["audit"]["edits"]) == 2

    # Verify edited file was persisted and pristine sample was NOT modified
    assert edited_path.exists()
    persisted = ContractIR.model_validate(json.loads(edited_path.read_text(encoding="utf-8")))
    assert persisted.executive_answer == new_exec
    assert len(persisted.audit.edits) == 2
    assert SAMPLE_IR_PATH.read_text(encoding="utf-8") == pristine_before

    # Immutable field rejection -> 400; invalid Pydantic enum -> 422
    status, _, _ = _http_request(
        base_url,
        "/api/ir/edit",
        method="POST",
        payload={"path": "clauses.0.text", "value": "Tampered", "reviewer": "Bad"},
    )
    assert status == 400

    status, _, _ = _http_request(
        base_url,
        "/api/ir/edit",
        method="POST",
        payload={"path": "status", "value": "not_a_real_status", "reviewer": "Me. Test"},
    )
    assert status == 422

    # 6. GET /api/export/typst compiles fresh Typst PDF reflecting inline edits; legacy engines rejected
    status, ctype, pdf_bytes = _http_request(base_url, "/api/export/typst")
    assert status == 200
    assert ctype == "application/pdf"
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 5000

    for deprecated in ("html", "latex", "unknown_engine"):
        status, _, _ = _http_request(base_url, f"/api/export/{deprecated}")
        assert status == 400
