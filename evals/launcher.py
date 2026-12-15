"""Loopback mTLS integration including a bad client and the overlapping OCI challenge."""
import asyncio
import json
import os
import ssl
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from backend import broker, launcher_tls, probe


def issue(root, name):
    key = root / (name + ".key")
    cert = root / (name + ".crt")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-subj", "/CN=" + name, "-addext", "subjectAltName=IP:127.0.0.1",
                    "-days", "1", "-keyout", key, "-out", cert],
                   check=True, stderr=subprocess.DEVNULL)
    return cert.read_text(), cert.read_text() + key.read_text()


async def main():
    with TemporaryDirectory() as tmp:
        server, identity = issue(Path(tmp), "server")
        client, key = issue(Path(tmp), "client")
        _, wrong = issue(Path(tmp), "wrong")
    os.environ.update(PROCESSOR_PEER_CA=client, PROCESSOR_IDENTITY=identity)
    accepted = []

    async def handle(reader, writer):
        accepted.append(True)
        await broker.handle(reader, writer)

    listener = await asyncio.start_server(handle, "127.0.0.1", 0,
                                          ssl=launcher_tls.context(server=True))
    launcher_tls.PORT = listener.sockets[0].getsockname()[1]
    async with listener:
        os.environ.update(PROCESSOR_HOST="127.0.0.1", PROCESSOR_PEER_CA=server,
                          PROCESSOR_IDENTITY=wrong, PROCESSOR_CANARY="synthetic")
        try:
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", launcher_tls.PORT, ssl=launcher_tls.context(server=False))
            writer.write(b"\0")
            assert not await asyncio.wait_for(reader.read(1), 3)
            writer.close()
        except (ssl.SSLError, ConnectionResetError):
            pass
        assert not accepted
        os.environ["PROCESSOR_IDENTITY"] = key
        print(json.dumps(await probe.probe()))


if __name__ == "__main__":
    asyncio.run(main())
