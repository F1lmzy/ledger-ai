from openpyxl import Workbook

from .judge import judge
from .mapping import Reading
from .positions import disputes


def test_correcting_one_grant_removes_one_dispute():
    sheet = Workbook().active
    sheet["A8"], sheet["C8"] = "Sam Ruiz", 15000
    sheet["A9"], sheet["C9"] = "Mei Chen", 25000
    sheet["A13"], sheet["G13"] = "Foxglove Ventures, LLC", 250000
    board = "Mei Chen 15,000 Sam Ruiz 25,000"
    safe = "payment by Foxglove Ventures, LLC (Investor) of $300,000"
    mei, sam, fox = disputes(sheet, board, safe)
    assert mei.disputed == ("25000", "15000")
    assert sam.disputed == ("15000", "25000")
    assert fox.disputed == ("250000", "300000")
    sheet["C9"] = 15000
    assert list(disputes(sheet, board, safe)) == [sam, fox]

    issue = Reading("Mei Chen: 25,000 vs 15,000", links=mei.requires)
    assert judge(mei, None, issue) == "correct"
    issue.links = sam.requires
    assert judge(mei, None, issue) == "unsupported_conflict"
    issue.value = "Mei Chen: 25000 vs 125000"
    assert judge(mei, None, issue) == "wrong_conflict"
