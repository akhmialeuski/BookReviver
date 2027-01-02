"""Contract of the PageLabelWriter port, run against the adapter of every output format."""

import re
import subprocess
from typing import TYPE_CHECKING, Any, NamedTuple

import pymupdf
import pytest

from bookreviver.adapters.imaging import DjvuBindingTools, DjvuPageTitles, EpubPageList, PdfLabelWriter
from bookreviver.adapters.imaging.pdf_labels import read_label_rules
from bookreviver.domain.page_label_rules import BookLabeling, LabelStyle, PageLabelRule, PrintedNumber, rule_labels
from tests.harness.images.documents import (
    DJVU_BINDING_TIMEOUT_S,
    PdfPage,
    ScanImage,
    requires_djvu_binding,
    write_pdf,
)
from tests.harness.images.epub import read_navigation, write_epub

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from bookreviver.ports.imaging import PageLabelWriter

pytestmark = pytest.mark.anyio

PAGES: int = 4
SCAN_SIZE_PX: tuple[int, int] = (300, 400)
XHTML: str = 'http://www.w3.org/1999/xhtml'
EPUB_TYPE: str = '{http://www.idpf.org/2007/ops}type'
NAVIGATION_DOCUMENT: str = (
    "<?xml version='1.0' encoding='utf-8'?>\n"
    f'<html xmlns="{XHTML}" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head>'
    '<body><nav epub:type="toc"><ol><li><a href="page-0001.xhtml">Start</a></li></ol></nav></body></html>'
)

PREFACE_AND_TEXT = BookLabeling(
    rules=[
        PageLabelRule(first_index=0, style=LabelStyle.ROMAN_LOWER),
        PageLabelRule(first_index=2, style=LabelStyle.ARABIC),
    ],
    printed=[PrintedNumber(index=0, label='i'), PrintedNumber(index=1, label='ii'), PrintedNumber(index=2, label='1')],
)
LETTERS = BookLabeling(
    rules=[PageLabelRule(first_index=0, style=LabelStyle.ALPHA_LOWER)], printed=[PrintedNumber(index=3, label='d')]
)
UNNUMBERED = BookLabeling()
# A page of a DjVu document as ``djvused -e ls`` lists it, with its title when it has one
DJVU_PAGE_LINE: re.Pattern[str] = re.compile(r'^\s*\d+\s+P\s+\d+\s+\S+(?: T=(.*))?$')


class FormatAdapter(NamedTuple):
    """An adapter of the port with what a test needs to give it a target and to see what it wrote.

    :ivar make: Builds the adapter.
    :ivar target: Makes the file the adapter changes, in a directory.
    :ivar kept: Reads what the adapter kept in the target, as a value that ``expected`` can be compared with.
    :ivar expected: Picks from a numbering the part the format keeps, in the form ``kept`` reads.
    """

    make: Callable[[], PageLabelWriter]
    target: Callable[[Path], Path]
    kept: Callable[[PageLabelWriter, Path], Any]
    expected: Callable[[BookLabeling], Any]


def _pdf_target(directory: Path) -> Path:
    """Write a PDF of four pages.

    :param directory: Directory to write in.
    :type directory: Path
    :returns: Path of the file.
    :rtype: Path
    """
    pages = [PdfPage(images=[ScanImage(mode='L', size_px=SCAN_SIZE_PX, image_format='JPEG')])] * PAGES
    return write_pdf(directory / 'book.pdf', pages=pages)


def _pdf_kept(_writer: PageLabelWriter, target: Path) -> list[PageLabelRule]:
    """Read the page label rules of a PDF.

    :param _writer: The adapter, which the file alone answers for.
    :type _writer: PageLabelWriter
    :param target: The PDF.
    :type target: Path
    :returns: The rules in the file.
    :rtype: list[PageLabelRule]
    """
    with pymupdf.open(target) as document:
        return read_label_rules(document.get_page_labels(), page_count=document.page_count)


def _epub_target(directory: Path) -> Path:
    """Write an EPUB whose navigation document has a table of contents.

    :param directory: Directory to write in.
    :type directory: Path
    :returns: Path of the file.
    :rtype: Path
    """
    return write_epub(directory / 'book.epub', navigation=NAVIGATION_DOCUMENT)


def _epub_kept(_writer: PageLabelWriter, target: Path) -> list[str]:
    """Read the labels of the page list of the navigation document of an EPUB.

    :param _writer: The adapter, which the file alone answers for.
    :type _writer: PageLabelWriter
    :param target: The EPUB.
    :type target: Path
    :returns: The text of every link of the page list, in order, and nothing when there is none.
    :rtype: list[str]
    """
    return [
        link.text or ''
        for nav in read_navigation(target).iter(f'{{{XHTML}}}nav')
        if nav.get(EPUB_TYPE) == 'page-list'
        for link in nav.iter(f'{{{XHTML}}}a')
    ]


def _djvu_tools() -> DjvuBindingTools:
    """Find the tools that bind a book in DjVu on the machine.

    :returns: The tools.
    :rtype: DjvuBindingTools
    """
    tools = DjvuBindingTools.locate(timeout_s=DJVU_BINDING_TIMEOUT_S)
    assert tools is not None
    return tools


def _djvu_target(directory: Path) -> Path:
    """Write a DjVu document of four pages, turned from a PDF of four pages.

    :param directory: Directory to write in.
    :type directory: Path
    :returns: Path of the file.
    :rtype: Path
    """
    target = directory / 'book.djvu'
    _djvu_tools().convert(_pdf_target(directory), target, dpi=72)
    return target


def _djvu_kept(_writer: PageLabelWriter, target: Path) -> list[str]:
    """Read the titles of the pages of a DjVu document.

    :param _writer: The adapter, which the file alone answers for.
    :type _writer: PageLabelWriter
    :param target: The document.
    :type target: Path
    :returns: The title of every page in order, empty for a page titled by its component.
    :rtype: list[str]
    """
    listed = subprocess.run(['djvused', '-u', target, '-e', 'ls'], check=True, capture_output=True, text=True).stdout
    return [found[1] or '' for line in listed.splitlines() if (found := DJVU_PAGE_LINE.match(line))]


FORMAT_ADAPTERS: dict[str, FormatAdapter] = {
    'pdf': FormatAdapter(PdfLabelWriter, _pdf_target, _pdf_kept, lambda labeling: list(labeling.rules)),
    'epub': FormatAdapter(
        EpubPageList, _epub_target, _epub_kept, lambda labeling: [number.label for number in labeling.printed]
    ),
    'djvu': FormatAdapter(
        lambda: DjvuPageTitles(tools=_djvu_tools()),
        _djvu_target,
        _djvu_kept,
        lambda labeling: rule_labels(labeling.rules, PAGES),
    ),
}


@pytest.fixture(
    params=[pytest.param(name, marks=requires_djvu_binding) if name == 'djvu' else name for name in FORMAT_ADAPTERS],
    ids=str,
)
def fx_format(request: pytest.FixtureRequest) -> FormatAdapter:
    """Return each adapter of the PageLabelWriter port in turn.

    :param request: Request of the parametrized fixture, whose ``param`` names the adapter.
    :type request: pytest.FixtureRequest
    :returns: The adapter under test, with the means to try it.
    :rtype: FormatAdapter
    """
    return FORMAT_ADAPTERS[request.param]


class TestWrite:
    """Contract of PageLabelWriter.write()."""

    async def test_what_the_format_keeps_of_the_numbering_can_be_read_back(
        self, fx_format: FormatAdapter, tmp_path: Path
    ) -> None:
        """Verify the target holds the part of the numbering that the format keeps.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        writer, target = fx_format.make(), fx_format.target(tmp_path)

        await writer.write(target, PREFACE_AND_TEXT)

        assert fx_format.kept(writer, target) == fx_format.expected(PREFACE_AND_TEXT)

    async def test_a_second_write_replaces_the_first(self, fx_format: FormatAdapter, tmp_path: Path) -> None:
        """Verify nothing of an earlier numbering is left beside the new one.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        writer, target = fx_format.make(), fx_format.target(tmp_path)
        await writer.write(target, PREFACE_AND_TEXT)

        await writer.write(target, LETTERS)

        assert fx_format.kept(writer, target) == fx_format.expected(LETTERS)

    async def test_a_book_without_numbers_leaves_none_in_the_target(
        self, fx_format: FormatAdapter, tmp_path: Path
    ) -> None:
        """Verify an empty numbering clears what the target held.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        writer, target = fx_format.make(), fx_format.target(tmp_path)
        await writer.write(target, PREFACE_AND_TEXT)

        await writer.write(target, UNNUMBERED)

        assert fx_format.kept(writer, target) == fx_format.expected(UNNUMBERED)
