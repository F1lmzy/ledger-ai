import asyncio

import pytest

from backend import frames


@pytest.mark.parametrize("name", ["../result", "input", "operation", "/etc/passwd"])
def test_child_cannot_choose_parent_path(tmp_path, name):
    with pytest.raises(ValueError):
        receive(tmp_path, frames.header(name, 0))
    assert not list(tmp_path.iterdir())


def receive(root, data):
    async def read():
        stream = asyncio.StreamReader()
        stream.feed_data(data)
        stream.feed_eof()
        await frames.receive_results(stream, root)

    asyncio.run(read())


def test_aggregate_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(frames, "MAX_OUTPUT", 5)
    first = frames.header("result", 3) + b"abc"
    with pytest.raises(ValueError):
        receive(tmp_path, first + frames.header("report", 3))
    assert not (tmp_path / "report").exists()
