"""Parse the column tables poppler's `pdffonts` and `pdfimages -list` print.

Pure functions of the text a reader printed, so they are tested, and fuzzed, on captured
output alone; `pdf_tools` runs the readers and re-exports what is read here. The number and
yes/no readers, and `PopplerError`, are shared with its `pdfinfo` parser.

Measured traps (poppler 26.08) shape the reading:

- `pdffonts` pads its name column to 36 bytes and lets a longer name overflow it, so in
  characters every later column moves from row to row: right after a long name, left after a
  multibyte one. Columns are located from the dashed rule, then re-anchored on each row.
- An object with no number of its own gets one token where `num gen` would be: `[inline]`
  for an inline image, `[none]` for a direct dictionary (measured in pdffonts; the pdfimages
  binary holds the same string).
- `pdfimages -list` prints a density under 1 ppi as a decimal.
- pdffonts prints a name's form feed and U+2028 raw, so output is cut into lines at a newline
  alone, never by `str.splitlines`. Decoding reads a carriage return as a newline, though: a
  font name holding one fails the fonts read, as a finding.

Entry point assumptions: none; it imports only the standard library.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

#: Digits allowed in a whole number. No real count needs more, and the bound keeps `int()`
#: inside its conversion limit and a size inside a float's finite range.
_MAX_DIGITS: Final = 18
_WHOLE: Final = re.compile(rf"[0-9]{{1,{_MAX_DIGITS}}}")
#: A decimal number, as a pattern: `pdf_tools` reads a page size with it too.
DECIMAL: Final = rf"[0-9]{{1,{_MAX_DIGITS}}}(?:\.[0-9]+)?"

#: A table's dashed rule: one run of dashes per column, single spaces between.
_RULE: Final = re.compile(r"-+(?: -+)*")
_DASH_RUN: Final = re.compile(r"-+")

#: An object ID's two tokens, `num gen`.
_ID_TOKENS: Final = 2
#: What poppler prints for `num gen` of an object with no number of its own (a trap above).
_NO_NUMBER: Final = "[none]"
_FONT_NO_ID: Final = frozenset({_NO_NUMBER})
_IMAGE_NO_ID: Final = frozenset({_NO_NUMBER, "[inline]"})

#: pdffonts' header words, in order.
_FONT_HEADER: Final = tuple("name type encoding emb sub uni object ID".split())
#: The dashed runs of pdffonts' rule: `object ID` shares one.
_FONT_COLUMNS: Final = 7
#: The answers between the encoding and the object ID: emb, sub, uni.
_FONT_ANSWERS: Final = 3
#: A subset tag: six capitals and `+` (ISO 32000-1, 9.6.4) before a font's name; pdf_text's too.
SUBSET_TAG: Final = re.compile(r"^[A-Z]{6}\+(?=.)", re.DOTALL)

#: pdfimages -list's header words, in order.
_IMAGE_HEADER: Final = tuple(
    "page num type width height color comp bpc enc interp object ID x-ppi y-ppi size ratio".split()
)
#: Tokens before the object ID and after it; between them, `num gen` or an `_IMAGE_NO_ID`.
_IMAGE_HEAD: Final = 10
_IMAGE_TAIL: Final = 4
#: A density: pdfimages prints one under 1 ppi as `%5.3f` (`0.072`, measured), any other whole.
_PPI: Final = re.compile(DECIMAL)
#: pdfimages prints a stored size as a number and a binary unit: `203B`, `12.5K`, `1.2M`.
_SIZE: Final = re.compile(rf"(?P<number>{DECIMAL})(?P<unit>[BKM])")
_SIZE_UNITS: Final[Mapping[str, int]] = MappingProxyType(
    {"B": 1, "K": 1024, "M": 1024 * 1024}
)

_YES_NO: Final[Mapping[str, bool]] = MappingProxyType({"yes": True, "no": False})


class PopplerError(RuntimeError):
    """A poppler reader could not run, failed, or printed something its parser cannot read."""


@dataclass(frozen=True)
class FontRow:
    """One `pdffonts` row: the name as printed, and without its subset tag."""

    name: str
    base_name: str
    subset: bool
    type: str
    encoding: str
    embedded: bool
    unicode: bool


@dataclass(frozen=True)
class ImageRow:
    """One `pdfimages -list` row: where an image is drawn, how it is stored, its density."""

    page: int
    width: int
    height: int
    color: str
    bpc: int
    encoding: str
    x_ppi: int
    y_ppi: int
    size_bytes: int


# fuzz-target
def parse_pdffonts(text: str) -> tuple[FontRow, ...]:
    """Parse `pdffonts` output; a table with no rows is `()`.

    Raises:
        PopplerError: no pdffonts table, or a row that does not fit it.
    """
    rule, rows = _table(text, _FONT_HEADER, "pdffonts")
    columns = [run.span() for run in _DASH_RUN.finditer(rule)]
    if len(columns) != _FONT_COLUMNS:
        raise PopplerError(f"pdffonts printed a rule of {len(columns)} columns")
    name_end, encoding_start = columns[0][1], columns[2][0]
    return tuple(_parse_font_row(row, name_end, encoding_start) for row in rows)


def _parse_font_row(row: str, name_end: int, encoding_start: int) -> FontRow:
    """One pdffonts row, re-anchored on its encoding column.

    The answers and the object ID after the encoding are whitespace tokens, read from the
    right. The encoding is the last token before them, and where it starts, against where the
    rule puts it, is how far this row's name moved every later column. The name column's end
    moved by the same amount, which is how a name holding spaces is told from the type after it.
    """
    left, emb, sub, uni = _font_cells(row)
    encoding = left.split()[-1]
    encoding_at = len(left) - len(encoding)
    split_at = name_end + encoding_at - encoding_start
    if not 0 < split_at < encoding_at or not left[split_at].isspace():
        raise PopplerError(
            f"pdffonts printed a row whose columns do not line up: {row!r}"
        )
    name, kind = left[:split_at].strip(), left[split_at:encoding_at].strip()
    if not name or not kind:
        raise PopplerError(f"pdffonts printed a row with an empty column: {row!r}")
    return FontRow(
        name=name,
        base_name=SUBSET_TAG.sub("", name, count=1),
        subset=parse_yes_no(sub, "pdffonts sub"),
        type=kind,
        encoding=encoding,
        embedded=parse_yes_no(emb, "pdffonts emb"),
        unicode=parse_yes_no(uni, "pdffonts uni"),
    )


def _font_cells(row: str) -> list[str]:
    """`row` as [the name through the encoding, emb, sub, uni], its object ID checked and cut.

    The ID is `num gen`, or pdffonts' `[none]` (a trap above): one ID token or two.
    """
    id_length = 1 if row.endswith(_NO_NUMBER) else _ID_TOKENS
    parts = row.rsplit(maxsplit=_FONT_ANSWERS + id_length)
    if len(parts) != 1 + _FONT_ANSWERS + id_length:
        raise PopplerError(
            f"pdffonts printed a row that does not fit its table: {row!r}"
        )
    if not _is_object_id(parts[1 + _FONT_ANSWERS :], _FONT_NO_ID):
        raise PopplerError(
            f"pdffonts printed a row whose object ID is neither `num gen` nor [none]: {row!r}"
        )
    return parts[: 1 + _FONT_ANSWERS]


# fuzz-target
def parse_pdfimages_list(text: str) -> tuple[ImageRow, ...]:
    """Parse `pdfimages -list` output; a table with no rows is `()`.

    Raises:
        PopplerError: no pdfimages table, or a row that does not fit it.
    """
    _, rows = _table(text, _IMAGE_HEADER, "pdfimages")
    return tuple(_parse_image_row(row) for row in rows)


def _parse_image_row(row: str) -> ImageRow:
    """One pdfimages row. Its rule is one unbroken run, so the row splits on whitespace."""
    tokens = row.split()
    # A row too short to hold both ends leaves no object ID between them, and fails here.
    if not _is_object_id(tokens[_IMAGE_HEAD:-_IMAGE_TAIL], _IMAGE_NO_ID):
        raise PopplerError(
            f"pdfimages printed a row that does not fit its table: {row!r}"
        )
    # Each cell by its header word; `type` and `ratio` are read by nothing.
    cells = dict(zip(_IMAGE_HEADER[:_IMAGE_HEAD], tokens[:_IMAGE_HEAD], strict=True))
    cells.update(zip(_IMAGE_HEADER[-_IMAGE_TAIL:], tokens[-_IMAGE_TAIL:], strict=True))
    parse_whole(cells["num"], "pdfimages num")
    parse_whole(cells["comp"], "pdfimages comp")
    parse_yes_no(cells["interp"], "pdfimages interp")
    return ImageRow(
        page=parse_whole(cells["page"], "pdfimages page"),
        width=parse_whole(cells["width"], "pdfimages width"),
        height=parse_whole(cells["height"], "pdfimages height"),
        color=cells["color"],
        bpc=parse_whole(cells["bpc"], "pdfimages bpc"),
        encoding=cells["enc"],
        x_ppi=_parse_ppi(cells["x-ppi"], "pdfimages x-ppi"),
        y_ppi=_parse_ppi(cells["y-ppi"], "pdfimages y-ppi"),
        size_bytes=_parse_size(cells["size"]),
    )


def _is_object_id(tokens: list[str], no_number: frozenset[str]) -> bool:
    """Whether `tokens` are an object ID: `num gen`, or one token of `no_number`."""
    if len(tokens) == 1:
        return tokens[0] in no_number
    return len(tokens) == _ID_TOKENS and all(map(_WHOLE.fullmatch, tokens))


def _parse_ppi(token: str, what: str) -> int:
    """A density as the nearest whole ppi, so a decimal under 1 such as `0.180` is 0."""
    if _PPI.fullmatch(token) is None:
        raise PopplerError(f"{what} is not a number: {token!r}")
    return round(float(token))


def _parse_size(token: str) -> int:
    """A stored size such as `203B`, `12.5K` or `1.2M`, in bytes (K and M are 1024-based)."""
    match = _SIZE.fullmatch(token)
    if match is None:
        raise PopplerError(
            f"pdfimages printed a size that is not a number and unit: {token!r}"
        )
    return round(float(match["number"]) * _SIZE_UNITS[match["unit"]])


def _table(text: str, header: tuple[str, ...], tool: str) -> tuple[str, list[str]]:
    """The dashed rule and the rows of `tool`'s table, checked against its `header` words.

    Rows end at a newline alone (a trap above): a name's form feed would cut one in two.
    """
    lines = [line.rstrip() for line in text.split("\n") if line.strip()]
    if (
        len(lines) < 2
        or tuple(lines[0].split()) != header
        or not _RULE.fullmatch(lines[1])
    ):
        raise PopplerError(f"{tool} printed no table headed `{' '.join(header)}`")
    return lines[1], lines[2:]


def parse_whole(token: str, what: str) -> int:
    """`token` as a non-negative whole number, or a PopplerError naming `what`."""
    if _WHOLE.fullmatch(token) is None:
        raise PopplerError(f"{what} is not a whole number: {token!r}")
    return int(token)


def parse_yes_no(token: str, what: str) -> bool:
    """`yes` or `no` as a bool, or a PopplerError naming `what`."""
    if token not in _YES_NO:
        raise PopplerError(f"{what} is neither yes nor no: {token!r}")
    return _YES_NO[token]
