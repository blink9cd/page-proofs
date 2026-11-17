"""The JSON record's two repeated entries: one per rendering, and one per cross-engine comparison.

`report.json` keeps everything a run measured, and these are the shapes it keeps it in. A
rendering's entry names every axis it was rendered on, then what it produced; its digest is
summarized by the comparisons, not kept. A comparison's entry names the key the two engines
share, axis by axis, and every difference between them.

Entry point assumptions: pure functions over finished results; `pass_report` builds the
document around them, and owns the two types read here.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING

from pass_motion import motion_record
from pass_reduced_motion import motion_preference
from pass_shift import late_record

if TYPE_CHECKING:  # pragma: no cover - read by the type checker alone, never run
    from pass_report import Comparison, RenderingResult


def rendering_record(result: RenderingResult) -> dict[str, object]:
    """One rendering's entry in the JSON record (its digest is summarized, not kept)."""
    rendering = result.rendering
    return {
        "engine": rendering.engine,
        "page": rendering.page,
        "state": rendering.state,
        "width": rendering.width,
        "height": rendering.height,
        "zoom": rendering.zoom,
        "orientation": rendering.orientation,
        "mode": rendering.mode,
        "scripts": rendering.scripts,
        "forced_colors": rendering.forced_colors,
        # `reduce` for a page the targets file lists under `reduced_motion`, else `no-preference`.
        "reduced_motion": motion_preference(rendering),
        "faults": list(result.faults),
        "findings": {
            detector: list(items) for detector, items in result.findings.items()
        },
        "verdicts": dict(result.verdicts),
        "late_shift": late_record(result.late_shift),
        "motion": motion_record(result.motion),
        "late_motion": motion_record(result.late_motion),
        # Relative to the run folder; null when the run took no pictures, or refused this one.
        "screenshot": result.screenshot,
        # Every file of it, in order: the first is `screenshot`, any more its tiles.
        "screenshot_files": list(result.pictures),
        # The address its page handed the browser on to, measured in its place; else null.
        "arrived": result.arrived,
    }


def comparison_record(comparison: Comparison) -> dict[str, object]:
    """One comparison's entry in the JSON record, every difference included."""
    page, state, width, height, mode, scripts, zoom, forced = comparison.key
    return {
        "page": page,
        "state": state,
        "width": width,
        "height": height,
        "zoom": zoom,
        "mode": mode,
        "scripts": scripts,
        "forced_colors": forced,
        "reference": comparison.reference,
        "other": comparison.other,
        "summary": {
            axis: asdict(summary) for axis, summary in comparison.summary.items()
        },
        "differences": [
            [difference.path, difference.axis, difference.delta]
            for difference in comparison.differences
        ],
    }
