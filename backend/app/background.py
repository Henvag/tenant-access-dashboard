"""Shared loop for the in-process outbox workers (webhooks, provisioning).

The workers used to ask the database for due work every 5 seconds. On Neon's free plan
that kept the database awake for as long as Render was up, which used most of the
monthly compute allowance in November 2026. Now a worker only touches the database
when it has a reason to:

- once when the process starts (work may have been queued before a restart),
- right after a request commits new work (``Doorbell.ring_after_commit``),
- when the earliest queued retry falls due,
- and otherwise at most once every ``IDLE_CHECK_SECONDS`` as a safety net.

Between those, Neon can scale to zero.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

# Safety net only: real work rings the doorbell. Much longer than Neon's 5 minute
# scale-to-zero delay, so an idle worker never keeps the database awake.
IDLE_CHECK_SECONDS = 6 * 60 * 60
# After a failed batch (for example the database was briefly unreachable).
ERROR_RETRY_SECONDS = 60.0


class Doorbell:
    """Tells a sleeping worker that new work was committed."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._event: asyncio.Event | None = None

    def _current(self) -> asyncio.Event:
        # One event per event loop: tests start the app in several loops.
        loop = asyncio.get_running_loop()
        if self._loop is not loop or self._event is None:
            self._loop, self._event = loop, asyncio.Event()
        return self._event

    def ring(self) -> None:
        if self._event is not None:
            self._event.set()

    def ring_after_commit(self, session: AsyncSession) -> None:
        """Ring once this session's transaction commits, so the worker sees the row.

        If the transaction rolls back instead, nothing is queued and the bell rings on
        the session's next commit at worst, which only costs one empty check.
        """
        event.listen(session.sync_session, "after_commit", lambda _s: self.ring(), once=True)

    def clear(self) -> None:
        self._current().clear()

    async def wait(self, seconds: float) -> None:
        """Sleep up to ``seconds``, or until the bell rings."""
        if seconds <= 0:
            return
        try:
            await asyncio.wait_for(self._current().wait(), timeout=seconds)
        except TimeoutError:
            pass


# One per worker. Kept here, not in the worker modules, so the services that queue work
# can ring them without importing the workers (which import those services).
webhooks_doorbell = Doorbell()
provisioning_doorbell = Doorbell()


def seconds_until(due: datetime | None) -> float:
    """Seconds from now until ``due``, or the idle interval if nothing is queued.

    At least one second, so a row that stays due can't make the loop spin.
    """
    if due is None:
        return IDLE_CHECK_SECONDS
    return max(1.0, min((due - datetime.now(UTC)).total_seconds(), IDLE_CHECK_SECONDS))


async def run_outbox_forever(
    name: str,
    doorbell: Doorbell,
    run_once: Callable[[], Awaitable[int]],
    next_due: Callable[[], Awaitable[datetime | None]],
    batch: int,
) -> None:
    """Work the outbox whenever work is queued or falls due; sleep otherwise."""
    while True:
        # Cleared before the batch: a ring during the batch makes the wait return at once.
        doorbell.clear()
        try:
            attempted = await run_once()
            # A full batch may mean more is due right now.
            delay = 0.0 if attempted >= batch else seconds_until(await next_due())
        except asyncio.CancelledError:
            raise
        except Exception:  # keep going after a bad batch or a DB blip
            log.exception("%s worker batch failed", name)
            delay = ERROR_RETRY_SECONDS
        await doorbell.wait(delay)
