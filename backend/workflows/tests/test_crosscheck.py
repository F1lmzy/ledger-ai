import pytest

from backend.workflows.crosscheck import PNG_MAGIC, settings, verify_crop
from backend.workflows.gateway import Denied
from backend.workflows.policy import Policy
from backend.workflows.vision import LiveUnavailable

PNG = PNG_MAGIC + b"crop"


@pytest.mark.asyncio
async def test_crosscheck_match_and_mismatch(monkeypatch):
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "secret")
    policy = Policy(ocr="remote")
    calls = []

    async def authorize():
        return policy

    async def send(endpoint, key, body):
        calls.append((endpoint, body["model"]))
        assert key == "secret" and body["temperature"] == 0.0
        return {"usage": {"total_tokens": 90},
                "choices": [{"message": {"content": " $18,520 \n"}, "finish_reason": "stop"}]}

    res = await verify_crop(policy, PNG, "$18,250", authorize, send)
    assert res == dict(status="mismatch", text="$18,520", model="deepseek-flash", revision="v1", tokens=90)
    ok = await verify_crop(policy, PNG, "$18,520", authorize, send)
    assert ok["status"] == "match"
    assert calls == [("api.deepseek.com", "deepseek-flash")] * 2


@pytest.mark.asyncio
async def test_crosscheck_guards(monkeypatch):
    for key in ("DURABLE_OCR_CROSSCHECK_KEY", "OPENCODE_GO_API_KEY", "OPENCODE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    policy = Policy(ocr="remote")

    async def authorize():
        return policy

    with pytest.raises(LiveUnavailable):
        await verify_crop(policy, PNG, "$1", authorize)

    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "secret")
    for mode in ("replay", "disabled"):
        with pytest.raises(Denied):
            await verify_crop(Policy(ocr=mode), PNG, "$1", authorize)

    async def changed():
        return Policy(ocr="replay")

    with pytest.raises(Denied):
        await verify_crop(policy, PNG, "$1", changed)

    with pytest.raises(LiveUnavailable):
        await verify_crop(policy, b"not-a-png", "$1", authorize)

    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "secret")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_HOST", "")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_MODEL", "")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_REVISION", "")
    assert settings("remote") == ("api.deepseek.com", "deepseek-flash", "v1", "secret")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_PATH", "/../bad")
    with pytest.raises(LiveUnavailable):
        settings("remote")


@pytest.mark.asyncio
async def test_crosscheck_match_unlocks_reading_and_clears_open_item():
    from dataclasses import dataclass
    from types import SimpleNamespace as NS
    from uuid import uuid4
    from backend.core.readings import binding, eligible, latest, latest_crosscheck, project, reading, review_items
    from packages.contracts.api import MatterLedgerResponse
    from packages.contracts.domain import PdfBoundingBox, PdfSpanLocator

    @dataclass
    class FakeItem:
        document: object
        spans: list
        inventory: dict

    vid, sid, mid = uuid4(), uuid4(), uuid4()
    loc = PdfSpanLocator(
        page=2,
        bboxes=[PdfBoundingBox(page=2, x0=0, y0=0, x1=10, y1=10, page_width=100, page_height=100)],
        crop_blob_sha256="b" * 64,
    )
    span = NS(id=sid, version_id=vid, text="$12,000,000", text_hash="h" * 64,
              locator=loc, confidence=0.95, verified_against_image=False)
    item = FakeItem(
        document=NS(filename="TermSheet.pdf"),
        spans=[span],
        inventory={"pages": [{"page": 2, "image_sha256": "a" * 64, "doclang_sha256": "c" * 64}]},
    )
    pin = binding(item, span)

    # 1. Pending reading -> blocked and emits OPEN_ITEM
    reviews = []
    project(item, latest(reviews), latest_crosscheck(reviews))
    assert not span.verified_against_image
    assert not eligible(item).spans
    led = MatterLedgerResponse(matter_id=mid)
    review_items(led, [item], reviews)
    assert len(led.issues) == 1 and "pending image reading" in led.issues[0].description

    # 2. DeepSeek mismatch -> still blocked and labeled as OCR mismatch
    reviews.append(dict(crosscheck=pin, status="mismatch", text="$12,500,000", model="deepseek-flash", revision="v1", tokens=40, at="now"))
    project(item, latest(reviews), latest_crosscheck(reviews))
    assert not span.verified_against_image
    led2 = MatterLedgerResponse(matter_id=mid)
    review_items(led2, [item], reviews)
    assert len(led2.issues) == 1 and "OCR mismatch" in led2.issues[0].description

    # 3. DeepSeek match -> unlocked for drafting and clears OPEN_ITEM, while human stays "pending"
    reviews.append(dict(crosscheck=pin, status="match", text="$12,000,000", model="deepseek-flash", revision="v1", tokens=40, at="now"))
    project(item, latest(reviews), latest_crosscheck(reviews))
    assert span.verified_against_image
    assert len(eligible(item).spans) == 1
    view = reading(item, span, latest(reviews), checks=latest_crosscheck(reviews))
    assert view["human"] == "pending" and view["verified"] is True
    led3 = MatterLedgerResponse(matter_id=mid)
    review_items(led3, [item], reviews)
    assert len(led3.issues) == 0

    # 4. Human dispute always overrides a model match
    reviews.append(dict(reading=pin, action="disputed", correction="$12,000,001", actor="counsel", at="now"))
    project(item, latest(reviews), latest_crosscheck(reviews))
    assert not span.verified_against_image
    assert not eligible(item).spans
    led4 = MatterLedgerResponse(matter_id=mid)
    review_items(led4, [item], reviews)
    assert len(led4.issues) == 1 and "disputed image reading" in led4.issues[0].description


@pytest.mark.asyncio
async def test_verify_crops_parallel_isolates_failures(monkeypatch):
    from backend.workflows.crosscheck import compare, verify_crops

    assert compare("“Helioform” – Series A", '"Helioform" - Series A') == "match"
    assert compare("$12,000,000", "$12,000,001") == "mismatch"

    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_KEY", "secret")
    policy = Policy(ocr="remote")

    async def authorize():
        return policy

    async def send(_endpoint, _key, body):
        # Fail second crop deterministically
        if len(body["messages"][0]["content"][0]["image_url"]["url"]) % 2 == 1:
            raise RuntimeError("transient")
        return {"usage": {"total_tokens": 50}, "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]}

    crops = [
        ("s1", "d1", {"span": "s1"}, "OK", PNG),
        ("s2", "d1", {"span": "s2"}, "OK", b"not-a-png"),
        ("s3", "d1", {"span": "s3"}, "DIFF", PNG),
    ]
    verified, failed = await verify_crops(policy, crops, authorize, concurrency=3, send=send)
    assert failed == 1
    assert len(verified) == 2
    assert {v[0]: v[3]["status"] for v in verified} == {"s1": "match", "s3": "mismatch"}


def test_crosscheck_opencode_go_fallback(monkeypatch):
    for key in (
        "DURABLE_OCR_CROSSCHECK_KEY",
        "DURABLE_OCR_CROSSCHECK_HOST",
        "DURABLE_OCR_CROSSCHECK_PATH",
        "DURABLE_OCR_CROSSCHECK_MODEL",
        "DURABLE_OCR_CROSSCHECK_REVISION",
        "OPENCODE_GO_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENCODE_API_KEY", "oc_sk_test")
    assert settings("remote") == ("opencode.ai/zen/go", "deepseek-v4.1-flash", "v1", "oc_sk_test")
    monkeypatch.setenv("DURABLE_OCR_CROSSCHECK_MODEL", "deepseek-v4.1-flash-fast")
    assert settings("remote")[1] == "deepseek-v4.1-flash-fast"
