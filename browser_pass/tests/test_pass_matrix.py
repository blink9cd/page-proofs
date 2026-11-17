"""Grouped suite: the matrix a targets file and a run's axes expand to.

Which sizes a viewport renders at (a phone both ways up, a fixed window as written, and a size
reached twice once), and the order of the renderings: the engine outermost, the pages before
the states, and a state with scripts on only. The zoom levels' share of the matrix is
`test_pass_zoom.py`'s.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_matrix  # noqa: E402 - the tool's private src/, via the insert above
import pass_targets  # noqa: E402 - the tool's private src/, via the insert above

#: Two pages, at a phone that turns and at a fixed window.
_DOCUMENT: dict[str, object] = {
    "pages": ["/", "/notes/"],
    "viewport": [
        {"width": 390, "height": 844, "rotates": True},
        {"width": 1280, "height": 800},
    ],
}

#: A state of a page with a query, reached by a click.
_STATE: dict[str, object] = {
    "name": "after-start",
    "page": "/?panel=1",
    "actions": [{"click": "#start"}],
}


class ViewportSizesTests(unittest.TestCase):
    """The sizes a run's viewports render at, each once."""

    def setUp(self) -> None:
        self.targets = pass_targets.parse_targets(_DOCUMENT)

    def test_a_rotating_viewport_runs_portrait_then_landscape(self) -> None:
        sizes = pass_matrix.viewport_sizes(
            self.targets.viewports, ("portrait", "landscape")
        )
        self.assertEqual(sizes, [(390, 844), (844, 390), (1280, 800)])

    def test_portrait_is_the_taller_shape_however_the_file_writes_it(self) -> None:
        sideways = (pass_targets.Viewport(844, 390, True),)
        self.assertEqual(
            pass_matrix.viewport_sizes(sideways, ("portrait",)), [(390, 844)]
        )

    def test_an_orientation_filter_applies_to_rotating_viewports_only(self) -> None:
        sizes = pass_matrix.viewport_sizes(self.targets.viewports, ("landscape",))
        self.assertEqual(sizes, [(844, 390), (1280, 800)])

    def test_a_size_reached_twice_is_rendered_once(self) -> None:
        both = (
            pass_targets.Viewport(390, 844, True),
            pass_targets.Viewport(844, 390, False),
        )
        self.assertEqual(
            pass_matrix.viewport_sizes(both, ("portrait", "landscape")),
            [(390, 844), (844, 390)],
        )


class ExpandMatrixTests(unittest.TestCase):
    """Expanding the targets into one rendering per engine x page x size x mode x scripts."""

    def test_expands_every_axis_engine_outermost(self) -> None:
        renderings = pass_matrix.expand_matrix(
            pass_targets.parse_targets(_DOCUMENT),
            engines=("chromium", "webkit"),
            orientations=("portrait", "landscape"),
            modes=("light", "dark"),
            scripts=("on", "off"),
        )
        self.assertEqual(len(renderings), 2 * 2 * 3 * 2 * 2)
        self.assertEqual(
            renderings[0],
            pass_targets.Rendering("chromium", "/", 390, 844, "light", "on"),
        )
        self.assertEqual(renderings[-1].engine, "webkit")
        self.assertEqual({r.engine for r in renderings[:24]}, {"chromium"})

    def test_a_state_renders_after_the_pages_with_scripts_on_only(self) -> None:
        targets = pass_targets.parse_targets({**_DOCUMENT, "state": [_STATE]})
        renderings = pass_matrix.expand_matrix(
            targets,
            engines=("chromium", "webkit"),
            orientations=("portrait", "landscape"),
            modes=("light", "dark"),
            scripts=("on", "off"),
        )
        pages, states = 2 * 3 * 2 * 2, 3 * 2
        self.assertEqual(len(renderings), 2 * (pages + states))
        chromium = renderings[: pages + states]
        self.assertEqual({r.engine for r in chromium}, {"chromium"})
        self.assertEqual({r.state for r in chromium[:pages]}, {None})
        self.assertEqual(
            chromium[pages],
            pass_targets.Rendering(
                "chromium", "/?panel=1", 390, 844, "light", "on", "after-start"
            ),
        )
        self.assertEqual(
            {(r.state, r.scripts) for r in chromium[pages:]}, {("after-start", "on")}
        )

    def test_a_state_is_not_rendered_without_scripts(self) -> None:
        targets = pass_targets.parse_targets({**_DOCUMENT, "state": [_STATE]})
        renderings = pass_matrix.expand_matrix(
            targets,
            engines=("chromium",),
            orientations=("portrait",),
            modes=("light",),
            scripts=("off",),
        )
        # Two pages at two sizes, and nothing of the state.
        self.assertEqual([r.state for r in renderings], [None] * 4)


if __name__ == "__main__":
    unittest.main()
