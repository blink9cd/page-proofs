"""Static HTML gallery page for a print_pass run.

Renders a self-contained, script-free ``index.html`` beside ``report.json`` listing run
totals, PDFs with their rendered page PNGs and extracted text links, and any comparison
summaries. All text is HTML-escaped and relative artifact paths are percent-encoded.

Entry point assumptions: standard library only; pure ``render_gallery`` plus atomic
``write_gallery`` operating on the report dictionary written by ``print_report_output``.
"""

from __future__ import annotations

import html
import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, cast
from urllib.parse import quote

#: File written beside ``report.json`` in the output directory.
GALLERY_NAME: Final = "index.html"

_CSS: Final = """\
body{font:14px/1.5 system-ui,-apple-system,sans-serif;margin:0;padding:24px;background:#f8f9fa;color:#111}
h1,h2,h3{margin:0 0 8px}
header{margin-bottom:24px;padding-bottom:16px;border-bottom:1px solid #d0d7de}
.meta{color:#57606a;margin:6px 0}
.badge{display:inline-block;padding:2px 8px;border-radius:4px;font-weight:600;font-size:12px;background:#e6edf3}
.badge-ok{background:#dafbe1;color:#116329}
.badge-warn{background:#fff8c5;color:#7d4e00}
.badge-fail{background:#ffebe9;color:#a40e26}
.card{background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:12px;margin-bottom:16px}
.thumbs{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px;margin-top:8px}
.thumbs img{display:block;max-width:100%;height:auto;border:1px solid #e6edf3}
table{border-collapse:collapse;width:100%;background:#fff;margin:8px 0 16px}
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


def _render_pdf_card(pdf: Mapping[str, object], *, link_pdf: bool) -> str:
    """Render one PDF entry with links, problems, and rendered-page thumbnails."""
    pdf_file = str(pdf.get("file", ""))
    label = f"<code>{_esc(pdf_file)}</code>"
    links = [f'<a href="{_href(pdf_file)}">{label}</a>' if link_pdf else label]
    text_info = pdf.get("text")
    if isinstance(text_info, Mapping) and text_info.get("file"):
        text_file = str(text_info["file"])
        links.append(f'<a href="{_href(text_file)}">text</a>')

    problems = cast(Sequence[Mapping[str, object]], pdf.get("problems", ()))
    prob_html = ""
    if problems:
        items = "".join(
            f"<li><strong>{_esc(p.get('severity', ''))}</strong>: {_esc(p.get('what', ''))}</li>"
            for p in problems
        )
        prob_html = f"<ul>{items}</ul>"

    renders = cast(Mapping[str, object], pdf.get("renders", {}))
    files = cast(Sequence[str], renders.get("files", ()))
    if files:
        thumbs = (
            '<div class="thumbs">'
            + "".join(
                f'<a href="{_href(path)}"><img src="{_href(path)}" loading="lazy" '
                f'alt="{_esc(path)}"/></a>'
                for path in files
            )
            + "</div>"
        )
    else:
        thumbs = '<p class="meta">No rendered pages.</p>'

    return (
        '<article class="card">'
        f"<h3>{' &middot; '.join(links)}</h3>"
        f"{prob_html}{thumbs}</article>"
    )


def _render_comparison(comp: Mapping[str, object]) -> str:
    """Render one comparison entry with its per-page diff table."""
    identical = bool(comp.get("identical"))
    badge = (
        '<span class="badge badge-ok">Identical</span>'
        if identical
        else '<span class="badge badge-fail">Differs</span>'
    )
    counts = cast(Sequence[object], comp.get("page_count", ()))
    count_text = " / ".join(_esc(c) for c in counts)
    pages = cast(Sequence[Mapping[str, object]], comp.get("pages", ()))
    rows = []
    for page in pages:
        bbox = page.get("bbox_pt")
        bbox_text = (
            ", ".join(_esc(v) for v in cast(Sequence[object], bbox))
            if bbox is not None
            else "none"
        )
        diff_pixels = page.get("differing_pixels", 0)
        diff_text = _esc(diff_pixels) if diff_pixels is not None else "n/a"
        rows.append(
            "<tr>"
            f"<td>{_esc(page.get('page', ''))}</td>"
            f"<td>{'yes' if page.get('identical') else 'no'}</td>"
            f"<td>{diff_text}</td>"
            f"<td>{bbox_text}</td>"
            "</tr>"
        )
    return (
        '<article class="card">'
        f"<h3><code>{_esc(comp.get('a', ''))}</code> vs "
        f"<code>{_esc(comp.get('b', ''))}</code> {badge}</h3>"
        f'<p class="meta">Pages: {count_text}</p>'
        "<table><thead><tr><th>Page</th><th>Identical</th>"
        "<th>Differing pixels</th><th>Bounding box (pt)</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></article>"
    )


def _render_non_pdf_problems(report: Mapping[str, object]) -> str:
    """Render redirect and state problems, or an empty string when none."""
    entries: list[tuple[str, Mapping[str, object]]] = []
    for redirect in cast(Sequence[Mapping[str, object]], report.get("redirects", ())):
        where = str(redirect.get("target", ""))
        for problem in cast(
            Sequence[Mapping[str, object]], redirect.get("problems", ())
        ):
            entries.append((where, problem))
    for state in cast(Sequence[Mapping[str, object]], report.get("states", ())):
        where = f"{state.get('target', '')}/{state.get('state', '')}"
        for problem in cast(Sequence[Mapping[str, object]], state.get("problems", ())):
            entries.append((where, problem))
    if not entries:
        return ""
    items = "".join(
        f"<li><strong>{_esc(p.get('severity', ''))}</strong> "
        f"(<code>{_esc(where)}</code>): {_esc(p.get('what', ''))}</li>"
        for where, p in entries
    )
    return f"<section><h2>State and redirect problems</h2><ul>{items}</ul></section>"


def render_gallery(report: Mapping[str, object]) -> str:
    """Render a complete, static HTML5 gallery document for *report*."""
    mode = _esc(report.get("mode", ""))
    totals = report.get("totals")
    totals_line = ""
    if isinstance(totals, Mapping):
        bits = [
            f"{_esc(k)}: {_esc(totals[k])}"
            for k in ("states", "pdfs", "findings", "warnings")
            if k in totals
        ]
        if bits:
            totals_line = f" &middot; {' &middot; '.join(bits)}"

    link_pdfs = report.get("mode") == "make"
    sections: list[str] = []
    other_problems = _render_non_pdf_problems(report)
    if other_problems:
        sections.append(other_problems)
    if "pdfs" in report:
        pdfs = cast(Sequence[Mapping[str, object]], report["pdfs"])
        if pdfs:
            sections.append(
                "<section><h2>PDFs</h2>"
                + "".join(_render_pdf_card(pdf, link_pdf=link_pdfs) for pdf in pdfs)
                + "</section>"
            )
        else:
            sections.append(
                '<section><h2>PDFs</h2><p class="meta">No PDFs recorded.</p></section>'
            )

    comparisons = cast(Sequence[Mapping[str, object]], report.get("comparisons", ()))
    if comparisons:
        sections.append(
            "<section><h2>Comparisons</h2>"
            + "".join(_render_comparison(c) for c in comparisons)
            + "</section>"
        )

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8"/>\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>\n'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
        "base-uri 'none'; form-action 'none'\"/>\n"
        f"<title>print_pass gallery ({mode})</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "<header>\n"
        f'<h1>print_pass <span class="badge">{mode}</span></h1>\n'
        f'<p class="meta"><a href="report.json">report.json</a>{totals_line}</p>\n'
        "</header>\n"
        f"<main>{''.join(sections)}</main>\n"
        "</body>\n"
        "</html>\n"
    )


def write_gallery(report: Mapping[str, object], out_dir: Path) -> Path:
    """Write ``index.html`` atomically into *out_dir* and return its path."""
    content = render_gallery(report)
    target = out_dir / GALLERY_NAME
    handle, temp = tempfile.mkstemp(
        dir=out_dir, prefix=f".{GALLERY_NAME}.", suffix=".tmp"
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
