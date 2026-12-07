"""Suite: the pdfinfo parser, by example.

It is fed captured poppler output (`_print_fixtures`). The column tables of pdffonts and
pdfimages are `test_pdf_tables.py`'s; every parser by property is `test_pdf_tools_fuzz.py`'s;
running the readers themselves, through fake executables, is `test_pdf_tools_run.py`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import pdf_tools  # noqa: E402 - the tool's private src/, via the insert above
from _print_fixtures import INFO_TEXT  # noqa: E402 - beside this module, via the loader's top_level_dir
from pdf_tools import PageSize, PopplerError  # noqa: E402 - as above

#: A character `str.splitlines` ends a line at and poppler does not: it prints it raw inside
#: a value (measured in a pdfinfo title).
_LINE_SEPARATOR = chr(0x2028)


def info_with(old: str, new: str) -> str:
    """The captured pdfinfo text with the line starting `old` replaced by `new` (or dropped)."""
    lines = [new if line.startswith(old) else line for line in INFO_TEXT.splitlines()]
    return "\n".join(line for line in lines if line) + "\n"


class ParsePdfinfoTests(unittest.TestCase):
    """`pdfinfo -rawdates` text: sizes, flags, and a date's class, never its value."""

    def test_the_captured_chromium_output_parses_exactly(self) -> None:
        fields = {
            "Title": "Format Probe",
            "Creator": "Chromium",
            "Producer": "Skia/PDF m153",
            "CreationDate": "D:20000101000000+00'00'",
            "ModDate": "D:20000101000000+00'00'",
            "Custom Metadata": "no",
            "Metadata Stream": "no",
            "Tagged": "yes",
            "UserProperties": "no",
            "Suspects": "no",
            "Form": "none",
            "JavaScript": "no",
            "Pages": "1",
            "Encrypted": "no",
            "Page    1 size": "612 x 792 pts (letter)",
            "Page    1 rot": "0",
            "File size": "29273 bytes",
            "Optimized": "no",
            "PDF version": "1.4",
        }
        expected = pdf_tools.PdfInfo(
            pages=1,
            page_sizes=(PageSize(612.0, 792.0, "Letter"),),
            fields=fields,
            title="Format Probe",
            creator="Chromium",
            producer="Skia/PDF m153",
            author_present=False,
            tagged=True,
            pdf_version="1.4",
            encrypted=False,
            dates={"CreationDate": "utc", "ModDate": "utc"},
        )
        self.assertEqual(pdf_tools.parse_pdfinfo(INFO_TEXT), expected)

    def date_class(self, raw: str) -> str:
        """The class `parse_pdfinfo` gives a CreationDate of `raw`."""
        text = info_with("CreationDate:", f"CreationDate:    {raw}")
        return pdf_tools.parse_pdfinfo(text).dates["CreationDate"]

    def test_a_date_at_zero_offset_either_sign_or_z_is_utc(self) -> None:
        # Measured: macOS's Quartz PDFContext, the path Safari prints through, writes
        # `Z00'00'`: a Z and then its zero offset.
        for raw in (
            "D:20000101000000+00'00'",
            "D:20000101000000-00'00'",
            "D:20000101000000Z",
            "D:20000101000000Z00'00'",
            "D:20000101000000Z00'00",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(self.date_class(raw), "utc")

    def test_any_other_offset_is_withheld(self) -> None:
        for raw in ("D:20000101000000-04'00'", "D:20000101000000+05'30"):
            with self.subTest(raw=raw):
                self.assertEqual(self.date_class(raw), "local offset (withheld)")

    def test_a_date_that_does_not_parse_is_unparsed(self) -> None:
        # No offset states no zone, so it cannot be told to be UTC: it is not a known form.
        for raw in ("yesterday", "D:2000", "D:20000101000000"):
            with self.subTest(raw=raw):
                self.assertEqual(self.date_class(raw), "unparsed")

    def test_an_author_with_a_value_is_present_and_an_empty_one_is_not(self) -> None:
        named = pdf_tools.parse_pdfinfo(INFO_TEXT + "Author:          Someone Fake\n")
        empty = pdf_tools.parse_pdfinfo(INFO_TEXT + "Author:          \n")
        self.assertTrue(named.author_present)
        self.assertFalse(empty.author_present)
        self.assertEqual(empty.fields["Author"], "")

    def page_size(self, value: str) -> PageSize:
        """The one page size `parse_pdfinfo` reads from a size line of `value`."""
        text = info_with("Page    1 size:", f"Page    1 size:  {value}")
        (size,) = pdf_tools.parse_pdfinfo(text).page_sizes
        return size

    def test_a4_letter_on_its_side_and_an_odd_size(self) -> None:
        cases = {
            "595 x 842 pts (A4)": PageSize(595.0, 842.0, "A4"),
            "792 x 612 pts (letter)": PageSize(792.0, 612.0, "Letter"),
            "500.5 x 300.25 pts": PageSize(500.5, 300.25, None),
        }
        for printed, expected in cases.items():
            with self.subTest(printed):
                self.assertEqual(self.page_size(printed), expected)

    def test_a_size_is_named_after_rounding(self) -> None:
        self.assertEqual(self.page_size("595.276 x 841.89 pts (A4)").name, "A4")

    def test_every_page_of_a_multi_page_listing_is_read_in_order(self) -> None:
        text = info_with("Pages:", "Pages:           2")
        info = pdf_tools.parse_pdfinfo(text + "Page    2 size:  842 x 595 pts (A4)\n")
        self.assertEqual(info.pages, 2)
        self.assertEqual([size.name for size in info.page_sizes], ["Letter", "A4"])

    def test_the_single_page_form_plain_pdfinfo_prints_is_read(self) -> None:
        text = info_with("Page    1 size:", "Page size:       612 x 792 pts (letter)")
        info = pdf_tools.parse_pdfinfo(text)
        self.assertEqual(info.page_sizes, (PageSize(612.0, 792.0, "Letter"),))

    def test_tagged_absent_is_unknown_and_no_is_false(self) -> None:
        self.assertIsNone(pdf_tools.parse_pdfinfo(info_with("Tagged:", "")).tagged)
        untagged = info_with("Tagged:", "Tagged:          no")
        self.assertFalse(pdf_tools.parse_pdfinfo(untagged).tagged)

    def test_an_encrypted_file_with_its_permissions_is_encrypted(self) -> None:
        line = "Encrypted:       yes (print:yes copy:no change:no addNotes:no algorithm:AES)"
        self.assertTrue(
            pdf_tools.parse_pdfinfo(info_with("Encrypted:", line)).encrypted
        )

    def test_absent_metadata_reads_as_none(self) -> None:
        info = pdf_tools.parse_pdfinfo("Pages:           3\n")
        metadata = (info.title, info.creator, info.producer, info.pdf_version)
        self.assertEqual(metadata, (None, None, None, None))
        self.assertEqual(
            (info.page_sizes, dict(info.dates), info.encrypted), ((), {}, False)
        )

    def test_a_line_that_is_no_field_continues_the_one_before_it(self) -> None:
        # Every printed line must reach the privacy matcher, even one poppler never prints.
        info = pdf_tools.parse_pdfinfo(INFO_TEXT + "file:///nowhere\n")
        self.assertEqual(info.fields["PDF version"], "1.4\nfile:///nowhere")

    def test_a_line_separator_inside_a_value_starts_no_field(self) -> None:
        # Measured: pdfinfo prints a title's U+2028 raw. Only a newline ends one of its
        # lines, so the `Author: x` after the separator stays in the title.
        title = f"Format{_LINE_SEPARATOR}Author: x"
        info = pdf_tools.parse_pdfinfo(info_with("Title:", f"Title:           {title}"))
        self.assertFalse(info.author_present)
        self.assertNotIn("Author", info.fields)
        self.assertEqual(info.title, title)

    def test_a_repeated_field_keeps_both_values(self) -> None:
        info = pdf_tools.parse_pdfinfo(INFO_TEXT + "Title:           Second\n")
        self.assertEqual(info.fields["Title"], "Format Probe\nSecond")

    def test_malformed_text_raises(self) -> None:
        size = "Page    1 size:"
        # Each case names the fragment its message must carry, so none passes by failing early.
        cases = {
            "no Pages line": info_with("Pages:", ""),
            "Pages is not a whole number": info_with("Pages:", "Pages:    one"),
            "not a whole number: '999": info_with("Pages:", "Pages: " + "9" * 30),
            "is not `W x H pts`": info_with(size, f"{size}  wide x tall pts"),
            "Tagged is neither yes nor no": info_with("Tagged:", "Tagged:   maybe"),
            "no field before any field": "  stray\n" + INFO_TEXT,
        }
        for fragment, text in cases.items():
            with self.subTest(fragment), self.assertRaises(PopplerError) as caught:
                pdf_tools.parse_pdfinfo(text)
            self.assertIn(fragment, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
