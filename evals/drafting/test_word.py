from lxml import etree as xml

from .juniper import prepare
from .word import W, project, read_word


def test_existing_insertion(tmp_path):
    case = prepare(tmp_path)
    p = read_word((tmp_path / case.target).read_bytes())[-1]
    assert p.accepted == p.before_agent == "Notice must be delivered by courier only."
    assert p.rejected == "Notice must be delivered "
    assert len(p.prior) == 1


def test_agent_only_and_global_views():
    p = xml.fromstring(f"""<w:p xmlns:w="{W[1:-1]}">
        <w:ins w:author="Other"><w:r><w:t>Cash:</w:t></w:r></w:ins>
        <w:commentRangeStart w:id="1"/>
        <w:del w:author="ledger-ai"><w:r><w:delText>[ ]</w:delText></w:r></w:del>
        <w:ins w:author="ledger-ai"><w:r><w:t>100</w:t></w:r></w:ins>
        <w:commentRangeEnd w:id="1"/>
    </w:p>""")
    result = project(p, {"1": "source"})
    assert result.accepted == "Cash:100"
    assert result.rejected == "[ ]"
    assert result.before_agent == "Cash:[ ]"
    assert result.notes == [(5, 8, "source")]
