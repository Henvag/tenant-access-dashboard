"""The outbox workers sleep until work is committed or falls due, instead of polling."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app import background
from app.background import Doorbell, run_outbox_forever, seconds_until

pytestmark = pytest.mark.asyncio


async def test_seconds_until():
    assert seconds_until(None) == background.IDLE_CHECK_SECONDS
    assert seconds_until(datetime.now(UTC) - timedelta(minutes=5)) == 1.0
    assert 25 < seconds_until(datetime.now(UTC) + timedelta(seconds=30)) <= 30
    far = datetime.now(UTC) + timedelta(days=30)
    assert seconds_until(far) == background.IDLE_CHECK_SECONDS


async def test_idle_worker_sleeps_until_rung():
    bell = Doorbell()
    runs = 0
    checks = 0

    async def run_once() -> int:
        nonlocal runs
        runs += 1
        return 0

    async def next_due():
        nonlocal checks
        checks += 1
        return None  # empty outbox

    task = asyncio.create_task(run_outbox_forever("test", bell, run_once, next_due, 20))
    await asyncio.sleep(0.05)
    # Ran once at start, then sleeps (no further database calls) while idle.
    assert (runs, checks) == (1, 1)
    await asyncio.sleep(0.1)
    assert (runs, checks) == (1, 1)

    bell.ring()
    await asyncio.sleep(0.05)
    assert (runs, checks) == (2, 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_full_batch_runs_again_at_once():
    bell = Doorbell()
    batches = [20, 20, 3]

    async def run_once() -> int:
        return batches.pop(0) if batches else 0

    async def next_due():
        return None

    task = asyncio.create_task(run_outbox_forever("test", bell, run_once, next_due, 20))
    await asyncio.sleep(0.05)
    assert batches == []
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_failed_batch_waits_before_retrying(monkeypatch):
    monkeypatch.setattr(background, "ERROR_RETRY_SECONDS", 0.05)
    bell = Doorbell()
    calls = 0

    async def run_once() -> int:
        nonlocal calls
        calls += 1
        raise RuntimeError("database blip")

    async def next_due():
        return None

    task = asyncio.create_task(run_outbox_forever("test", bell, run_once, next_due, 20))
    await asyncio.sleep(0.12)
    assert 2 <= calls <= 4
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_bell_rings_only_after_commit(app_session_factory):
    bell = Doorbell()
    bell.clear()
    async with app_session_factory() as session:
        bell.ring_after_commit(session)
        await session.rollback()
        assert not bell._current().is_set()
        await session.commit()
    assert bell._current().is_set()
