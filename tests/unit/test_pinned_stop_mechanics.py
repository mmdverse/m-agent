"""The asyncio contract behind the pinned-limit stop (deep-debug 2026-12-31).

When a pinned provider hits its quota/limit mid-plan, the orchestrator stops the
run by cancelling the MAIN task — never with a bare `raise CancelledError()`.

Why (verified empirically, and guarded here): a bare raise from one
`asyncio.gather` child lets the SIBLING children keep running in the
background — sibling steps would keep burning model calls after the task was
already marked cancelled. Cancelling the parent task propagates through gather
and stops every concurrent step, exactly like the user-stop path.
"""
from __future__ import annotations

import asyncio


def test_bare_raise_from_gather_child_does_not_stop_siblings():
    """Documents the pitfall: siblings survive a bare raise (so it must NOT be
    used for the pinned stop)."""
    async def child(name, results):
        try:
            if name == "a":
                await asyncio.sleep(0.05)
                raise asyncio.CancelledError()
            await asyncio.sleep(0.4)
            results.append(f"{name}-COMPLETED")
        except asyncio.CancelledError:
            results.append(f"{name}-CANCELLED")
            raise

    async def main():
        results: list[str] = []
        try:
            await asyncio.gather(child("a", results), child("b", results), return_exceptions=False)
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.6)
        return results

    results = asyncio.run(main())
    assert "b-COMPLETED" in results, "guard: if this flips, bare raise WOULD stop siblings"


def test_cancelling_the_main_task_stops_all_gather_siblings():
    """The mechanism the orchestrator uses for the pinned stop (and the user stop)."""
    async def child_a(results, main_task):
        await asyncio.sleep(0.05)
        main_task.cancel()
        await asyncio.sleep(5)

    async def child_b(results):
        try:
            await asyncio.sleep(0.4)
            results.append("b-COMPLETED")
        except asyncio.CancelledError:
            results.append("b-CANCELLED")
            raise

    async def main():
        results: list[str] = []
        main_task = asyncio.current_task()
        try:
            await asyncio.gather(child_a(results, main_task), child_b(results), return_exceptions=False)
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.6)
        return results

    results = asyncio.run(main())
    assert results == ["b-CANCELLED"], results
