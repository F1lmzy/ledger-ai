"""Fail closed before creating a client or contacting infrastructure."""

import os
import subprocess
import sys
from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document

from backend.core.ingest.office import read_package


@pytest.mark.parametrize(
    "name,body",
    [
        ("word/vbaProject.bin", b""),
        ("word/embeddings/object.bin", b""),
        (
            "word/_rels/extra.rels",
            b'<Relationships><Relationship TargetMode="External" Type="image"/></Relationships>',
        ),
    ],
)
def test_untrusted_package(name, body):
    data = BytesIO()
    Document().save(data)
    with ZipFile(data, "a") as archive:
        archive.writestr(name, body)
    with pytest.raises(ValueError):
        read_package(data.getvalue(), "docx")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux processor")
def test_processor_network_denied():
    probe = """from backend.processor import restrict
import socket
restrict()
try:
    socket.socket(socket.AF_INET)
except PermissionError:
    pass
else:
    raise AssertionError('network enabled')
"""
    subprocess.run(
        [sys.executable, "-c", probe], check=True, env={"PATH": os.environ["PATH"]}
    )
