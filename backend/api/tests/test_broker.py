import asyncio

from backend.api.tests.test_isolation import sample
from backend.broker import handle
from backend.processing import execute


def test_broker_roundtrip(tmp_path, monkeypatch):
    path = tmp_path / "processor.sock"
    root = tmp_path / "inputs"
    root.mkdir()
    monkeypatch.setenv("PROCESSOR_SOCKET", str(path))

    async def run():
        async with await asyncio.start_unix_server(handle, path):
            await execute(root, *sample(), "index")

    asyncio.run(run())
    assert (root / "result").stat().st_size
