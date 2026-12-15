"""Flat, bounded stream; the parent never mounts or unpacks child storage."""

import re
import shutil
import struct

from backend.job import INPUTS

HEADER = struct.Struct("!BI")
OUTPUT = re.compile(r"result|report|receipt|blob-[0-9a-f]{64}|[1-9][0-9]{0,2}")
MAX_OUTPUT = 512 << 20
MAX_REQUEST = 320 << 20


def header(name, size):
    raw = name.encode("ascii")
    return HEADER.pack(len(raw), size) + raw


def send_results(root, stream):
    for path in root.iterdir():
        if OUTPUT.fullmatch(path.name):
            stream.write(header(path.name, path.stat().st_size))
            with path.open("rb") as source:
                shutil.copyfileobj(source, stream)
    stream.flush()


def receive_request(stream, root):
    remaining = MAX_REQUEST
    while raw := stream.read(HEADER.size):
        length, size = HEADER.unpack(raw)
        name = stream.read(length).decode("ascii")
        remaining -= size
        if name not in INPUTS | {"job"} or remaining < 0:
            raise ValueError("Invalid input")
        data = stream.read(size)
        if len(data) != size:
            raise ValueError("Truncated input")
        with (root / name).open("xb") as target:
            target.write(data)


async def send_request(root, stream, *, remote=False, results=False):
    try:
        for path in root.iterdir():
            if results and not OUTPUT.fullmatch(path.name):
                continue
            stream.write(header(path.name, path.stat().st_size))
            with path.open("rb") as source:
                while chunk := source.read(65536):
                    stream.write(chunk)
                    await stream.drain()
        if remote:
            stream.write(b"\x00")
            await stream.drain()
    finally:
        if not remote:
            stream.close()


async def receive_results(stream, root, *, inputs=False):
    remaining = MAX_REQUEST if inputs else MAX_OUTPUT
    for _ in range(4097):
        raw = await stream.read(1)
        if raw == (b"\x00" if inputs else b""):
            return
        length, size = HEADER.unpack(raw + await stream.readexactly(HEADER.size - 1))
        name = (await stream.readexactly(length)).decode("ascii")
        remaining -= size
        allowed = name in INPUTS | {"job"} if inputs else OUTPUT.fullmatch(name)
        if not allowed or remaining < 0:
            raise ValueError("Invalid processor output")
        with (root / name).open("xb") as target:
            while size:
                chunk = await stream.readexactly(min(size, 65536))
                target.write(chunk)
                size -= len(chunk)
    raise ValueError("Too many processor outputs")
