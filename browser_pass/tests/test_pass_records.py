"""Grouped suite: the JSON record's two repeated entries, one rendering's and one comparison's.

`test_pass_report.py` reads these through the whole document. This suite pins each entry on its
own: every axis a rendering was rendered on, named by its key, what it produced as plain lists
and mappings `json` can write, and a comparison's key unpacked axis by axis.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pass_records  # noqa: E402 - the tool's private src/, via the insert above
import pass_report  # noqa: E402 - the tool's private src/, via the insert above
import pass_shift  # noqa: E402 - the tool's private src/, via the insert above
from pass_digest import AxisSummary, Difference  # noqa: E402 - the tool's private src/
from pass_motion import Motion  # noqa: E402 - the tool's private src/
from pass_targets import Rendering  # noqa: E402 - the tool's private src/

_OPENED = Rendering("webkit", "/", 640, 400, "dark", "on", "opened", 200, "active")


class RenderingRecordTests(unittest.TestCase):
    """One rendering's entry: its axes by name, then what it produced."""

    def test_names_every_axis_and_what_the_rendering_produced(self) -> None:
        result = pass_report.RenderingResult(
            rendering=_OPENED,
            faults=("the layout was still changing after 30s",),
            findings={"small_target": ("body>a:1 16x16",)},
            verdicts={"small_target": "caught"},
            digest={},
            late_shift=pass_shift.LateShift(pass_shift.MEASURED),
            motion=Motion(finished=1, paused=2, running=0),
        )
        record = pass_records.rendering_record(result)
        self.assertEqual(
            {key: record[key] for key in list(record)[:10]},
            {
                "engine": "webkit",
                "page": "/",
                "state": "opened",
                "width": 640,
                "height": 400,
                "zoom": 200,
                "orientation": "landscape",
                "mode": "dark",
                "scripts": "on",
                "forced_colors": "active",
            },
        )
        self.assertEqual(record["faults"], ["the layout was still changing after 30s"])
        self.assertEqual(record["findings"], {"small_target": ["body>a:1 16x16"]})
        self.assertEqual(record["verdicts"], {"small_target": "caught"})
        self.assertEqual(record["motion"], {"finished": 1, "paused": 2, "running": 0})
        self.assertEqual(
            record["late_motion"], {"finished": 0, "paused": 0, "running": 0}
        )
        self.assertNotIn("digest", record)
        # Everything in it is something `json` writes as it stands.
        self.assertEqual(json.loads(json.dumps(record)), record)


class ComparisonRecordTests(unittest.TestCase):
    """One comparison's entry: the shared key axis by axis, and every difference."""

    def test_unpacks_the_key_and_keeps_every_difference(self) -> None:
        moved = Difference("body>main:1", "x", 3.0)
        comparison = pass_report.Comparison(
            key=_OPENED.key,
            reference="chromium",
            other="webkit",
            differences=(moved,),
            summary={"x": AxisSummary(1, "body>main:1", 3.0, "body>main:1", 3.0)},
        )
        record = pass_records.comparison_record(comparison)
        self.assertEqual(
            {key: record[key] for key in list(record)[:10]},
            {
                "page": "/",
                "state": "opened",
                "width": 640,
                "height": 400,
                "zoom": 200,
                "mode": "dark",
                "scripts": "on",
                "forced_colors": "active",
                "reference": "chromium",
                "other": "webkit",
            },
        )
        self.assertEqual(record["differences"], [["body>main:1", "x", 3.0]])
        self.assertEqual(
            record["summary"],
            {
                "x": {
                    "count": 1,
                    "first_path": "body>main:1",
                    "first_delta": 3.0,
                    "max_path": "body>main:1",
                    "max_delta": 3.0,
                }
            },
        )
        self.assertEqual(json.loads(json.dumps(record)), record)


if __name__ == "__main__":
    unittest.main()
