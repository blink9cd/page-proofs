"""Grouped suite: which pages a run measures, read from `--targets`, `--pages` or the default.

A site keeps its own page list in a targets file beside its other measuring targets, so this
tool names no site's pages: its default is the home page alone. Every run says which pages it
measured and where the list came from, so a command run without the site's file is visible.
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import lighthouse_run  # noqa: E402 - import follows the sys.path bootstrap above
import run_pages  # noqa: E402 - on sys.path through lighthouse_run's own bootstrap
from _lighthouse_run_case import (  # noqa: E402 - beside this module, via the loader's top_level_dir
    ProjectCase,
)


def write_targets(folder: Path, text: str, name: str = "targets.toml") -> Path:
    """Write a targets file holding `text` into `folder`, and return its path."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def tempfile_folder(case: unittest.TestCase) -> Path:
    """A scratch folder removed when `case` finishes."""
    scratch = tempfile.TemporaryDirectory()
    case.addCleanup(scratch.cleanup)
    return Path(scratch.name)


class ParseTargetsTests(unittest.TestCase):
    """The document's one key, its shape, and every page's own check."""

    def test_the_pages_are_kept_in_order(self) -> None:
        self.assertEqual(
            run_pages.parse_targets({"pages": ["/404.html", "/"]}), ("/404.html", "/")
        )

    def test_a_missing_pages_key_is_refused(self) -> None:
        with self.assertRaisesRegex(run_pages.TargetsError, "non-empty list"):
            run_pages.parse_targets({})

    def test_an_empty_list_is_refused(self) -> None:
        with self.assertRaisesRegex(run_pages.TargetsError, "non-empty list"):
            run_pages.parse_targets({"pages": []})

    def test_pages_that_are_not_a_list_are_refused(self) -> None:
        with self.assertRaisesRegex(run_pages.TargetsError, "non-empty list"):
            run_pages.parse_targets({"pages": "/"})

    def test_a_page_that_is_not_a_string_is_refused(self) -> None:
        with self.assertRaisesRegex(run_pages.TargetsError, "not a string"):
            run_pages.parse_targets({"pages": ["/", 3]})

    def test_a_page_the_shared_check_refuses_is_refused_with_its_reason(self) -> None:
        with self.assertRaisesRegex(run_pages.TargetsError, "'no-slash/'"):
            run_pages.parse_targets({"pages": ["no-slash/"]})
        with self.assertRaisesRegex(run_pages.TargetsError, "rename its file"):
            run_pages.parse_targets({"pages": ["/a page/"]})

    def test_an_unknown_key_is_refused_by_name(self) -> None:
        with self.assertRaisesRegex(run_pages.TargetsError, "unknown key.*: presets"):
            run_pages.parse_targets({"pages": ["/"], "presets": ["mobile"]})


class LoadTargetsTests(unittest.TestCase):
    """A file is read as TOML, and every refusal names the file."""

    def setUp(self) -> None:
        """A scratch folder for each test's targets file."""
        self.folder = tempfile_folder(self)

    def test_a_valid_file_names_its_pages(self) -> None:
        path = write_targets(self.folder, 'pages = ["/", "/404.html"]\n')
        self.assertEqual(run_pages.load_targets(path), ("/", "/404.html"))

    def test_a_missing_file_is_refused_naming_it(self) -> None:
        path = self.folder / "absent.toml"
        with self.assertRaises(run_pages.TargetsError) as caught:
            run_pages.load_targets(path)
        self.assertIn(str(path), str(caught.exception))

    def test_a_file_that_is_not_toml_is_refused_naming_it(self) -> None:
        path = write_targets(self.folder, "pages = [\n")
        with self.assertRaises(run_pages.TargetsError) as caught:
            run_pages.load_targets(path)
        self.assertIn(f"{path} is not valid TOML", str(caught.exception))

    def test_a_file_that_is_not_utf8_is_refused_naming_it(self) -> None:
        path = self.folder / "latin.toml"
        path.write_bytes(b'pages = ["/\xe9/"]\n')
        with self.assertRaises(run_pages.TargetsError) as caught:
            run_pages.load_targets(path)
        self.assertIn(str(path), str(caught.exception))

    def test_bad_content_is_refused_naming_the_file(self) -> None:
        path = write_targets(self.folder, 'pages = ["/"]\nruns = 5\n')
        with self.assertRaises(run_pages.TargetsError) as caught:
            run_pages.load_targets(path)
        self.assertIn(f"{path}: unknown key", str(caught.exception))


class ChoosePagesTests(unittest.TestCase):
    """Exactly one source names the pages, and the choice says which."""

    def test_the_default_is_the_home_page_alone(self) -> None:
        choice = run_pages.choose_pages(targets=None, pages=None)
        self.assertEqual(choice.pages, ("/",))
        self.assertEqual(choice.origin, "the default")

    def test_pages_typed_on_the_command_line_say_so(self) -> None:
        choice = run_pages.choose_pages(targets=None, pages=["/", "/404.html"])
        self.assertEqual(choice.pages, ("/", "/404.html"))
        self.assertEqual(choice.origin, "--pages")

    def test_a_targets_file_is_named_as_the_source(self) -> None:
        path = write_targets(tempfile_folder(self), 'pages = ["/404.html"]\n')
        choice = run_pages.choose_pages(targets=path, pages=None)
        self.assertEqual(choice.pages, ("/404.html",))
        self.assertEqual(choice.origin, f"the targets file {path}")


class TargetsOptionTests(unittest.TestCase):
    """`--targets` on the command line: exclusive with `--pages`, refused at parse time."""

    def refused(self, argv: list[str]) -> str:
        """Parse `argv`, assert argparse exits 2, and return what it printed to stderr."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            lighthouse_run.parse_arguments(argv)
        self.assertEqual(caught.exception.code, 2)
        return err.getvalue()

    def test_targets_and_pages_exclude_each_other(self) -> None:
        err = self.refused(["--root", ".", "--targets", "t.toml", "--pages", "/"])
        self.assertIn("not allowed with argument", err)

    def test_a_bad_targets_file_exits_two_naming_the_file(self) -> None:
        path = write_targets(tempfile_folder(self), "pages = []\n")
        err = self.refused(["--root", ".", "--targets", str(path)])
        self.assertIn(str(path), err)

    def test_the_parsed_arguments_carry_the_page_choice(self) -> None:
        args = lighthouse_run.parse_arguments(["--root", "."])
        self.assertEqual(args.page_choice, run_pages.PageChoice(("/",), "the default"))


class TargetsRunTests(ProjectCase):
    """A whole run measures the targets file's pages, and says where they came from."""

    def test_every_page_of_the_targets_file_is_measured_on_every_preset(self) -> None:
        # Two pages, two presets, three rounds: four results from twelve runs, so the
        # multi-page schedule is covered end to end.
        path = write_targets(self.root, 'pages = ["/", "/404.html"]\n')
        code, out, err = self.run_main("--targets", str(path))
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [(r["page"], r["preset"]) for r in self.summary()["results"]],
            [
                ("/", "mobile"),
                ("/", "desktop"),
                ("/404.html", "mobile"),
                ("/404.html", "desktop"),
            ],
        )
        self.assertEqual(len(self.log.read_text().splitlines()), 12)
        self.assertIn(f"pages / /404.html, from the targets file {path}", out)

    def test_a_run_without_a_source_says_it_measured_the_default(self) -> None:
        code, out, err = self.run_main("--presets", "mobile")
        self.assertEqual(code, 0, err)
        self.assertIn("pages /, from the default", out)

    def test_a_run_naming_pages_says_so(self) -> None:
        code, out, err = self.run_main("--pages", "/404.html", "--presets", "mobile")
        self.assertEqual(code, 0, err)
        self.assertIn("pages /404.html, from --pages", out)


if __name__ == "__main__":
    unittest.main()
