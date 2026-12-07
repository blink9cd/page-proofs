"""Read a PDF through poppler's own inspectors, and parse what they print.

`pdfinfo`, `pdffonts` and `pdfimages -list` are poppler's command-line readers. Each runs
through the shared `bounded_run`, under a timeout and a memory bound, so a reader that hangs or
swells on a hostile PDF is killed, tree and all, instead of hanging the pass or exhausting the
machine; every failure (an absent binary, a non-zero exit, a timeout, the memory bound)
surfaces as one `PopplerError` naming the tool. The parsers are pure functions of the text a
reader printed, so they are tested, and fuzzed, on captured output alone.

Measured traps (poppler 26.08) shape the reading:

- Dates are read raw (`pdfinfo -rawdates`). Plain `pdfinfo` displays a date converted to the
  local zone, which is not what the file stores. Only a date's class is kept here (`utc`,
  `local offset (withheld)` or `unparsed`), never its value.
- pdfinfo prints a title's U+2028 raw, so output is cut into lines at a newline alone, never
  by `str.splitlines`.

The column tables of `pdffonts` and `pdfimages -list` are parsed in `pdf_tables`, beside
this module, whose traps are its own; what it reads is re-exported here.

Entry point assumptions: poppler's readers are found on `PATH` (`missing_tools` says which
are not), and every run is given a timeout; the memory bound is this module's own.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

# The shared tree-killing subprocess runner: a folder beside this tool's own, named rather
# than searched for, so a same-named folder above the clone is never imported in its place,
# and put near the front of the path, ahead of every installed distribution, so none of the
# same name can shadow it.
sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "bounded_run"))

import bounded_run
from pdf_tables import (
    DECIMAL,
    SUBSET_TAG as SUBSET_TAG,
    FontRow as FontRow,
    ImageRow as ImageRow,
    PopplerError as PopplerError,
    parse_pdffonts as parse_pdffonts,
    parse_pdfimages_list as parse_pdfimages_list,
    parse_whole,
    parse_yes_no,
)

#: Every poppler executable print_pass runs; `pdftoppm` renders pages for another module.
REQUIRED_TOOLS: Final = ("pdfinfo", "pdffonts", "pdfimages", "pdftoppm")

#: The most memory one reader's process tree may use, in bytes: the budget the pypdf and
#: pdfminer reads of the same PDF are held to (`pdf_read_worker.MEMORY_BUDGET_BYTES`). Each
#: reader peaked under 20 MiB on a one-page PDF and under 40 MiB on one nested far past
#: poppler's parser limit (measured, poppler 26.11), so only a PDF built to swell it reaches
#: the bound.
READER_MEMORY_LIMIT: Final = 2 * 1024**3

#: Bytes in a mebibyte, for naming the bound in a refusal.
_MIB: Final = 1024**2


def supported_memory_limit(limit: int) -> int | None:
    """`limit`, or None on Windows, where `bounded_run` cannot bound memory yet.

    `bounded_run` refuses `memory_limit=` on win32, which has no job-object memory cap yet,
    so there `--timeout` alone bounds poppler, as it does the pypdf reads.
    """
    if sys.platform == "win32":  # pragma: only-on win32 - no memory cap there yet
        return None  # pragma: only-on win32 - as above
    return limit


#: Paper sizes named in a report, in points, portrait. Looked up after rounding, either way up.
NAMED_SIZES: Final[Mapping[tuple[int, int], str]] = MappingProxyType(
    {(612, 792): "Letter", (595, 842): "A4"}
)

#: A date's class. Its value is never kept: a local offset says where the file was made.
DATE_UTC: Final = "utc"
DATE_LOCAL: Final = "local offset (withheld)"
DATE_UNPARSED: Final = "unparsed"

#: The Info fields the report prints or asks after, and its dates, as pdfinfo names them.
TITLE_FIELD: Final = "Title"
CREATOR_FIELD: Final = "Creator"
PRODUCER_FIELD: Final = "Producer"
AUTHOR_FIELD: Final = "Author"
_DATE_FIELDS: Final = ("CreationDate", "ModDate")

#: `-l` for "through the last page". pdfinfo clamps a larger last page to the document's own
#: (measured: 99 and 2**31 - 1 both list every page of a 3-page file, exit 0), so one call
#: lists every page. The largest C int, because poppler reads the value into one.
_LAST_PAGE_CEILING: Final = 2**31 - 1

#: `Key: value`, the key from pdfinfo's fixed vocabulary shape; the padding is not the value.
_FIELD_LINE: Final = re.compile(
    r"(?P<key>[A-Za-z][A-Za-z0-9 ]*):(?:[ ]+(?P<value>.*))?"
)
#: `Page size` (plain pdfinfo) or `Page    N size` (with -f/-l).
_PAGE_SIZE_KEY: Final = re.compile(r"Page(?: +[0-9]+)? size")
_PAGE_SIZE: Final = re.compile(rf"(?P<width>{DECIMAL}) x (?P<height>{DECIMAL}) pts")

#: A raw PDF date, `D:YYYYMMDDHHmmSS` and its offset. Zero offset either sign, or Z, is UTC,
#: and so is a Z followed by its zero offset: macOS's Quartz PDFContext, which Safari prints
#: through, writes `Z00'00'` (measured).
_UTC_DATE: Final = re.compile(r"D:[0-9]{14}(?:Z(?:00'00'?)?|[+-]00'00'?)")
_ZONED_DATE: Final = re.compile(r"D:[0-9]{14}[+-][0-9]{2}'[0-9]{2}'?")


@dataclass(frozen=True)
class PageSize:
    """One page's size in points, and its paper name when it is a named size."""

    width_pt: float
    height_pt: float
    name: str | None


@dataclass(frozen=True)
class PdfInfo:
    """What `pdfinfo -rawdates` says about a document.

    `fields` holds every printed field, raw, for the privacy matcher alone; the report reads
    the typed attributes. `dates` maps each Info date present to its class, never its value.
    """

    pages: int
    page_sizes: tuple[PageSize, ...]
    fields: Mapping[str, str]
    title: str | None
    creator: str | None
    producer: str | None
    author_present: bool
    tagged: bool | None
    pdf_version: str | None
    encrypted: bool
    dates: Mapping[str, str]


def missing_tools(which: Callable[[str], str | None] = shutil.which) -> tuple[str, ...]:
    """The `REQUIRED_TOOLS` that `which` cannot find, in `REQUIRED_TOOLS` order."""
    return tuple(tool for tool in REQUIRED_TOOLS if which(tool) is None)


def run_tool(argv: Sequence[str], *, timeout: float) -> str:
    """Run `argv` (a poppler reader first) bounded by `timeout` and memory; return its stdout.

    Raises:
        PopplerError: the binary could not be started, did not finish within `timeout`,
            passed `READER_MEMORY_LIMIT` or could not have its memory watched (killed either
            way), or exited non-zero. The message names the tool and quotes stderr's last
            line, which is where poppler says why.
    """
    tool = Path(argv[0]).name
    try:
        # Stress-tested on mutated PDFs where this tool is developed; that test is not shipped here.
        completed = bounded_run.run_bounded(
            argv,
            timeout=timeout,
            memory_limit=supported_memory_limit(READER_MEMORY_LIMIT),
        )
    except subprocess.TimeoutExpired as error:
        raise PopplerError(
            f"{tool} hit its {timeout:g} s timeout and was killed"
        ) from error
    except bounded_run.MemoryLimitExceeded as error:
        bound = READER_MEMORY_LIMIT // _MIB
        raise PopplerError(
            f"{tool} passed its {bound} MiB memory bound and was killed"
        ) from error
    except bounded_run.MemoryWatchFailed as error:
        raise PopplerError(
            f"{tool}'s memory could not be watched, so it was killed"
        ) from error
    except OSError as error:
        # FileNotFoundError for an absent binary; strerror, never the path, is quoted.
        reason = error.strerror or type(error).__name__
        raise PopplerError(
            f"{tool} could not be started ({reason}); poppler provides it"
        ) from error
    if completed.returncode != 0:
        raise PopplerError(
            f"{tool} exited {completed.returncode}: {_last_line(completed.stderr)}"
        )
    return completed.stdout


def _last_line(stderr: str) -> str:
    """The last non-blank line of `stderr`, or a note that it said nothing."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1] if lines else "(nothing on stderr)"


def info_argv(pdf: Path) -> list[str]:
    """`pdfinfo -rawdates` over every page of `pdf`.

    `--` ends the options in each reader's argv, so a file whose name starts with `-` is
    still read as a file.
    """
    every_page = ["-f", "1", "-l", str(_LAST_PAGE_CEILING)]
    return ["pdfinfo", "-rawdates", *every_page, "--", str(pdf)]


def fonts_argv(pdf: Path) -> list[str]:
    """`pdffonts` over `pdf`."""
    return ["pdffonts", "--", str(pdf)]


def images_argv(pdf: Path) -> list[str]:
    """`pdfimages -list` over `pdf`; `-list` extracts nothing."""
    return ["pdfimages", "-list", "--", str(pdf)]


def read_info(pdf: Path, *, timeout: float) -> PdfInfo:
    """`pdfinfo -rawdates` over every page of `pdf`, parsed."""
    return parse_pdfinfo(run_tool(info_argv(pdf), timeout=timeout))


def read_fonts(pdf: Path, *, timeout: float) -> tuple[FontRow, ...]:
    """`pdffonts` over `pdf`, parsed."""
    return parse_pdffonts(run_tool(fonts_argv(pdf), timeout=timeout))


def read_images(pdf: Path, *, timeout: float) -> tuple[ImageRow, ...]:
    """`pdfimages -list` over `pdf`, parsed."""
    return parse_pdfimages_list(run_tool(images_argv(pdf), timeout=timeout))


# fuzz-target
def parse_pdfinfo(text: str) -> PdfInfo:
    """Parse `pdfinfo -rawdates` output.

    Raises:
        PopplerError: no `Pages` line, a count or page size that is not a number, a `Tagged`
            that is neither yes nor no, or a first line that is no field.
    """
    pairs = _split_fields(text)
    fields: dict[str, str] = {}
    for key, value in pairs:
        # A repeated key keeps both values: each must still reach the privacy matcher.
        fields[key] = f"{fields[key]}\n{value}" if key in fields else value
    if "Pages" not in fields:
        raise PopplerError("pdfinfo printed no Pages line")
    tagged = fields.get("Tagged")
    return PdfInfo(
        pages=parse_whole(fields["Pages"], "pdfinfo Pages"),
        page_sizes=tuple(
            _parse_page_size(value)
            for key, value in pairs
            if _PAGE_SIZE_KEY.fullmatch(key)
        ),
        fields=MappingProxyType(fields),
        title=fields.get(TITLE_FIELD),
        creator=fields.get(CREATOR_FIELD),
        producer=fields.get(PRODUCER_FIELD),
        author_present=bool(fields.get(AUTHOR_FIELD)),
        tagged=None if tagged is None else parse_yes_no(tagged, "pdfinfo Tagged"),
        pdf_version=fields.get("PDF version"),
        # `yes`, or `yes (print:yes copy:no ...)` with the permissions; absent reads as no.
        encrypted=fields.get("Encrypted", "").split(" ", 1)[0] == "yes",
        dates=MappingProxyType(
            {key: _classify_date(fields[key]) for key in _DATE_FIELDS if key in fields}
        ),
    )


def _split_fields(text: str) -> list[tuple[str, str]]:
    """Each `Key: value` line of `text`, in order, a line that is no field joined to the last.

    poppler prints a newline inside a value as `?` (measured), so a continuation line is not
    expected; it is kept rather than dropped, because the privacy matcher reads every value.
    Lines end at a newline alone (a trap above): a title's U+2028 could start an `Author:`.
    """
    pairs: list[tuple[str, str]] = []
    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        if not line:
            continue
        match = _FIELD_LINE.fullmatch(line)
        if match is not None:
            pairs.append((match["key"], match["value"] or ""))
        elif pairs:
            key, value = pairs[-1]
            pairs[-1] = (key, f"{value}\n{line}")
        else:
            raise PopplerError(
                "pdfinfo printed a line that is no field before any field"
            )
    return pairs


def _parse_page_size(value: str) -> PageSize:
    """A `612 x 792 pts (letter)` value as a PageSize, named from `NAMED_SIZES`."""
    match = _PAGE_SIZE.match(value)
    if match is None:
        raise PopplerError(
            f"pdfinfo printed a page size that is not `W x H pts`: {value!r}"
        )
    width, height = float(match["width"]), float(match["height"])
    return PageSize(width, height, _paper_name(width, height))


def _paper_name(width: float, height: float) -> str | None:
    """The `NAMED_SIZES` name of a size rounded to whole points, whichever way up it is."""
    portrait = (round(min(width, height)), round(max(width, height)))
    return NAMED_SIZES.get(portrait)


def _classify_date(raw: str) -> str:
    """The class of a raw PDF date: `utc`, `local offset (withheld)` or `unparsed`."""
    if _UTC_DATE.fullmatch(raw):
        return DATE_UTC
    if _ZONED_DATE.fullmatch(raw):
        return DATE_LOCAL
    return DATE_UNPARSED
