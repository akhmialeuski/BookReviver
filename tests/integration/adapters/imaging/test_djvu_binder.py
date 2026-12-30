"""Tests for DjvuBinder with pdf2djvu and DjVuLibre: the resolution a book is drawn at and the strings of its metadata."""

import json
import subprocess
from typing import TYPE_CHECKING

import pymupdf
import pytest

from bookreviver.adapters.imaging import DjvuBinder, DjvuBindingTools
from bookreviver.adapters.imaging.djvu_binder import MIN_DPI
from bookreviver.domain.books import BookDetails
from bookreviver.domain.typesetting import POINTS_PER_INCH, PageSetting
from bookreviver.ports.imaging import BoundPage
from tests.harness.images.documents import DJVU_BINDING_TIMEOUT_S, requires_djvu_binding

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [pytest.mark.anyio, requires_djvu_binding]

SIZE_PX: tuple[int, int] = (100, 150)
# A scan read at a resolution below the lowest pdf2djvu draws at
LOW_DPI: float = 50.0
IDENTIFIER: str = 'urn:bookreviver:book'
# A title with a quote, a backslash and a control character, which a string of djvused writes as escapes
TITLE: str = 'A "title"\\ with\x01a mark'
# The longest argument Linux gives a program, which a script of the titles of a book of thousands of pages passes
LONGEST_ARGUMENT: int = 128 * 1024


def _page(directory: Path, dpi: float) -> BoundPage:
    """Write the files of one page set from a scan of a resolution.

    :param directory: Directory to write in.
    :type directory: Path
    :param dpi: The resolution of the scan.
    :type dpi: float
    :returns: The page.
    :rtype: BoundPage
    """
    setting = PageSetting(
        width_px=SIZE_PX[0],
        height_px=SIZE_PX[1],
        dpi=dpi,
        family='Old Standard TT',
        font_file='OldStandard-Regular.ttf',
        body_size=10.0,
        lines=(),
    )

    path = directory / 'setting.json'
    path.write_text(json.dumps(setting.to_data()), encoding='utf-8')

    document = directory / 'page.pdf'
    with pymupdf.open() as pdf:
        pdf.new_page(width=SIZE_PX[0] * POINTS_PER_INCH / dpi, height=SIZE_PX[1] * POINTS_PER_INCH / dpi)
        pdf.save(document)

    return BoundPage(setting=path, image=None, document=document)


def _djvused(target: Path, script: str) -> str:
    """Run a script of ``djvused`` on a DjVu document in UTF-8.

    :param target: The document.
    :type target: Path
    :param script: The commands.
    :type script: str
    :returns: What the script printed.
    :rtype: str
    """
    return subprocess.run(['djvused', '-u', target, '-e', script], check=True, capture_output=True, text=True).stdout


def _dumped(target: Path) -> str:
    """Print the chunks of a DjVu document, with the size and resolution of every page.

    :param target: The document.
    :type target: Path
    :returns: What ``djvudump`` printed.
    :rtype: str
    """
    return subprocess.run(['djvudump', target], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def fx_binder() -> DjvuBinder:
    """Build the binder with the tools of the machine.

    :returns: The binder.
    :rtype: DjvuBinder
    """
    tools = DjvuBindingTools.locate(timeout_s=DJVU_BINDING_TIMEOUT_S)
    assert tools is not None
    return DjvuBinder(tools=tools)


class TestDjvuBinder:
    """Tests for DjvuBinder.bind."""

    async def test_a_scan_below_the_lowest_resolution_is_drawn_at_it(
        self, fx_binder: DjvuBinder, tmp_path: Path
    ) -> None:
        """Bind a page set from a scan below the resolution pdf2djvu draws at, at the lowest it draws.

        :param fx_binder: The binder.
        :type fx_binder: DjvuBinder
        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        target = tmp_path / 'book.djvu'

        await fx_binder.bind([_page(tmp_path, LOW_DPI)], BookDetails(title='Book'), IDENTIFIER, target)

        assert f'{MIN_DPI} dpi' in _dumped(target)

    async def test_a_title_with_quotes_and_control_characters_is_kept_as_it_is(
        self, fx_binder: DjvuBinder, tmp_path: Path
    ) -> None:
        """Keep a title with a quote, a backslash and a control character, written as escapes in the script of djvused.

        :param fx_binder: The binder.
        :type fx_binder: DjvuBinder
        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        target = tmp_path / 'book.djvu'

        await fx_binder.bind([_page(tmp_path, float(MIN_DPI))], BookDetails(title=TITLE), IDENTIFIER, target)

        printed = _djvused(target, 'print-meta')
        assert 'title\t"A \\"title\\"\\\\ with\\001a mark"' in printed

    async def test_a_script_longer_than_one_argument_is_run(self, fx_binder: DjvuBinder, tmp_path: Path) -> None:
        """Keep a title longer than one argument may be, as the script of the titles of a long book is.

        :param fx_binder: The binder.
        :type fx_binder: DjvuBinder
        :param tmp_path: Directory of the test.
        :type tmp_path: Path
        """
        target = tmp_path / 'book.djvu'
        title = 'T' * LONGEST_ARGUMENT

        await fx_binder.bind([_page(tmp_path, float(MIN_DPI))], BookDetails(title=title), IDENTIFIER, target)

        assert f'title\t"{title}"' in _djvused(target, 'print-meta')
