"""Stand-ins for browser_pass's hand-off suites: requests, a trail, and a page that arrives.

`test_pass_hand_off.py` and `test_pass_hand_off_loads.py` share them. Importing this module
puts the tool's private `src/` on `sys.path`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_hand_off  # noqa: E402 - the tool's private src/, via the insert above

BASE_URL = "http://127.0.0.1:0"
PAGE = f"{BASE_URL}/gone"
ARRIVED = f"{BASE_URL}/arrived.html?from=gone"
FURTHER = f"{BASE_URL}/further.html"


class Frame:
    """A frame, the main one unless it has a parent."""

    def __init__(self, parent: object | None = None) -> None:
        """A frame held by `parent`, if any."""
        self.parent_frame = parent


class Request:
    """A request of `resource_type` for `url`, from `frame`, that may navigate it."""

    def __init__(
        self,
        url: str,
        resource_type: str = "document",
        *,
        navigates: bool = True,
        frame: Frame | None = None,
        failure: str | None = None,
    ) -> None:
        """A request for `url`; `failure` is the engine's text once it failed, if it did."""
        self.url = url
        self.resource_type = resource_type
        self._navigates = navigates
        self.frame = frame or Frame()
        self.failure = failure

    def is_navigation_request(self) -> bool:
        """Whether it navigates its frame."""
        return self._navigates


def trail_of(*addresses: str) -> pass_hand_off.DocumentTrail:
    """A trail that saw a document asked for at each of `addresses`."""
    seen = pass_hand_off.DocumentTrail()
    for address in addresses:
        seen.saw(Request(address))
    return seen


class ArrivingPage:
    """A page whose evaluation answers in turn from `answers`: a value, or an error to raise."""

    def __init__(self, *answers: object) -> None:
        """The answers, the last one for good."""
        self._answers = list(answers)
        self.asked: list[object] = []

    def evaluate(self, source: str, argument: object) -> object:
        """Answer the arrival read, or raise as a document being torn down does."""
        self.asked.append(argument)
        answer = self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def wait_for_timeout(self, milliseconds: float) -> None:
        """A poll's pause, which costs nothing here."""
