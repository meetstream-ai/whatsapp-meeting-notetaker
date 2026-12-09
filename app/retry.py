"""When to try a failed step again, and the loop that does it."""

import asyncio
import logging
from datetime import datetime, timedelta

from app.db import now

log = logging.getLogger(__name__)

GAPS = [timedelta(minutes=m) for m in (1, 5, 15, 30)] + [timedelta(hours=1)]
GIVE_UP_AFTER = timedelta(hours=24)


def next_attempt(first_failure: datetime, attempts: int) -> datetime | None:
    """When to try again after `attempts` failures, or None once 24 hours have
    passed since the first failure."""
    at = now() + GAPS[min(attempts, len(GAPS)) - 1]
    return None if at - first_failure > GIVE_UP_AFTER else at


async def run_loop(notetaker, every_seconds: int = 30) -> None:
    while True:
        try:
            await notetaker.run_due()
        except Exception:  # keep the loop alive; the failing item stays due
            log.exception("retry loop pass failed")
        await asyncio.sleep(every_seconds)
