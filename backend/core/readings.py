"""Review whole source regions, including names we cannot reliably classify."""

import json
from dataclasses import replace
from hashlib import sha256

from backend.core.evidence import align_quote


def binding(item, span):
    loc = span.locator
    if not getattr(loc, "crop_blob_sha256", None):
        return None
    page = next((p for p in item.inventory.get("pages", []) if p["page"] == loc.page), {})
    if not page.get("image_sha256") or not page.get("doclang_sha256"):
        return None
    return dict(
        version=str(span.version_id), span=str(span.id), text=span.text_hash,
        raster=page["image_sha256"], transcript=page["doclang_sha256"],
        region=loc.model_dump(mode="json"),
    )


def fingerprint(pin):
    return sha256(json.dumps(pin, sort_keys=True).encode()).hexdigest()


def latest(reviews):
    return {r["reading"]["span"]: r for r in reviews if "reading" in r}


def latest_crosscheck(reviews):
    return {r["crosscheck"]["span"]: r for r in reviews if "crosscheck" in r}


def reading(item, span, decisions, quote=None, checks=None):
    pin = binding(item, span)
    if not pin:
        return None
    prior = decisions.get(str(span.id), {})
    if prior.get("reading") != pin:
        prior = {}
    check = (checks or {}).get(str(span.id), {})
    if check.get("crosscheck") != pin:
        check = None
    else:
        check = {k: check[k] for k in ("status", "text", "model", "revision", "tokens", "at")}
    match = "unchecked"
    if quote is not None:
        match = "matched" if align_quote(span.text, quote) else "mismatch"
    human = prior.get("action", "pending")
    cc_status = (check or {}).get("status")
    return dict(
        fingerprint=fingerprint(pin), quote=match, confidence=span.confidence,
        human=human, correction=prior.get("correction"),
        actor=prior.get("actor"), at=prior.get("at"), crosscheck=check,
        verified=bool(human == "confirmed" or (human != "disputed" and cc_status == "match")),
    )


def project(item, decisions, checks=None):
    for span in item.spans:
        if not getattr(span.locator, "crop_blob_sha256", None):
            continue
        status = reading(item, span, decisions, checks=checks)
        span.verified_against_image = bool(status and status["verified"])


def eligible(item):
    """Unconfirmed image text remains navigable but not a drafting input."""
    return replace(item, spans=[
        s for s in item.spans
        if not getattr(s.locator, "crop_blob_sha256", None) or s.verified_against_image
    ])


def review_items(ledger, items, reviews):
    from backend.core.ledger import issue
    from packages.contracts import IssueType

    decisions = latest(reviews)
    checks = latest_crosscheck(reviews)
    for item in items:
        for span in item.spans:
            status = reading(item, span, decisions, checks=checks)
            if not status or status["verified"]:
                continue
            label = f"{item.document.filename} p.{span.locator.page}"
            cc = status.get("crosscheck") or {}
            if cc.get("status") == "mismatch" and status["human"] == "pending":
                message = f"{label}: OCR mismatch ({cc.get('model', 'crosscheck')}). Inspect the source crop."
            else:
                message = f"{label}: {status['human']} image reading. Inspect the source crop."
            # Include the span in the stable issue identity, not as a Word anchor.
            finding = issue(ledger, IssueType.OPEN_ITEM, message, identity=str(span.id))
            finding.resolution_json = {"reading": str(span.id), "version": str(span.version_id)}
