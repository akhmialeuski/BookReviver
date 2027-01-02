"""Tests for the EPUB a book is bound in: what its package names and what its pictures hold."""

import errno
import io
import json
import zipfile
from typing import TYPE_CHECKING
from unittest.mock import patch

import numpy as np
import pytest
from defusedxml.ElementTree import fromstring
from PIL import Image

from bookreviver.adapters.imaging import EpubBinder
from bookreviver.domain.books import BookDetails, Contributor, ContributorRole
from bookreviver.domain.geometry import Rect
from bookreviver.domain.typesetting import LineAlign, PageSetting, SetLine
from bookreviver.plugins.typesetting.faces import FONTS_DIR
from bookreviver.ports.imaging import BoundPage

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.anyio

DETAILS: BookDetails = BookDetails(title='Pages of the book', languages=('rus',))
# A description the user may type, with a vertical tab in the title and in the name of the author, which XML refuses
TABBED_DETAILS: BookDetails = BookDetails(
    title='Pages\vof the book',
    contributors=(Contributor(name='Ivan\vPetrov', role=ContributorRole.AUTHOR),),
    languages=('rus',),
)
NAVIGATION_PATHS: frozenset[str] = frozenset({'EPUB/nav.xhtml', 'EPUB/toc.ncx'})
PAGE_DOCUMENT: str = 'page-0001.xhtml'
DC: str = 'http://purl.org/dc/elements/1.1/'
NO_SPACE: str = 'No space left on device'
IDENTIFIER: str = 'urn:uuid:3f1c2b8e-5d1a-4c3e-9a7b-2e4d6f8a0b1c'
BOOK_NAME: str = 'book.epub'
PACKAGE_PATH: str = 'EPUB/content.opf'
PICTURE_PATH: str = 'EPUB/images/page-0001-0.png'
OPF: str = 'http://www.idpf.org/2007/opf'
SIZE_PX: tuple[int, int] = (300, 450)
DPI: float = 150.0
LINE: Rect = Rect(left=30, top=40, width=240, height=20)
# A printed frame round the text, which the step keeps as a picture as large as the page
FRAME: Rect = Rect(left=0, top=0, width=SIZE_PX[0], height=SIZE_PX[1])
FAMILY: str = 'Old Standard TT'
FONT_FILE: str = 'OldStandard-Regular.ttf'
PAPER: int = 255
INK: int = 0


def _page(directory: Path) -> BoundPage:
    """Write the files of a page of one line inside a printed frame, the line drawn on its image as the step sets it.

    :param directory: Directory to write in.
    :type directory: Path
    :returns: The page.
    :rtype: BoundPage
    """
    setting = PageSetting(
        width_px=SIZE_PX[0],
        height_px=SIZE_PX[1],
        dpi=DPI,
        family=FAMILY,
        font_file=FONT_FILE,
        body_size=10.0,
        lines=(SetLine(text='Line of the page', box=LINE, size=10.0, align=LineAlign.LEFT, block=0),),
        pictures=(FRAME,),
    )

    samples = np.full((SIZE_PX[1], SIZE_PX[0]), PAPER, dtype=np.uint8)
    samples[[0, -1], :] = INK
    samples[:, [0, -1]] = INK
    samples[45:55, 35:265] = INK
    image = directory / 'page.png'
    Image.fromarray(samples).save(image)

    path = directory / 'setting.json'
    path.write_text(json.dumps(setting.to_data()), encoding='utf-8')

    return BoundPage(image=image, setting=path)


async def _bound(directory: Path, details: BookDetails = DETAILS) -> Path:
    """Bind a book of the one page.

    :param directory: Directory to write in.
    :type directory: Path
    :param details: The description of the book.
    :type details: BookDetails
    :returns: The EPUB.
    :rtype: Path
    """
    target = directory / BOOK_NAME
    await EpubBinder(fonts=FONTS_DIR).bind([_page(directory)], details, IDENTIFIER, target)
    return target


class TestEpubBinder:
    """Tests for EpubBinder."""

    async def test_the_spine_names_a_table_of_contents_the_manifest_lists(self, tmp_path: Path) -> None:
        """Verify the ``toc`` of the spine is an item of the manifest, which EPUBCheck requires of every book.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        target = await _bound(tmp_path)

        with zipfile.ZipFile(target) as book:
            package = fromstring(book.read(PACKAGE_PATH))
        spine = package.find(f'{{{OPF}}}spine')
        assert spine is not None
        assert spine.get('toc') in {item.get('id') for item in package.iter(f'{{{OPF}}}item')}

    async def test_a_picture_holds_no_ink_of_the_lines_set_over_it(self, tmp_path: Path) -> None:
        """Verify the line a picture crosses is painted out of it, since the page places the line over it as text.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        target = await _bound(tmp_path)

        with zipfile.ZipFile(target) as book, Image.open(io.BytesIO(book.read(PICTURE_PATH))) as picture:
            samples = np.asarray(picture.convert('L'))
        left, top, right, bottom = LINE.pixel_bounds(*SIZE_PX)
        assert int(samples[top:bottom, left:right].min()) == PAPER
        assert int(samples[0].max()) == INK

    async def test_a_page_that_cannot_be_written_fails_the_binding(self, tmp_path: Path) -> None:
        """Verify a full disk at a page raises, so the binding deletes the file instead of keeping a book without it.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        write = zipfile.ZipFile.writestr

        def full_at_the_page(
            archive: zipfile.ZipFile,
            name: str | zipfile.ZipInfo,
            data: str | bytes,
            compress_type: int | None = None,
            compresslevel: int | None = None,
        ) -> None:
            arcname = name.filename if isinstance(name, zipfile.ZipInfo) else name
            if arcname.endswith(PAGE_DOCUMENT):
                raise OSError(errno.ENOSPC, NO_SPACE)
            write(archive, name, data, compress_type, compresslevel)

        with (
            patch.object(zipfile.ZipFile, 'writestr', autospec=True, side_effect=full_at_the_page),
            pytest.raises(OSError, match=NO_SPACE),
        ):
            await _bound(tmp_path)

    async def test_a_description_with_characters_xml_refuses_is_bound_whole(self, tmp_path: Path) -> None:
        """Verify the title and the author keep their words with a space for a vertical tab, and the book its navigation.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        target = await _bound(tmp_path, TABBED_DETAILS)

        with zipfile.ZipFile(target) as book:
            names = set(book.namelist())
            package = fromstring(book.read(PACKAGE_PATH))

        assert names >= NAVIGATION_PATHS

        title = package.find(f'.//{{{DC}}}title')
        assert title is not None
        assert title.text == 'Pages of the book'

        creator = package.find(f'.//{{{DC}}}creator')
        assert creator is not None
        assert creator.text == 'Ivan Petrov'
