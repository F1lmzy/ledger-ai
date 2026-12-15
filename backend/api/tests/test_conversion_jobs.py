import asyncio
from hashlib import sha256

from backend.api.tests.test_isolation import sample
from backend.processing import convert, distribution
from packages.contracts.enums import DocumentRole


def test_writer_review_and_distribution():
    doc, data = sample()
    pdf, report = asyncio.run(convert(doc, data, "pdf"))
    assert pdf.startswith(b"%PDF-")
    assert report.source_blob_sha256 == sha256(data).hexdigest()
    assert report.output_blob_sha256 == sha256(pdf).hexdigest()

    clean = asyncio.run(distribution(doc, data))
    assert clean.startswith(b"%PDF-") and clean != pdf
    assert sha256(data).hexdigest() == doc.original_blob_sha256


def test_digital_pdf_conversion():
    doc, data = sample()
    pdf = asyncio.run(distribution(doc, data))
    source = doc.model_copy(update={
        "filename": "clean.pdf", "role": DocumentRole.SOURCE_PDF,
        "original_blob_sha256": sha256(pdf).hexdigest(),
    })
    result, report = asyncio.run(convert(source, pdf, "docx"))
    assert result.startswith(b"PK")
    assert report.source_blob_sha256 == source.original_blob_sha256
    assert report.output_blob_sha256 == sha256(result).hexdigest()
