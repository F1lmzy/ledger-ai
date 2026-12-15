"""Private, opt-in Helioform sample. Never load generated outputs."""

import os
import shutil
import subprocess

import pdfplumber
from openpyxl import load_workbook

from evals.benchmark import ROOM

from . import Prerequisite
from .clauses import PLAN, TERMS, capitalization, financing
from .positions import BOARD, CAP, SAFE, disputes
from .schema import Case


def private_room():
    uno = os.getenv("UNO_PYTHON", "/usr/bin/python3")
    if not shutil.which("soffice") or not shutil.which(uno):
        raise Prerequisite("Helioform requires LibreOffice and PyUNO")
    if subprocess.run([uno, "-I", "-c", "import uno"], capture_output=True).returncode:
        raise Prerequisite("PyUNO unavailable")
    return ROOM


def prepare(folder):
    paths = sorted(p for p in folder.rglob("*") if p.suffix in {".docx", ".pdf", ".xlsx"})
    files = {p.name: p for p in paths}
    if len(files) != 38 or not {CAP, TERMS, PLAN, BOARD, SAFE} <= files.keys():
        raise Prerequisite("Incomplete Helioform room")
    target, = (p.name for p in paths if p.suffix == ".docx")

    def page(name, number):
        with pdfplumber.open(files[name]) as pdf:
            return " ".join(pdf.pages[number - 1].extract_text().split())

    sheet = load_workbook(files[CAP])["Summary"]
    return Case(
        version=1, name="helioform", authorship="engineer", target=target,
        instruction="Draft the Series A SPA from the term sheet and data room.",
        sources=[name for name in files if name != target],
        decisions=[
            *financing(target, page(TERMS, 1)),
            *capitalization(sheet, page(PLAN, 5)),
            *disputes(sheet, page(BOARD, 4), page(SAFE, 1)),
        ],
        forbidden=["ninety (90) days"],
        other_blanks=[
            "[___]", "[__]", "[____]", "[______]", "[insert Plan Year and Name]",
            "[monthly]", "[name of lead Purchaser]", "[Insert Company Name]",
            "[Insert Investor Name]", "[Company name]",
        ],
    )
