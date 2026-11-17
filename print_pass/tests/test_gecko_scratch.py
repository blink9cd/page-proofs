"""Suite: the run's scratch folder, made and removed through the shared `gecko_home`.

`make_scratch` and `remove_scratch` hand the redirected home to `gecko_home` (its strip and
removal are tested in its own suite), and add only what is print_pass's: the profiles folder,
the log, and the `EngineError` every refusal is reported with, its message unchanged. These
cases pin that wrapping: each step goes through `gecko_home`, and its error comes back as an
`EngineError` with the same one-line message. No case starts a browser.

Entry point assumptions: standalone, or discovered by `unittest discover`. The insert below
reaches the subject's private `src/` beside this folder, never the working directory.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import gecko_launch  # noqa: E402 - the tool's private src/, via the insert above
import gecko_scratch  # noqa: E402 - as above
from gecko_home import GeckoHomeError  # noqa: E402 - on the path by the imports above
from print_record import EngineError  # noqa: E402 - the tool's private src/

#: A refusal's message, as `gecko_home` would word one, which print_pass must say unchanged.
_MESSAGE = "the scratch folder /x was not removed: it is not a folder"


class InterfaceTests(unittest.TestCase):
    """`gecko_launch` gives each of these as the very object `gecko_scratch` defines."""

    def test_each_is_the_same_object_there(self) -> None:
        for name in ("Scratch", "make_scratch", "remove_scratch"):
            with self.subTest(name=name):
                self.assertIs(getattr(gecko_launch, name), getattr(gecko_scratch, name))


class MakeScratchTests(unittest.TestCase):
    """The home is `gecko_home`'s; the profiles and the log are print_pass's own."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "run"

    def test_its_home_is_the_one_gecko_home_makes(self) -> None:
        scratch = gecko_launch.make_scratch(self.root)
        made = gecko_scratch.gecko_home.make_gecko_home(self.root)
        self.assertEqual(scratch.gecko_home, made)

    def test_a_refusal_of_gecko_homes_is_an_engine_error_word_for_word(self) -> None:
        refused = GeckoHomeError(_MESSAGE)
        with (
            mock.patch.object(
                gecko_scratch.gecko_home, "make_gecko_home", side_effect=refused
            ),
            self.assertRaises(EngineError) as raised,
        ):
            gecko_launch.make_scratch(self.root)
        self.assertEqual(str(raised.exception), _MESSAGE)
        self.assertIs(raised.exception.__cause__, refused)
        self.assertFalse(self.root.exists())


class RemoveScratchTests(unittest.TestCase):
    """The removal is `gecko_home`'s, and its refusal an `EngineError` word for word."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.scratch = gecko_launch.make_scratch(Path(folder.name) / "scratch")

    def test_it_is_gecko_homes_removal_of_the_root(self) -> None:
        with mock.patch.object(gecko_scratch.gecko_home, "remove_gecko_home") as remove:
            gecko_launch.remove_scratch(self.scratch.root)
        remove.assert_called_once_with(self.scratch.root)

    def test_a_made_scratch_is_removed_whole(self) -> None:
        (self.scratch.home / "Documents" / "note.txt").write_bytes(b"x")
        gecko_launch.remove_scratch(self.scratch.root)
        self.assertFalse(self.scratch.root.exists())

    def test_a_refusal_of_gecko_homes_is_an_engine_error_word_for_word(self) -> None:
        refused = GeckoHomeError(_MESSAGE)
        with (
            mock.patch.object(
                gecko_scratch.gecko_home, "remove_gecko_home", side_effect=refused
            ),
            self.assertRaises(EngineError) as raised,
        ):
            gecko_launch.remove_scratch(self.scratch.root)
        self.assertEqual(str(raised.exception), _MESSAGE)
        self.assertIs(raised.exception.__cause__, refused)

    def test_a_relative_root_is_refused_in_print_passs_own_words(self) -> None:
        with self.assertRaises(EngineError) as raised:
            gecko_launch.remove_scratch(Path("scratch"))
        self.assertEqual(
            str(raised.exception),
            "the scratch folder scratch was not removed: its path is not absolute",
        )


if __name__ == "__main__":
    unittest.main()
