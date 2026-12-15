from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject

from backend.pdf_policy import validate_pdf


def exhibit(action="/URI", uri="https://example.invalid/exhibit"):
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    widget = DictionaryObject({
        NameObject("/Subtype"): NameObject("/Widget"),
        NameObject("/FT"): NameObject("/Tx"),
        NameObject("/T"): TextStringObject("Witness"),
    })
    fields = ArrayObject([writer._add_object(widget)])
    writer.root_object[NameObject("/AcroForm")] = DictionaryObject({NameObject("/Fields"): fields})
    page[NameObject("/Annots")] = fields
    if action:
        link = DictionaryObject({
            NameObject("/S"): NameObject(action),
            NameObject("/URI"): TextStringObject(uri),
        })
        widget[NameObject("/A")] = writer._add_object(link)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_additional_actions_and_indirect_names():
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    action = DictionaryObject({
        NameObject("/S"): writer._add_object(NameObject("/JavaScript")),
        NameObject("/JS"): TextStringObject("void(0)"),
    })
    page[NameObject("/AA")] = DictionaryObject({NameObject("/O"): action})
    stream = BytesIO()
    writer.write(stream)
    with pytest.raises(ValueError, match="Active PDF"):
        validate_pdf(stream.getvalue())
    del page["/AA"]
    del action["/JS"]
    page[NameObject("/A")] = action
    stream = BytesIO()
    writer.write(stream)
    with pytest.raises(ValueError, match="Unsupported PDF"):
        validate_pdf(stream.getvalue())


def test_inert_forms_and_links():
    validate_pdf(exhibit(None))
    validate_pdf(exhibit())
    validate_pdf(exhibit(uri="mailto:counsel@example.invalid"))


@pytest.mark.parametrize("action", ["/JavaScript", "/Launch", "/SubmitForm", "/GoToR"])
def test_active_form(action):
    with pytest.raises(ValueError):
        validate_pdf(exhibit(action))


def test_release_rechecks_legacy_bytes():
    import asyncio
    from hashlib import sha256
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from backend.api.tests.test_isolation import sample
    from backend.processing import released

    doc, _ = sample()
    doc = doc.model_copy(update={"filename": "exhibit.pdf", "role": "source_pdf"})
    data = exhibit()
    version = SimpleNamespace(
        id=doc.head_version_id, document_id=doc.id, blob_sha256=sha256(data).hexdigest()
    )
    db = SimpleNamespace(docs={doc.id: doc}, read=AsyncMock(return_value=data))
    assert asyncio.run(released(db, version)) == data
    db.read.return_value = exhibit("/Launch")
    with pytest.raises(HTTPException, match="Unsupported PDF"):
        asyncio.run(released(db, version))


def test_external_handler():
    with pytest.raises(ValueError):
        validate_pdf(exhibit(uri="file:///tmp/test"))
