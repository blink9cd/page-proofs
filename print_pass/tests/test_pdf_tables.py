"""Suite: the column-table parsers of poppler's output (`src/pdf_tables.py`), by example.

They are fed captured poppler output (`_print_fixtures`) and rows built in poppler's own
layout, including the two a positional reader gets wrong: a name wider than its column, and a
name padded by bytes rather than characters. The same parsers by property are
`test_pdf_tools_fuzz.py`'s, through `pdf_tools`' re-exports.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_TOOL_DIR / "src"))

import pdf_tables  # noqa: E402 - the tool's private src/, via the insert above
from _print_fixtures import (  # noqa: E402 - beside this module, via the loader's top_level_dir
    FONT_HEADER,
    FONT_RULE,
    FONTS_TEXT,
    IMAGE_HEADER,
    IMAGE_ROW,
    IMAGE_RULE,
    IMAGES_TEXT,
    font_line,
    image_line,
)
from pdf_tables import FontRow, ImageRow, PopplerError  # noqa: E402 - as above

#: Characters `str.splitlines` ends a line at and poppler does not: it prints them raw inside
#: a value (measured in a pdffonts name).
_LINE_SEPARATOR = chr(0x2028)
_FORM_FEED = chr(0x0C)


class ParsePdffontsTests(unittest.TestCase):
    """`pdffonts` rows, located from the dashed rule and re-anchored on each row."""

    def test_the_captured_chromium_output_parses_exactly(self) -> None:
        expected = tuple(
            FontRow(name, base, True, "CID TrueType", "Identity-H", True, True)
            for name, base in (
                ("AAAAAA+Times-Roman", "Times-Roman"),
                ("BAAAAA+TimesNewRomanPSMT", "TimesNewRomanPSMT"),
                ("EAAAAA+Menlo-Regular", "Menlo-Regular"),
            )
        )
        self.assertEqual(pdf_tables.parse_pdffonts(FONTS_TEXT), expected)

    def only_font(self, line: str) -> FontRow:
        """The single row parsed from a table holding just `line`."""
        (row,) = pdf_tables.parse_pdffonts(FONT_HEADER + FONT_RULE + line)
        return row

    def test_a_name_with_spaces_parses(self) -> None:
        name = "ABCDEF+Some Font Name"
        row = self.only_font(font_line(name, sub="yes"))
        expected = FontRow(
            name, "Some Font Name", True, "Type 1", "Standard", False, False
        )
        self.assertEqual(row, expected)

    def test_a_plain_name_is_no_subset_and_no_answers_are_false(self) -> None:
        row = self.only_font(font_line("Helvetica", emb="no", uni="no"))
        expected = FontRow(
            "Helvetica", "Helvetica", False, "Type 1", "Standard", False, False
        )
        self.assertEqual(row, expected)

    def test_a_name_wider_than_its_column_still_parses(self) -> None:
        # Measured: poppler lets a long name overflow `%-36s`, pushing every column right.
        name = "QWERTY+AnExtremelyLongPostScriptFontName With Spaces-BoldItalic"
        row = self.only_font(font_line(name, kind="CID Type 0C (OT)", sub="yes"))
        self.assertEqual(
            (row.name, row.base_name, row.type), (name, name[7:], "CID Type 0C (OT)")
        )

    def test_a_multibyte_name_padded_by_bytes_still_parses(self) -> None:
        # Measured: the padding counts bytes, so in characters the later columns shift left.
        name = "ABCDEF+Café Sans—Pro"
        row = self.only_font(font_line(name, sub="yes"))
        self.assertEqual(
            (row.name, row.base_name, row.type), (name, name[7:], "Type 1")
        )

    def test_a_font_that_is_no_object_of_its_own_still_parses(self) -> None:
        # Measured: a font dictionary written directly in the resources has no object
        # number, and pdffonts prints one `[none]` where `num gen` stand.
        row = self.only_font(font_line("Helvetica", object_id="[none]"))
        expected = FontRow(
            "Helvetica", "Helvetica", False, "Type 1", "Standard", False, False
        )
        self.assertEqual(row, expected)

    def test_a_name_holding_a_form_feed_and_a_line_separator_still_parses(self) -> None:
        # Measured: pdffonts prints both raw inside a name. Only a newline ends a row, so
        # the row stays whole rather than breaking into two that fit nothing.
        name = f"ABCDEF+Foo{_FORM_FEED}Bar{_LINE_SEPARATOR}Baz"
        row = self.only_font(font_line(name, sub="yes"))
        self.assertEqual(
            (row.name, row.base_name, row.type), (name, name[7:], "Type 1")
        )

    def test_a_nameless_font_and_a_bare_tag_keep_their_names(self) -> None:
        nameless = self.only_font(font_line("[none]", kind="Type 3"))
        self.assertEqual(nameless.base_name, "[none]")
        self.assertEqual(self.only_font(font_line("ABCDEF+")).base_name, "ABCDEF+")

    def test_an_empty_table_is_no_fonts(self) -> None:
        self.assertEqual(pdf_tables.parse_pdffonts(FONT_HEADER + FONT_RULE), ())

    def test_tables_that_do_not_fit_raise(self) -> None:
        no_table = "no table headed"
        six_columns = (
            FONT_RULE.rstrip("\n").rsplit(" ", 1)[0] + "\n"
        )  # object ID's gone
        cases = [
            (no_table, ""),
            (no_table, FONT_HEADER.replace("encoding", "charset") + FONT_RULE),
            (no_table, FONT_HEADER + FONT_RULE.replace("-", "=")),
            ("a rule of 6 columns", FONT_HEADER + six_columns),
        ]
        for fragment, text in cases:
            with self.subTest(text=text), self.assertRaises(PopplerError) as caught:
                pdf_tables.parse_pdffonts(text)
            self.assertIn(fragment, str(caught.exception))

    def test_rows_that_do_not_fit_raise(self) -> None:
        good = font_line("Helvetica")
        misaligned, no_id = "columns do not line up", "object ID is neither"
        # (the fragment the message must carry, the row): none may pass by failing early.
        cases = [
            ("does not fit its table", "Helvetica yes no\n"),
            ("uni is neither", good.replace(" no  no  no ", " no  no  maybe")),
            (no_id, good.replace("      7  0", "      x  0")),
            # pdffonts prints `[none]` alone: an inline image's token is no font's ID.
            (no_id, font_line("Helvetica", object_id="[inline]")),
            (no_id, font_line("Helvetica", object_id="7[none]")),
            ("an empty column", f"{'Helvetica':<36}  Standard no no no 7 0\n"),
            (misaligned, "Helvetica Standard no no no 7 0\n"),  # shifted past the name
            # A type wider than its column moves the encoding alone: the gap lands in a word.
            (misaligned, font_line("Helvetica", kind="Type 1" + " " * 12)),
        ]
        for fragment, row in cases:
            with self.subTest(row=row), self.assertRaises(PopplerError) as caught:
                pdf_tables.parse_pdffonts(FONT_HEADER + FONT_RULE + row)
            self.assertIn(fragment, str(caught.exception))


class ParsePdfimagesListTests(unittest.TestCase):
    """`pdfimages -list` rows, split on whitespace below one unbroken dashed rule."""

    captured = ImageRow(1, 64, 32, "icc", 8, "image", 64, 64, 203)

    def only_image(self, line: str) -> ImageRow:
        """The single row parsed from a table holding just `line`."""
        (row,) = pdf_tables.parse_pdfimages_list(IMAGE_HEADER + IMAGE_RULE + line)
        return row

    def test_the_captured_chromium_output_parses_exactly(self) -> None:
        self.assertEqual(pdf_tables.parse_pdfimages_list(IMAGES_TEXT), (self.captured,))

    def test_each_size_suffix_is_a_power_of_1024(self) -> None:
        mebi = 1024 * 1024
        cases = {
            "203B": 203,
            "12.5K": 12_800,
            "2930K": 3_000_320,
            "17.9M": round(17.9 * mebi),
        }
        for printed, expected in cases.items():
            with self.subTest(printed):
                self.assertEqual(
                    self.only_image(image_line(printed)).size_bytes, expected
                )

    def test_an_inline_image_has_no_object_number_and_still_parses(self) -> None:
        # Measured: pdfimages prints one `[inline]` token where `num gen` stand.
        self.assertEqual(
            self.only_image(image_line(object_id="[inline]  ")), self.captured
        )

    def test_an_image_that_is_no_object_of_its_own_still_parses(self) -> None:
        # pdfimages prints `[none]`, like pdffonts, for an image with no object number.
        self.assertEqual(
            self.only_image(image_line(object_id="[none]    ")), self.captured
        )

    def test_a_density_printed_as_a_decimal_rounds_to_whole_ppi(self) -> None:
        # Measured: pdfimages prints a density under 1 ppi as `%5.3f` (`0.072`, `0.540`),
        # so one image drawn huge must not refuse the whole PDF. 0.180 rounds to 0, which
        # is under 1 ppi; 1.5 rounds to 2. Each column is read on its own.
        cases = {("0.180", "1.5"): (0, 2), ("1.5", "0.180"): (2, 0)}
        for (x_ppi, y_ppi), expected in cases.items():
            with self.subTest(x_ppi=x_ppi, y_ppi=y_ppi):
                row = self.only_image(image_line(x_ppi=x_ppi, y_ppi=y_ppi))
                self.assertEqual((row.x_ppi, row.y_ppi), expected)

    def test_an_empty_table_is_no_images(self) -> None:
        self.assertEqual(pdf_tables.parse_pdfimages_list(IMAGE_HEADER + IMAGE_RULE), ())

    def test_rows_that_do_not_fit_raise(self) -> None:
        no_fit, no_size = "does not fit its table", "not a number and unit"
        # (the fragment the message must carry, the row): none may pass by failing early.
        cases = [
            (no_fit, IMAGE_ROW.replace(" 3.3%", "")),  # a column short
            (no_fit, image_line(object_id="    9   ")),  # one object token, not inline
            (no_fit, image_line(object_id="    x  0")),  # an object number not a number
            ("width is not", IMAGE_ROW.replace("  64    32", "  wide  32")),
            ("x-ppi is not a number", image_line(x_ppi="0.1.8")),
            ("y-ppi is not a number", image_line(y_ppi="-1")),
            (no_size, image_line(size="203")),
            (no_size, image_line(size="1.2G")),
            ("interp is neither", IMAGE_ROW.replace("image  no ", "image  maybe ")),
        ]
        for fragment, row in cases:
            with self.subTest(row=row), self.assertRaises(PopplerError) as caught:
                pdf_tables.parse_pdfimages_list(IMAGE_HEADER + IMAGE_RULE + row)
            self.assertIn(fragment, str(caught.exception))

    def test_text_with_no_table_raises(self) -> None:
        with self.assertRaises(PopplerError):
            pdf_tables.parse_pdfimages_list("page num\n")


if __name__ == "__main__":  # pragma: no cover - the discovery runner is the entry point
    unittest.main()
