"""Limits how many pieces of heavy work of one kind run at the same time."""

from __future__ import annotations

import asyncio
import weakref

_slots: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]]" = (
    weakref.WeakKeyDictionary()
)


def loop_slots(name: str, count: int) -> asyncio.Semaphore:
    """The semaphore called `name` of the running event loop, created with `count` places."""
    return _slots.setdefault(asyncio.get_running_loop(), {}).setdefault(name, asyncio.Semaphore(count))
