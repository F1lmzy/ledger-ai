import shutil
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document

from backend.core.conversion import ConversionEngine, write_manifest
from packages.contracts import ConversionEngine as Protocol
from packages.contracts import ConversionReport, ExportFormat, OcrPageOutput

ROOM = Path("AGENT-DEV-DOCS/Helioform Data Room")


class Replay:
    async def process_page(self, page):
        assert page.page_number == 2 and page.image_png_bytes.startswith(b"\x89PNG")
        return OcrPageOutput(
            2, "<doclang><text>Replay scan</text></doclang>", [], "replay"
        )


def test_digital_pdf():
    path = next(ROOM.rglob("Offer Letter - Sam*.pdf"))
    out, report = ConversionEngine().convert(
        path.read_bytes(), source_filename=path.name, target_format=ExportFormat.DOCX
    )
    assert not report.ocr_pages
    assert any("Sam" in p.text for p in Document(BytesIO(out)).paragraphs)


def test_e11_mixed(tmp_path):
    engine = ConversionEngine(Replay())
    assert isinstance(engine, Protocol)
    path = next(ROOM.glob("*.pdf"))
    out, report = engine.convert(
        path.read_bytes(), source_filename=path.name, target_format=ExportFormat.DOCX
    )
    text = " ".join(p.text for p in Document(BytesIO(out)).paragraphs)
    assert "TERM SHEET" in text and "Replay scan" in text
    assert report.page_count == 3 and report.ocr_pages == [2] and report.losses
    assert report.output_blob_sha256 == sha256(out).hexdigest()
    manifest = write_manifest(report, tmp_path)
    assert manifest.name == "conversion_report.json"
    assert ConversionReport.model_validate_json(manifest.read_bytes()) == report


@pytest.mark.skipif(not shutil.which("soffice"), reason="Requires LibreOffice + PyUNO")
@pytest.mark.parametrize("suffix", ["docx", "xlsx"])
def test_e11_pdf(suffix):
    path = next(ROOM.rglob("*." + suffix))
    output, report = ConversionEngine().convert(
        path.read_bytes(), source_filename=path.name, target_format=ExportFormat.PDF
    )
    assert output.startswith(b"%PDF-") and report.page_count > 0
