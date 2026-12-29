"""Contract of the BookBinder port, run against its fake and the adapter of every format a book is bound in."""

import json
import re
import subprocess
import zipfile
from typing import TYPE_CHECKING, NamedTuple

import pymupdf
import pytest
from defusedxml.ElementTree import fromstring
from PIL import Image

from bookreviver.adapters.imaging import DjvuBinder, DjvuBindingTools, EpubBinder, PdfBinder
from bookreviver.domain.books import BookDetails, Contributor, ContributorRole
from bookreviver.domain.editions import EditionFormat
from bookreviver.domain.geometry import Rect
from bookreviver.domain.typesetting import POINTS_PER_INCH, LineAlign, PageSetting, SetLine
from bookreviver.plugins.typesetting.faces import FONTS_DIR
from bookreviver.ports.imaging import BoundPage
from tests.harness.fakes.binding import IDENTIFIER_KEY, LANGUAGE_KEY, PAGES_KEY, TITLE_KEY, FakeBookBinder
from tests.harness.images.documents import DJVU_BINDING_TIMEOUT_S, requires_djvu_binding

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from bookreviver.ports.imaging import BookBinder

pytestmark = pytest.mark.anyio

DETAILS: BookDetails = BookDetails(
    title='Pages of the book',
    contributors=(Contributor(name='A. Author', role=ContributorRole.AUTHOR),),
    languages=('eng',),
)
IDENTIFIER: str = 'urn:uuid:3f1c2b8e-5d1a-4c3e-9a7b-2e4d6f8a0b1c'
# Each page sets one line, so the order of the pages shows in the order of their text
TEXTS: tuple[str, ...] = ('First page', 'Second page', 'Third page')
SIZE_PX: tuple[int, int] = (300, 450)
DPI: float = 150.0
LINE: Rect = Rect(left=30, top=40, width=240, height=20)
FAMILY: str = 'Old Standard TT'
FONT_FILE: str = 'OldStandard-Regular.ttf'
XHTML: str = 'http://www.w3.org/1999/xhtml'
OPF: str = 'http://www.idpf.org/2007/opf'
DUBLIN_CORE: str = 'http://purl.org/dc/elements/1.1/'
# The tag of language of English, which the ISO 639-3 code ``eng`` of the description is written as
LANGUAGE_TAG: str = 'en'
# A field of the metadata of a DjVu document as ``djvused -e print-meta`` prints it, its name and its string
DJVU_META_LINE: re.Pattern[str] = re.compile(r'^(\w+)\t"(.*)"$')


def _pages(directory: Path) -> list[BoundPage]:
    """Write the files of three pages, each of one line.

    :param directory: Directory to write in.
    :type directory: Path
    :returns: The pages in book order.
    :rtype: list[BoundPage]
    """
    pages = []
    points = POINTS_PER_INCH / DPI

    for index, text in enumerate(TEXTS):
        setting = PageSetting(
            width_px=SIZE_PX[0],
            height_px=SIZE_PX[1],
            dpi=DPI,
            family=FAMILY,
            font_file=FONT_FILE,
            body_size=10.0,
            lines=(SetLine(text=text, box=LINE, size=10.0, align=LineAlign.LEFT, block=0),),
        )

        image = directory / f'page-{index}.png'
        Image.new('L', SIZE_PX, 255).save(image)

        document = directory / f'page-{index}.pdf'
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=SIZE_PX[0] * points, height=SIZE_PX[1] * points)
            page.insert_text((LINE.left * points, (LINE.top + LINE.height) * points), text)
            pdf.save(document)

        path = directory / f'setting-{index}.json'
        path.write_text(json.dumps(setting.to_data()), encoding='utf-8')
        pages.append(BoundPage(image=image, document=document, setting=path))

    return pages


def _pdf_read(target: Path) -> tuple[str, list[str]]:
    """Read the title of a PDF and the text of each of its pages.

    :param target: The PDF.
    :type target: Path
    :returns: The title and the text of every page, in order.
    :rtype: tuple[str, list[str]]
    """
    with pymupdf.open(target) as document:
        return str(document.metadata['title']), [page.get_text().strip() for page in document]


def _epub_read(target: Path) -> tuple[str, list[str]]:
    """Read the title of an EPUB and the text of the content document of each page, in the order of its spine.

    :param target: The EPUB.
    :type target: Path
    :returns: The title and the text of every page, in order.
    :rtype: tuple[str, list[str]]
    """
    with zipfile.ZipFile(target) as book:
        package = fromstring(book.read('EPUB/content.opf'))
        hrefs = {item.get('id'): item.get('href') for item in package.iter(f'{{{OPF}}}item')}
        spine = [hrefs[ref.get('idref')] for ref in package.iter(f'{{{OPF}}}itemref')]
        texts: list[str] = [
            ''.join(fromstring(book.read(f'EPUB/{href}')).find(f'{{{XHTML}}}body').itertext()).strip() for href in spine
        ]
        title = package.find(f'.//{{{DUBLIN_CORE}}}title')
        return '' if title is None else str(title.text), texts


def _fake_read(target: Path) -> tuple[str, list[str]]:
    """Read the title and the lines of each page the fake wrote.

    :param target: The JSON of the fake.
    :type target: Path
    :returns: The title and the text of every page, in order.
    :rtype: tuple[str, list[str]]
    """
    book = json.loads(target.read_text(encoding='utf-8'))
    assert book[IDENTIFIER_KEY] == IDENTIFIER
    return str(book[TITLE_KEY]), [' '.join(str(line) for line in lines) for lines in book[PAGES_KEY]]


def _pdf_language(target: Path) -> str:
    """Read the language a PDF names in its catalogue.

    :param target: The PDF.
    :type target: Path
    :returns: The tag of the language.
    :rtype: str
    """
    with pymupdf.open(target) as document:
        return str(document.language)


def _epub_language(target: Path) -> str:
    """Read the language the package document of an EPUB names.

    :param target: The EPUB.
    :type target: Path
    :returns: The tag of the language.
    :rtype: str
    """
    with zipfile.ZipFile(target) as book:
        language = fromstring(book.read('EPUB/content.opf')).find(f'.//{{{DUBLIN_CORE}}}language')
        return '' if language is None else str(language.text)


def _fake_language(target: Path) -> str:
    """Read the language the fake wrote.

    :param target: The JSON of the fake.
    :type target: Path
    :returns: The tag of the language.
    :rtype: str
    """
    return str(json.loads(target.read_text(encoding='utf-8'))[LANGUAGE_KEY])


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


def _djvu_meta(target: Path) -> dict[str, str]:
    """Read the metadata of a DjVu document.

    :param target: The document.
    :type target: Path
    :returns: The value of every field by its name.
    :rtype: dict[str, str]
    """
    return {
        found[1]: found[2]
        for line in _djvused(target, 'print-meta').splitlines()
        if (found := DJVU_META_LINE.match(line))
    }


def _djvu_read(target: Path) -> tuple[str, list[str]]:
    """Read the title of a DjVu document and the hidden text of each of its pages.

    :param target: The document.
    :type target: Path
    :returns: The title and the text of every page, in order.
    :rtype: tuple[str, list[str]]
    """
    pages = int(_djvused(target, 'n'))
    texts = [_djvused(target, f'select {number}; print-pure-txt').strip() for number in range(1, pages + 1)]
    return _djvu_meta(target).get('title', ''), texts


def _djvu_language(target: Path) -> str:
    """Read the language the metadata of a DjVu document names.

    :param target: The document.
    :type target: Path
    :returns: The tag of the language.
    :rtype: str
    """
    return _djvu_meta(target).get('language', '')


def _djvu_binder() -> BookBinder:
    """Build the DjVu binder with the tools of the machine.

    :returns: The binder.
    :rtype: BookBinder
    """
    tools = DjvuBindingTools.locate(timeout_s=DJVU_BINDING_TIMEOUT_S)
    assert tools is not None
    return DjvuBinder(tools=tools)


class FormatAdapter(NamedTuple):
    """An adapter of the port and the means to read its file back.

    :ivar make: Builds the adapter.
    :ivar read: Reads the title and the text of every page of the file.
    :ivar language: Reads the language the file names.
    """

    make: Callable[[], BookBinder]
    read: Callable[[Path], tuple[str, list[str]]]
    language: Callable[[Path], str]


FORMAT_ADAPTERS: dict[str, FormatAdapter] = {
    EditionFormat.PDF: FormatAdapter(PdfBinder, _pdf_read, _pdf_language),
    EditionFormat.EPUB: FormatAdapter(lambda: EpubBinder(fonts=FONTS_DIR), _epub_read, _epub_language),
    EditionFormat.DJVU: FormatAdapter(_djvu_binder, _djvu_read, _djvu_language),
    'fake': FormatAdapter(FakeBookBinder, _fake_read, _fake_language),
}


@pytest.fixture(
    params=[
        pytest.param(name, marks=requires_djvu_binding) if name == EditionFormat.DJVU else name
        for name in FORMAT_ADAPTERS
    ],
    ids=str,
)
def fx_format(request: pytest.FixtureRequest) -> FormatAdapter:
    """Return the fake and each adapter of the BookBinder port in turn.

    :param request: Request of the parametrized fixture, whose ``param`` names the adapter.
    :type request: pytest.FixtureRequest
    :returns: The adapter under test, with the means to read its file.
    :rtype: FormatAdapter
    """
    return FORMAT_ADAPTERS[request.param]


class TestBind:
    """Contract of BookBinder.bind()."""

    async def test_the_book_has_a_page_for_each_page_in_their_order(
        self, fx_format: FormatAdapter, tmp_path: Path
    ) -> None:
        """Verify the file holds the text of every page in book order, and the title of the book.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        target = tmp_path / 'book'

        await fx_format.make().bind(_pages(tmp_path), DETAILS, IDENTIFIER, target)

        assert fx_format.read(target) == (DETAILS.title, list(TEXTS))

    async def test_the_language_is_named_by_its_shortest_code(self, fx_format: FormatAdapter, tmp_path: Path) -> None:
        """Verify the file names the first language of the book by its two letters, as tags of language write it.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        target = tmp_path / 'book'

        await fx_format.make().bind(_pages(tmp_path), DETAILS, IDENTIFIER, target)

        assert fx_format.language(target) == LANGUAGE_TAG

    async def test_a_blank_leaf_is_an_empty_page(self, fx_format: FormatAdapter, tmp_path: Path) -> None:
        """Verify a page given without its own files is bound as a page without text, in its place.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        first, second, third = _pages(tmp_path)
        target = tmp_path / 'book'

        await fx_format.make().bind([first, BoundPage(setting=second.setting), third], DETAILS, IDENTIFIER, target)

        assert fx_format.read(target) == (DETAILS.title, [TEXTS[0], '', TEXTS[2]])

    async def test_a_book_of_no_page_is_refused(self, fx_format: FormatAdapter, tmp_path: Path) -> None:
        """Verify a binder refuses to write a book without pages.

        :param fx_format: The adapter under test.
        :type fx_format: FormatAdapter
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        with pytest.raises(ValueError, match='one page'):
            await fx_format.make().bind([], DETAILS, IDENTIFIER, tmp_path / 'book')
