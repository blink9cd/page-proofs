"""Static HTML gallery page for a browser_pass screenshot run.

Renders a self-contained, script-free ``index.html`` beside ``report.json`` and
``report.md`` listing run metadata, verdict, cross-engine differences, and every
rendering's screenshot tiles. All page-derived text is HTML-escaped and relative file
paths are percent-encoded.

Entry point assumptions: standard library only; pure ``render_gallery`` plus atomic
``write_gallery`` operating on the dictionary returned by ``pass_report.report_document``.
"""

from __future__ import annotations

import html
import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, cast
from urllib.parse import quote

#: File written beside ``report.json`` and ``report.md`` when ``--screenshots`` is used.
GALLERY_NAME: Final = "index.html"

_CSS: Final = """\
body{font:14px/1.5 system-ui,-apple-system,sans-serif;margin:0;padding:24px;background:#f8f9fa;color:#111}
h1,h2,h3{margin:0 0 8px}
header{margin-bottom:24px;padding-bottom:16px;border-bottom:1px solid #d0d7de}
.meta{color:#57606a;margin:6px 0}
.badge{display:inline-block;padding:2px 8px;border-radius:4px;font-weight:600;font-size:12px;background:#e6edf3}
.badge-clean{background:#dafbe1;color:#116329}
.badge-warn{background:#fff8c5;color:#7d4e00}
.badge-fail{background:#ffebe9;color:#a40e26}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:16px}
.card{background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:12px}
.card img{display:block;max-width:100%;height:auto;border:1px solid #e6edf3;margin-top:8px}
.tags{font-size:12px;color:#57606a;margin:4px 0 8px}
table{border-collapse:collapse;width:100%;background:#fff;margin-bottom:24px}
th,td{border:1px solid #d0d7de;padding:6px 10px;text-align:left;font-size:13px}
th{background:#f0f3f6}
"""


def _esc(value: object) -> str:
    """Escape *value* for HTML text and quoted attributes."""
    return html.escape(str(value), quote=True)


def _href(rel_path: str) -> str:
    """Percent-encode a relative artifact path while preserving slashes."""
    normalized = rel_path.replace("\\", "/").lstrip("/")
    return _esc(quote(normalized, safe="/"))


def _verdict_class(verdict: str) -> str:
    """CSS modifier class for a browser_pass verdict label."""
    if verdict == "CLEAN":
        return "badge badge-clean"
    return "badge badge-fail"


def _axis_tags(item: Mapping[str, object]) -> list[str]:
    """Summary tags for the rendering axes shared by cards and comparisons."""
    dims = f"{_esc(item['width'])}x{_esc(item['height'])}"
    parts = [dims, _esc(item["mode"]), f"scripts-{_esc(item['scripts'])}"]
    zoom = item.get("zoom")
    if zoom is not None and zoom != 100:
        parts.append(f"{_esc(zoom)}%")
    forced = item.get("forced_colors")
    if forced and forced != "none":
        parts.append(f"forced-colors: {_esc(forced)}")
    state = item.get("state")
    if state:
        parts.append(f"state: {_esc(state)}")
    return parts


def _render_card(item: Mapping[str, object]) -> str:
    """Render one rendering entry as an HTML card."""
    engine = _esc(item["engine"])
    page = _esc(item["page"])
    parts = _axis_tags(item)
    dims = parts[0]

    faults = cast(Sequence[str], item.get("faults", ()))
    findings = cast(Mapping[str, Sequence[object]], item.get("findings", {}))
    verdicts = cast(Mapping[str, str], item.get("verdicts", {}))
    status_bits: list[str] = []
    if faults:
        status_bits.append(
            f'<p class="badge badge-fail">fault: {_esc("; ".join(faults))}</p>'
        )
    if findings:
        names = ", ".join(_esc(k) for k in findings)
        status_bits.append(f'<p class="badge badge-warn">findings: {names}</p>')
    if "not planted" in verdicts.values():
        status_bits.append('<p class="badge badge-fail">proof: not planted</p>')
    if "missed" in verdicts.values():
        status_bits.append('<p class="badge badge-fail">proof: missed</p>')
    if not status_bits:
        status_bits.append('<p class="badge badge-clean">clean</p>')

    files = cast(Sequence[str], item.get("screenshot_files", ()))
    if files:
        alt = f"{engine} {page} {dims}"
        images = "".join(
            f'<a href="{_href(path)}"><img src="{_href(path)}" loading="lazy" alt="{alt}"/></a>'
            for path in files
        )
    else:
        images = '<p class="meta">No screenshot captured.</p>'

    return (
        '<article class="card">'
        f"<h3>{engine}: <code>{page}</code></h3>"
        f'<div class="tags">{" &middot; ".join(parts)}</div>'
        f"{''.join(status_bits)}{images}</article>"
    )


def _render_cross_engine(comparisons: Sequence[Mapping[str, object]]) -> str:
    """Render the cross-engine differences section, or an empty string when none."""
    diffs = [c for c in comparisons if cast(Sequence[object], c.get("differences", ()))]
    if not diffs:
        return ""
    rows = "".join(
        "<tr>"
        f"<td><code>{_esc(c['page'])}</code></td>"
        f"<td>{' &middot; '.join(_axis_tags(c))}</td>"
        f"<td>{_esc(c['reference'])} vs {_esc(c['other'])}</td>"
        f"<td>{len(cast(Sequence[object], c.get('differences', ())))}</td>"
        "</tr>"
        for c in diffs
    )
    return (
        "<section><h2>Cross-engine differences</h2>"
        "<table><thead><tr><th>Page</th><th>Axes</th><th>Engines</th>"
        f"<th>Differences</th></tr></thead><tbody>{rows}</tbody></table></section>"
    )


def render_gallery(document: Mapping[str, object]) -> str:
    """Render a complete, static HTML5 gallery document for *document*."""
    verdict = str(document.get("verdict", ""))
    facts = cast(Mapping[str, object], document.get("facts", {}))
    started = _esc(facts.get("started", ""))
    base_url = _esc(facts.get("base_url", ""))
    commit_raw = facts.get("commit")
    commit = _esc(commit_raw) if commit_raw else "unknown"
    dirty = " (dirty)" if facts.get("tree_dirty") else ""
    engines_map = cast(Mapping[str, object], facts.get("engines", {}))
    engines = ", ".join(f"{_esc(k)} {_esc(v)}" for k, v in engines_map.items())

    renderings = cast(Sequence[Mapping[str, object]], document.get("renderings", ()))
    if renderings:
        cards = (
            f'<div class="grid">{"".join(_render_card(r) for r in renderings)}</div>'
        )
    else:
        cards = '<p class="meta">No renderings recorded.</p>'

    cross = _render_cross_engine(
        cast(Sequence[Mapping[str, object]], document.get("cross_engine", ()))
    )
    engine_line = f" &middot; Engines: {engines}" if engines else ""
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8"/>\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>\n'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
        "base-uri 'none'; form-action 'none'\"/>\n"
        f"<title>browser_pass gallery ({_esc(verdict)})</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<header>\n"
        f'<h1>browser_pass <span class="{_verdict_class(verdict)}">{_esc(verdict)}</span></h1>\n'
        f'<p class="meta">Started: {started} &middot; URL: <code>{base_url}</code> '
        f"&middot; Commit: <code>{commit}</code>{dirty}{engine_line}</p>\n"
        '<p class="meta"><a href="report.md">report.md</a> &middot; '
        '<a href="report.json">report.json</a></p>\n'
        "</header>\n"
        f"{cross}"
        f"<main><h2>Renderings</h2>{cards}</main>\n"
        "</body>\n"
        "</html>\n"
    )


def write_gallery(run_dir: Path, document: Mapping[str, object]) -> Path:
    """Write ``index.html`` atomically into *run_dir* and return its path."""
    content = render_gallery(document)
    run_dir.mkdir(parents=True, exist_ok=True)
    target = run_dir / GALLERY_NAME
    handle, temp = tempfile.mkstemp(
        dir=run_dir, prefix=f".{GALLERY_NAME}.", suffix=".tmp"
    )
    try:
        try:
            stream = os.fdopen(
                handle, "w", encoding="utf-8", errors="backslashreplace", newline="\n"
            )
        except BaseException:
            os.close(handle)
            raise
        with stream:
            stream.write(content)
        os.replace(temp, target)
    finally:
        Path(temp).unlink(missing_ok=True)
    return target
