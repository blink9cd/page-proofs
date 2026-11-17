"""Grouped suite: every live suite here opens its browser contexts with service workers blocked.

A context's `route("**/*", ...)` cannot see a request a service worker makes, so once a served
page registers one, a live suite's hermetic route would no longer meet every request, and a load
the suite stalls or aborts could be answered by the worker instead of showing the state under
test.
Playwright's `service_workers="block"` stops a page registering one. This suite reads every
`*_live.py` file beside it, without running it, and fails on any `new_context(...)` or
`launch_persistent_context(...)` call that does not pass `service_workers="block"` by name as a
literal, so a new live suite cannot forget it. A `**options` spread alone, or a value held in a
name, does not count: what it holds is not visible. An opener taken without being called
(`ctx = browser.new_context`) is flagged too, since the call it aliases cannot be read. Two forms
stay out of reach without type information: `browser.new_page(...)`, which opens an implicit
context of its own, and a `getattr(browser, "new_context")` lookup.

No suite is exempt: none here runs a service worker, so every opener blocks them, and one that
passes `service_workers="allow"` is flagged as well.

Entry point assumptions: run by the parent aggregator, `csp_watch/test_csp_watch.py`, through
its `load_tests` hook; it reads only the files in its own folder, so it also runs in isolation.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path
from typing import Final

#: This suite's own folder, whose live suites it reads.
_SUITE_DIR: Final = Path(__file__).resolve().parent

#: The Playwright calls that open a browser context.
_CONTEXT_OPENERS: Final = frozenset({"new_context", "launch_persistent_context"})

#: The keyword each of them must be given.
_FENCE: Final = "service_workers"


#: The only value of the keyword that keeps a page's workers out.
_FENCE_VALUE: Final = "block"


def is_fenced(call: ast.Call, required: str = _FENCE_VALUE) -> bool:
    """Whether `call` passes the fence keyword as the literal `required` value."""
    return any(
        keyword.arg == _FENCE
        and isinstance(keyword.value, ast.Constant)
        and keyword.value.value == required
        for keyword in call.keywords
    )


def context_calls(source: str, required: str = _FENCE_VALUE) -> list[tuple[int, bool]]:
    """Each context opener in `source`: its line, and whether it is a call naming the fence.

    `required` is the value the keyword must hold. An opener reached as an attribute but never
    called (an alias) is reported unfenced.
    """
    tree = ast.parse(source)
    called = {
        id(node.func): node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _CONTEXT_OPENERS:
            call = called.get(id(node))
            calls.append((node.lineno, call is not None and is_fenced(call, required)))
    return sorted(calls)


class LiveWorkerFenceTest(unittest.TestCase):
    """No live suite here opens a context that would let a service worker register."""

    #: The whole list of offenders, so each one can be found from the failure alone.
    maxDiff = None

    def test_every_live_context_blocks_service_workers(self) -> None:
        calls = [
            (path.name, line, fenced)
            for path in sorted(_SUITE_DIR.glob("*_live.py"))
            for line, fenced in context_calls(path.read_text(encoding="utf-8"))
        ]
        unfenced = [f"{name}:{line}" for name, line, fenced in calls if not fenced]
        # A glob that matched nothing, or calls renamed out of reach, would pass vacuously.
        self.assertGreater(len(calls), 0)
        self.assertEqual(unfenced, [], f"no {_FENCE}= in these context calls")

    def test_a_call_without_the_keyword_or_behind_a_spread_is_unfenced(self) -> None:
        source = (
            "a.new_context(service_workers='block')\n"
            "b.launch_persistent_context(p, viewport=v)\n"
            "c.new_context(**options)\n"
            "new_context()\n"
            "d.new_context(service_workers='allow')\n"
            "e.new_context(service_workers=mode)\n"
            "f.new_context(service_workers='block', **options)\n"
        )
        self.assertEqual(
            context_calls(source),
            [(1, True), (2, False), (3, False), (5, False), (6, False), (7, True)],
        )

    def test_an_opener_taken_without_calling_it_is_unfenced(self) -> None:
        source = (
            "ctx = b.new_context\nopen_ = b.launch_persistent_context\nb.new_page()\n"
        )
        self.assertEqual(context_calls(source), [(1, False), (2, False)])


if __name__ == "__main__":
    unittest.main()
