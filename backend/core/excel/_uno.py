"""Private subprocess. Never save a Calc round-trip over the OOXML package."""

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import uno
from com.sun.star.connection import NoConnectException


def properties(**kwargs):
    result = []
    for name, value in kwargs.items():
        prop = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
        prop.Name, prop.Value = name, value
        result.append(prop)
    return tuple(result)


def connect(pipe, process):
    context = uno.getComponentContext()
    resolver = context.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", context
    )
    while process.poll() is None:
        try:
            remote = resolver.resolve(f"uno:{pipe};urp;StarOffice.ComponentContext")
            return remote.ServiceManager.createInstanceWithContext(
                "com.sun.star.frame.Desktop", remote
            )
        except NoConnectException:
            time.sleep(0.1)
    raise RuntimeError("Could not start office")


def results(document, formulas):
    values = {}
    for name, refs in formulas.items():
        sheet = document.Sheets.getByName(name)
        values[name] = {}
        for ref in refs:
            cell = sheet.getCellRangeByName(ref)
            if cell.getError() or not cell.getFormula().startswith("="):
                raise ValueError(f"Missing or invalid Calc formula at {name}!{ref}")
            values[name][ref] = cell.getDataArray()[0][0]
    return values


def execute(desktop, source):
    root = source.parent
    formulas = json.loads((root / "cells.json").read_text())
    options = properties(
        Hidden=True,
        ReadOnly=True,
        Silent=True,
        MacroExecutionMode=uno.getConstantByName(
            "com.sun.star.document.MacroExecMode.NEVER_EXECUTE"
        ),
        UpdateDocMode=uno.getConstantByName(
            "com.sun.star.document.UpdateDocMode.NO_UPDATE"
        ),
    )
    doc = desktop.loadComponentFromURL(source.as_uri(), "_blank", 0, options)
    try:
        calc = doc.supportsService("com.sun.star.sheet.SpreadsheetDocument")
        if calc:
            doc.calculateAll()
        if formulas is not None:
            values = results(doc, formulas)
            (root / "values.json").write_text(json.dumps(values, allow_nan=False))
        else:
            name = "calc_pdf_Export" if calc else "writer_pdf_Export"
            doc.storeToURL((root / "output.pdf").as_uri(), properties(FilterName=name))
    finally:
        doc.close(True)


if __name__ == "__main__":
    source = Path(sys.argv[1])
    pipe = "pipe,name=" + uuid.uuid4().hex
    profile = (source.parent / "profile").as_uri()
    process = subprocess.Popen(
        [
            "soffice",
            "--headless",
            "--norestore",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile}",
            f"--accept={pipe};urp;",
        ]
    )
    desktop = connect(pipe, process)
    try:
        execute(desktop, source)
    finally:
        desktop.terminate()
        process.wait()
