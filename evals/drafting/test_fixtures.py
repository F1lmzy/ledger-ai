from zipfile import ZipFile

from pypdf import PdfReader

from . import juniper


def test_juniper(tmp_path):
    case = juniper.prepare(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([case.target, *case.sources])
    with ZipFile(tmp_path / case.target) as doc:
        xml = doc.read("word/document.xml")
    assert b"<w:ins " in xml and b"Prior Counsel" in xml
    assert b"750,000" not in xml and b"[payment]" in xml
    for decision in case.decisions:
        assert decision.key.encode() not in xml
        for ref in decision.requires:
            assert ref.quote in PdfReader(tmp_path / ref.file).pages[0].extract_text()
