"""Bounded operational telemetry contract. Never emit legal text or entity IDs."""

from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict
from contextlib import contextmanager
from threading import Lock
from uuid import UUID

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

OPERATIONS = frozenset({
    "http.request", "http.sse", "storage.put", "storage.get", "storage.promote",
    "storage.exists", "storage.checksum", "db.reserve", "db.connect", "db.tx",
    "db.checkpoint", "db.pool_stats", "dispatch.enqueue", "dispatch.send",
    "dispatch.deliver", "dispatch.checkpoint", "dispatch.terminal",
    "ingestion.wait", "ingestion.attempt",
    "inference.call", "ocr.page", "ocr.crosscheck", "reading.state",
    "legal.redline", "legal.excel", "legal.proposal", "legal.approval",
    "legal.export", "isolation.job", "isolation.probe", "recovery.backup",
    "recovery.verify", "recovery.restore", "recovery.clearance", "admission.gate",
})
OUTCOMES = frozenset({
    "ok", "business_denied", "client_error", "conflict", "timeout", "saturation",
    "dependency_error", "checksum_mismatch", "unsupported", "unknown", "internal_error",
})
LABELS: dict[str, frozenset[str]] = {
    "op": OPERATIONS,
    "outcome": OUTCOMES,
    "route": frozenset({
        "upload_url", "put_upload", "register", "download", "events", "start",
        "progress", "ingest", "due_ingestions",
        "run_status", "review", "span", "crop_image", "inventory", "ledger",
        "resolve", "health", "live", "me", "matters", "proposals", "approval",
        "export", "editor", "internal_step", "internal_process", "internal_metrics", "other",
    }),
    "status_class": frozenset({"2xx", "3xx", "4xx", "5xx", "disconnect", "error"}),
    "backend": frozenset({"r2", "local", "memory", "postgres", "cloudflare", "temporal", "docker", "broker", "other"}),
    "checkpoint": frozenset({"0", "1", "terminal", "other"}),
    "work_kind": frozenset({"word_replay", "advisory", "excel_scoped", "ocr_page", "crop_crosscheck"}),
    "warmth": frozenset({"cold", "warm", "unknown"}),
    "reading_state": frozenset({"pending", "disputed", "confirmed", "crosscheck_match", "crosscheck_mismatch"}),
    "gate": frozenset({
        "applied", "PROTECTED_REVISION", "ANCHOR_STALE_CONFLICT", "SUBSTRING_NOT_FOUND",
        "CASCADE_WARNING", "citation_rejected", "excel_recalc_error", "stale_proposal",
        "approved", "invalidated", "superseded_download", "complex_doc_refusal",
        "unsupported_format", "conversion_crash", "other",
    }),
    "runtime": frozenset({"cloudflare", "temporal", "local"}),
    "reason": frozenset({
        "revoked_grant", "stale_evidence", "policy_changed", "budget_exhausted",
        "unknown_cost", "retry", "duplicate", "cancelled", "pool_timeout",
        "serialization", "deadlock", "capability", "fair_queue", "other",
    }),
}
BUCKETS = (5.0, 15.0, 50.0, 150.0, 500.0, 1500.0, 5000.0, 15000.0, 55000.0)


def valid_correlation(value: object) -> str | None:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str):
        low = value.strip().lower()
        return low if UUID_RE.match(low) else None
    return None


def clean_labels(raw: dict[str, object]) -> tuple[tuple[str, str], ...]:
    out = []
    for k in sorted(raw):
        if (allowed := LABELS.get(k)) is not None:
            v = str(raw[k])
            out.append((k, v if v in allowed else ("other" if "other" in allowed else "unknown")))
    return tuple(out)


def clean_fields(raw: dict[str, object] | None) -> dict[str, int | float | bool]:
    return {} if not raw else {
        k: v for k, v in raw.items()
        if isinstance(k, str) and k.isidentifier() and isinstance(v, (int, float, bool))
    }


def _fmt(lbls: tuple[tuple[str, str], ...]) -> str:
    return "" if not lbls else "{" + ",".join(f'{k}="{v}"' for k, v in lbls) + "}"


class Metrics:
    def __init__(self) -> None:
        self._lock = Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.counters = defaultdict(float)
            self.gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
            self.histograms = defaultdict(list)
            self.states: dict[str, str] = {}

    def inc(self, name: str, amount: float = 1.0, **labels: object) -> None:
        with self._lock:
            self.counters[(name, clean_labels(labels))] += amount

    def gauge(self, name: str, value: float | None, **labels: object) -> None:
        key = (name, clean_labels(labels))
        with self._lock:
            if value is None:
                self.gauges.pop(key, None)
                self.states[name] = "unknown"
            else:
                self.gauges[key] = float(value)
                self.states[name] = "known"

    def observe(self, name: str, value: float, **labels: object) -> None:
        with self._lock:
            samples = self.histograms[(name, clean_labels(labels))]
            samples.append(float(value))
            if len(samples) > 4096:
                del samples[:-4096]

    def counter(self, name: str, **labels: object) -> float:
        with self._lock:
            return self.counters.get((name, clean_labels(labels)), 0.0)

    def prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            for (n, l), v in sorted(self.counters.items()):
                lines.append(f"{n}{_fmt(l)} {v:g}")
            for (n, l), v in sorted(self.gauges.items()):
                lines.append(f"{n}{_fmt(l)} {v:g}")
            for (n, l), vs in sorted(self.histograms.items()):
                lines += [f"{n}_count{_fmt(l)} {len(vs)}", f"{n}_sum{_fmt(l)} {sum(vs):g}"]
                lines += [f"{n}_bucket{_fmt((*l, ('le', str(b))))} {sum(1 for x in vs if x <= b)}" for b in BUCKETS]
                lines.append(f"{n}_bucket{_fmt((*l, ('le', '+Inf')))} {len(vs)}")
        return "\n".join(lines) + ("\n" if lines else "")

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "counters": {f"{n}{_fmt(l)}": v for (n, l), v in sorted(self.counters.items())},
                "gauges": {f"{n}{_fmt(l)}": v for (n, l), v in sorted(self.gauges.items())},
                "histograms": {
                    f"{n}{_fmt(l)}": {"count": len(v), "sum": round(sum(v), 3), "max": round(max(v), 3)}
                    for (n, l), v in sorted(self.histograms.items()) if v
                },
                "states": dict(self.states),
            }


metrics = Metrics()
_log = logging.getLogger("ledger.telemetry")
_sinks: list = []


def add_sink(fn) -> None: _sinks.append(fn)
def clear_sinks() -> None: _sinks.clear()


def emit(op: str, outcome: str = "ok", *, duration_ms: float | None = None,
         correlation: object = None, fields: dict[str, object] | None = None, **labels: object) -> dict[str, object]:
    safe_op = op if op in OPERATIONS else "http.request"
    safe_out = outcome if outcome in OUTCOMES else "internal_error"
    lbls = dict(clean_labels(labels))
    record: dict[str, object] = {
        "ts": round(time.time(), 3), "op": safe_op, "outcome": safe_out,
        "correlation": valid_correlation(correlation), "labels": lbls, "fields": clean_fields(fields),
    }
    if duration_ms is not None:
        record["duration_ms"] = round(float(duration_ms), 3)
        metrics.observe("ledger_op_duration_ms", float(duration_ms), op=safe_op, outcome=safe_out)
    metrics.inc("ledger_op_total", 1.0, op=safe_op, outcome=safe_out, **lbls)
    try:
        _log.info(json.dumps(record, sort_keys=True))
        for sink in list(_sinks):
            try:
                sink(record)
            except Exception:
                pass
    except Exception:
        pass
    return record


@contextmanager
def timer(op: str, *, correlation: object = None, **labels: object):
    start = time.monotonic()
    state = {"outcome": "ok", "fields": {}}
    try:
        yield state
    except Exception:
        state["outcome"] = "internal_error" if state["outcome"] == "ok" else state["outcome"]
        raise
    finally:
        emit(op, state["outcome"], duration_ms=(time.monotonic() - start) * 1000.0,
             correlation=correlation, fields=state["fields"], **labels)
