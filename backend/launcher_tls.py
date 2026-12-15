"""Dedicated peer CA, no public roots. Supply a different leaf per endpoint."""
import os
import ssl
from pathlib import Path
from tempfile import TemporaryDirectory

PORT = 9443


def context(*, server):
    mode = ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT
    ctx = ssl.SSLContext(mode)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cadata=os.environ["PROCESSOR_PEER_CA"])
    with TemporaryDirectory() as folder:
        pem = Path(folder) / "identity.pem"
        pem.write_text(os.environ["PROCESSOR_IDENTITY"])
        ctx.load_cert_chain(pem, password="")
    return ctx
