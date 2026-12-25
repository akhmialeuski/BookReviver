"""Tests for the page labels of a PDF file: the rules read back from it, and the rules of a book written into it."""

from typing import TYPE_CHECKING, Any

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.adapters.imaging.pdf_labels import PdfLabelWriter
from bookreviver.adapters.ordering.fractional import FractionalOrderKeys
from bookreviver.domain.page_label_rules import BookLabeling, LabelStyle, PageLabelRule
from bookreviver.domain.pages import PageKind
from bookreviver.domain.pagination import Pagination
from bookreviver.domain.sources import SourceKind
from tests.harness.builders.domain import make_page, make_section
from tests.harness.images.documents import (
    ROMAN_THEN_ARABIC_RULES,
    PdfPage,
    ScanImage,
    add_page_labels,
    write_pdf,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from bookreviver.ports.imaging import SourceInspector

pytestmark = pytest.mark.anyio

JPEG: str = 'JPEG'
PDF_NAME: str = 'book.pdf'
SCAN_SIZE_PX: tuple[int, int] = (300, 400)
BOOK_PAGES: int = 5
HAND_WRITTEN: str = '12a'


def _pdf(directory: Path, rules: Sequence[Mapping[str, Any]] = ()) -> Path:
    """Write a PDF of five scan pages, with the given page label rules when there are any.

    :param directory: Directory to write the file in.
    :type directory: Path
    :param rules: Rules in the form of ``Document.set_page_labels``.
    :type rules: Sequence[Mapping[str, Any]]
    :returns: Path of the file.
    :rtype: Path
    """
    pages = [PdfPage(images=[ScanImage(mode='L', size_px=SCAN_SIZE_PX, image_format=JPEG)])] * BOOK_PAGES
    path = write_pdf(directory / PDF_NAME, pages=pages)
    return add_page_labels(path, rules=rules) if rules else path


class TestPdfLabelWriter:
    """Tests for PdfLabelWriter."""

    async def test_the_rules_written_are_the_rules_read_back(
        self, fx_inspector: SourceInspector, tmp_path: Path
    ) -> None:
        """Verify rules in every style, with a prefix and a first number, survive a write and an inspection.

        :param fx_inspector: Source inspector built by the application's imaging provider.
        :type fx_inspector: SourceInspector
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        path = _pdf(tmp_path)
        rules = [
            PageLabelRule(first_index=0, style=LabelStyle.ROMAN_LOWER),
            PageLabelRule(first_index=2, style=LabelStyle.ARABIC, start=5),
            PageLabelRule(first_index=3, style=LabelStyle.ALPHA_UPPER, prefix='Plate '),
            PageLabelRule(first_index=4, style=LabelStyle.NONE, prefix=HAND_WRITTEN),
        ]

        await PdfLabelWriter().write(path, BookLabeling(rules=rules))
        analysis = await fx_inspector.inspect(SourceKind.PDF, [path])

        expect(list(analysis.label_rules) == rules)
        expect(list(analysis.scan_labels) == ['i', 'ii', '5', 'Plate A', HAND_WRITTEN])
        assert_expectations()

    async def test_a_second_write_replaces_the_rules_of_the_first(
        self, fx_inspector: SourceInspector, tmp_path: Path
    ) -> None:
        """Verify the rules a file had are not kept beside the new ones.

        :param fx_inspector: Source inspector built by the application's imaging provider.
        :type fx_inspector: SourceInspector
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        path = _pdf(tmp_path, ROMAN_THEN_ARABIC_RULES)
        replacement = [PageLabelRule(first_index=0, style=LabelStyle.ALPHA_LOWER)]

        await PdfLabelWriter().write(path, BookLabeling(rules=replacement))
        analysis = await fx_inspector.inspect(SourceKind.PDF, [path])

        assert list(analysis.label_rules) == replacement

    async def test_a_rule_past_the_last_page_is_refused(self, tmp_path: Path) -> None:
        """Verify the numbering of a longer book is not written into a shorter file.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        path = _pdf(tmp_path)
        rules = [PageLabelRule(first_index=BOOK_PAGES, style=LabelStyle.ARABIC)]

        with pytest.raises(ValueError, match='no rule starts'):
            await PdfLabelWriter().write(path, BookLabeling(rules=rules))

    async def test_the_sections_of_a_book_survive_a_trip_through_a_pdf(
        self, fx_inspector: SourceInspector, tmp_path: Path
    ) -> None:
        """Verify the labels of a paginated book, with an exception in it, are the labels read from the file it is written to.

        :param fx_inspector: Source inspector built by the application's imaging provider.
        :type fx_inspector: SourceInspector
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        keys = FractionalOrderKeys().spread(lower=None, upper=None, count=BOOK_PAGES)
        pages = [make_page(order_key=key, kind=PageKind.TEXT) for key in keys]
        pages[3] = evolve(pages[3], manual_label=HAND_WRITTEN)
        sections = [make_section(page=pages[0], style=LabelStyle.ROMAN_LOWER), make_section(page=pages[2])]
        pagination = Pagination(sections, pages)
        path = _pdf(tmp_path)

        await PdfLabelWriter().write(path, pagination.labeling())
        analysis = await fx_inspector.inspect(SourceKind.PDF, [path])

        labels = pagination.labels()
        assert list(analysis.scan_labels) == [labels[page.id] for page in pages]
