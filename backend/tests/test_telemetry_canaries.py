"""Canary redaction tests across telemetry sinks, logs, and Prometheus output."""

from __future__ import annotations

import json
import logging
from uuid import uuid4

from backend import telemetry as tel


CANARIES = {
    "instruction": "CANARY_INSTR_SECRET_CLAUSE_991",
    "quote": "CANARY_QUOTE_ESCROW_AMOUNT_442",
    "filename": "CANARY_FILE_Series_A_SPA_Confidential.docx",
    "url": "https://secret.example/api/matters/123?q=CANARY_URL_QUERY_773",
    "query": "CANARY_QUERY_TERM_884",
    "cookie": "CF_Authorization=CANARY_COOKIE_JWT_555",
    "provider_error": "Upstream error: CANARY_PROVIDER_BODY_666",
    "tenant": "CANARY_TENANT_ALDER_LLP",
    "user": "CANARY_USER_PARTNER_UUID",
    "run_id": "CANARY_RUN_ID_111",
    "document_id": "CANARY_DOC_ID_222",
    "object_id": "CANARY_OBJ_SHA_333",
}


def test_canaries_never_appear_in_events_logs_or_prometheus(caplog):
    tel.metrics.reset()
    tel.clear_sinks()
    captured: list[dict] = []
    tel.add_sink(captured.append)

    cid = str(uuid4())
    with caplog.at_level(logging.INFO, logger="ledger.telemetry"):
        rec = tel.emit(
            "http.request",
            "dependency_error",
            duration_ms=14.2,
            correlation=cid,
            fields={
                "bytes": 1024,
                "instruction": CANARIES["instruction"],
                "quote": CANARIES["quote"],
                "filename": CANARIES["filename"],
                "url": CANARIES["url"],
                "query": CANARIES["query"],
                "cookie": CANARIES["cookie"],
                "provider_error": CANARIES["provider_error"],
            },
            route=CANARIES["url"],
            reason=CANARIES["provider_error"],
            tenant=CANARIES["tenant"],
            user=CANARIES["user"],
            run_id=CANARIES["run_id"],
            document_id=CANARIES["document_id"],
            object_id=CANARIES["object_id"],
        )

    assert rec["correlation"] == cid
    assert rec["labels"] == {"reason": "other", "route": "other"}
    assert rec["fields"] == {"bytes": 1024}

    prom = tel.metrics.prometheus()
    assert 'ledger_op_total{op="http.request",outcome="dependency_error",reason="other",route="other"} 1' in prom
    assert 'ledger_op_duration_ms_count{op="http.request",outcome="dependency_error"} 1' in prom

    combined = json.dumps(
        {"events": captured, "prom": prom, "snap": tel.metrics.snapshot(), "logs": caplog.text}
    )
    for key, value in CANARIES.items():
        assert value not in combined, f"canary leaked via {key}"
    tel.clear_sinks()


def test_canary_correlation_and_untrusted_op_normalized(caplog):
    tel.metrics.reset()
    with caplog.at_level(logging.INFO, logger="ledger.telemetry"):
        rec = tel.emit(
            CANARIES["filename"],
            CANARIES["provider_error"],
            correlation=CANARIES["cookie"],
        )
    assert rec["op"] == "http.request"
    assert rec["outcome"] == "internal_error"
    assert rec["correlation"] is None
    for value in (CANARIES["filename"], CANARIES["provider_error"], CANARIES["cookie"]):
        assert value not in caplog.text
        assert value not in tel.metrics.prometheus()
