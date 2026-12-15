import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from backend import probe


def test_unavailable_runtime_not_cached(monkeypatch):
    challenge = AsyncMock(side_effect=[RuntimeError, []])
    monkeypatch.setattr(probe, "probe", challenge)
    monkeypatch.setattr(probe, "_valid_until", 0)
    with pytest.raises(HTTPException) as error:
        asyncio.run(probe.ready())
    assert error.value.status_code == 503
    asyncio.run(probe.ready())
    asyncio.run(probe.ready())
    assert challenge.await_count == 2
