"""A run's stream while the run has nothing to say (API-004, ADR-0169)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from sibillo_server.runs import kept_open

EVERY = 0.05


@pytest.mark.spec("API-004")
def test_a_silent_stream_carries_comments_and_loses_no_event() -> None:
    async def events() -> AsyncIterator[str]:
        yield "id: 1\n\n"
        await asyncio.sleep(EVERY * 5)
        yield "id: 2\n\n"
        yield "id: 3\n\n"

    async def read() -> list[str]:
        return [part async for part in kept_open(events(), EVERY)]

    received = asyncio.run(read())
    comments = [part for part in received if part.startswith(":")]
    assert len(comments) >= 2
    assert all(part.endswith("\n\n") for part in comments)
    assert [part for part in received if part not in comments] == ["id: 1\n\n", "id: 2\n\n", "id: 3\n\n"]
    # Only while nothing else comes.
    assert received[0] == "id: 1\n\n"
    assert received[-1] == "id: 3\n\n"


@pytest.mark.spec("API-004", "AGT-009")
def test_a_client_that_leaves_a_silent_stream_closes_it() -> None:
    closed: list[bool] = []

    async def events() -> AsyncIterator[str]:
        try:
            yield "id: 1\n\n"
            await asyncio.sleep(3600)
        finally:
            closed.append(True)

    async def leave() -> None:
        stream = kept_open(events(), EVERY)
        assert await anext(stream) == "id: 1\n\n"
        assert (await anext(stream)).startswith(":")
        await stream.aclose()

    asyncio.run(asyncio.wait_for(leave(), 5))
    assert closed == [True]


@pytest.mark.spec("API-004")
def test_a_stream_that_fails_still_fails() -> None:
    async def events() -> AsyncIterator[str]:
        yield "id: 1\n\n"
        raise RuntimeError("the database went away")

    async def read() -> None:
        async for _ in kept_open(events(), EVERY):
            pass

    with pytest.raises(RuntimeError, match="went away"):
        asyncio.run(read())
