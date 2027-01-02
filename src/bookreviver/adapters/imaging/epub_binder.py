"""The book bound as an EPUB 3 of fixed pages from the pages the Typesetting stage set, with EbookLib.

A page of the book is a content document of its own, as large as its paper, which a reading system shows whole, as
the fixed layout of EPUB 3 has it (``rendition:layout`` is ``pre-paginated``). The content document places every line
of the setting in its frame, in the typeface it was set in, which the book embeds, so its text is text a reader
selects, searches and has read aloud. A picture the setting kept is cut from the image of the set page and placed in
its frame, and a blank leaf is an empty page of the paper of its setting. Lengths are in points of the paper, which
the viewport of each page measures in its pixels.

The navigation document lists the first page alone, and the page list of the paper book is written into it afterwards
by ``EpubPageList``, which is why EbookLib writes none.
"""

import json
import re
from io import BytesIO
from typing import TYPE_CHECKING, override
from xml.etree import ElementTree as ET

from anyio import to_thread
from ebooklib import epub
from PIL import Image, ImageDraw

from bookreviver.adapters.imaging.epub_page_list import XHTML_NAMESPACE
from bookreviver.domain.editions import PAGE_NAME
from bookreviver.domain.typesetting import PageSetting
from bookreviver.ports.imaging import NO_PAGES, BookBinder

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from bookreviver.domain.books import BookDetails
    from bookreviver.domain.typesetting import SetLine
    from bookreviver.ports.imaging import BoundPage

PAGE_FILE: str = f'{PAGE_NAME}.xhtml'
PICTURE_FILE: str = 'images/' + PAGE_NAME + '-{index}.png'
FONT_FILE: str = 'fonts/{name}'
STYLE_FILE: str = 'book.css'
FONT_MEDIA_TYPE: str = 'font/ttf'
PNG_MEDIA_TYPE: str = 'image/png'
CSS_MEDIA_TYPE: str = 'text/css'
# The colour the frames of the set lines are painted with before a picture is cut from the image of the page
PAPER: str = 'white'
# The language of a book that names none, the code of an undetermined language
UNDETERMINED_LANGUAGE: str = 'und'
# The rendition of every page, whole and as large as its paper, and how a reading system may pair them into spreads
RENDITION_VOCABULARY: tuple[str, str] = ('rendition:layout', 'pre-paginated')
SPREAD_VOCABULARY: tuple[str, str] = ('rendition:spread', 'auto')
# The writer leaves out the page list, the guide of EPUB 2 and the landmarks, which a book of image pages has none of,
# and raises what fails in the writing, which EbookLib otherwise swallows, leaving a file that lacks pages
WRITER_OPTIONS: dict[str, bool] = {
    'epub3_pages': False,
    'epub2_guide': False,
    'epub3_landmark': False,
    'raise_exceptions': True,
}
# The characters XML 1.0 refuses, which the description of a book may hold and which are written as a space
NOT_XML: re.Pattern[str] = re.compile(r'[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]')
XML_SPACE: str = ' '
# Lengths of CSS are written to a hundredth of a point
LENGTH_DIGITS: int = 2
FONT_FACE: str = "@font-face {{ font-family: '{family}'; src: url('{file}'); }}\n"
STYLE: str = (
    'html, body { margin: 0; padding: 0; }\n'
    '.page { position: relative; overflow: hidden; background: #fff; }\n'
    '.line, .picture { position: absolute; margin: 0; white-space: nowrap; }\n'
    '.justify { text-align: justify; text-align-last: justify; }\n'
    '.left { text-align: left; }\n'
    '.centre { text-align: center; }\n'
)
VIEWPORT: str = 'width={width}, height={height}'
BOX_STYLE: str = 'left: {left}px; top: {top}px; width: {width}px; height: {height}px;'
LINE_STYLE: str = "font-family: '{family}'; font-size: {size}px; line-height: {height}px;"


def _xml_text(text: str) -> str:
    """Write a text of the description of the book with a space for every character XML 1.0 refuses.

    :param text: The text, such as the title or an author.
    :type text: str
    :returns: The text XML holds.
    :rtype: str
    """
    return NOT_XML.sub(XML_SPACE, text)


def _px(points: float) -> str:
    """Write a length in points as the pixels of the viewport of a page, which are its points.

    :param points: The length in points.
    :type points: float
    :returns: The number, to ``LENGTH_DIGITS`` places.
    :rtype: str
    """
    return f'{round(points, LENGTH_DIGITS):g}'


class EpubBinder(BookBinder):
    """Binds the pages set in type into an EPUB 3 of fixed pages.

    :ivar fonts: Directory of the files of the typefaces the pages name.
    """

    def __init__(self, *, fonts: Path) -> None:
        """Read the typefaces of the pages from a directory.

        :param fonts: Directory of the files of the typefaces the pages name.
        :type fonts: Path
        """
        self.fonts = fonts

    @override
    async def bind(self, pages: Sequence[BoundPage], details: BookDetails, identifier: str, target: Path) -> None:
        """Write the EPUB with one content document for each page, in their order, and describe the book in it.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param identifier: A name every edition of the book carries, its unique identifier.
        :type identifier: str
        :param target: Path of the file to write.
        :type target: Path
        :raises ValueError: If no page is given.
        """
        if not pages:
            raise ValueError(NO_PAGES)
        await to_thread.run_sync(self._bind, pages, details, identifier, target)

    def _bind(self, pages: Sequence[BoundPage], details: BookDetails, identifier: str, target: Path) -> None:
        """Write the file, which blocks, so the caller runs it in a worker thread.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param identifier: A name every edition of the book carries.
        :type identifier: str
        :param target: Path of the file to write.
        :type target: Path
        """
        title = _xml_text(details.title)

        book = epub.EpubBook()
        book.set_identifier(identifier)
        book.set_title(title)
        book.set_language(details.language_tag or UNDETERMINED_LANGUAGE)

        for author in details.authors:
            book.add_author(_xml_text(author))
        for name, value in (RENDITION_VOCABULARY, SPREAD_VOCABULARY):
            book.add_metadata(None, 'meta', value, {'property': name})

        style = epub.EpubItem(file_name=STYLE_FILE, media_type=CSS_MEDIA_TYPE)
        book.add_item(style)
        families: dict[str, str] = {}
        documents = []

        for position, page in enumerate(pages, 1):
            setting = PageSetting.from_data(json.loads(page.setting.read_text(encoding='utf-8')))
            if setting.family not in families:
                font = FONT_FILE.format(name=setting.font_file)
                content = (self.fonts / setting.font_file).read_bytes()
                book.add_item(epub.EpubItem(file_name=font, media_type=FONT_MEDIA_TYPE, content=content))
                families[setting.family] = font
            document = self._page(book, position, page, setting)
            document.add_item(style)
            book.add_item(document)
            documents.append(document)

        style.content = ''.join(FONT_FACE.format(family=family, file=file) for family, file in families.items()) + STYLE

        book.toc = [epub.Link(documents[0].file_name, title, documents[0].id)]
        # EbookLib names the NCX in the spine whether the book has one or not
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = documents
        epub.write_epub(target, book, WRITER_OPTIONS)

    @staticmethod
    def _page(book: epub.EpubBook, position: int, page: BoundPage, setting: PageSetting) -> epub.EpubHtml:
        """Build the content document of a page and add the pictures it shows to the book.

        :param book: The book being written.
        :type book: epub.EpubBook
        :param position: The position of the page in the book, from 1.
        :type position: int
        :param page: The files of the page.
        :type page: BoundPage
        :param setting: The setting of the page.
        :type setting: PageSetting
        :returns: The content document.
        :rtype: epub.EpubHtml
        """
        width, height = setting.size_in_points
        body = ET.Element('div', {'class': 'page', 'style': EpubBinder._box(0, 0, width, height)})
        if page.image is not None:
            EpubBinder._pictures(book, position, body, page.image, setting)
            for line in setting.lines:
                EpubBinder._line(body, line, setting)

        name = PAGE_NAME.format(position=position)
        document = epub.EpubHtml(title=name, file_name=PAGE_FILE.format(position=position), uid=name)
        document.add_meta(name='viewport', content=VIEWPORT.format(width=round(width), height=round(height)))

        html = ET.Element('html', {'xmlns': XHTML_NAMESPACE})
        ET.SubElement(html, 'body').append(body)
        document.content = ET.tostring(html, encoding='unicode')

        return document

    @staticmethod
    def _pictures(book: epub.EpubBook, position: int, body: ET.Element, page_image: Path, setting: PageSetting) -> None:
        """Cut the pictures the setting kept from the image of the set page, add them to the book and place them.

        The image shows the set lines, which the page places over the pictures as text, so their frames are painted
        white before a picture is cut, as the step paints the lines out of the pictures it cuts.

        :param book: The book being written.
        :type book: epub.EpubBook
        :param position: The position of the page in the book, from 1.
        :type position: int
        :param body: The element of the page.
        :type body: ET.Element
        :param page_image: The set page as an image.
        :type page_image: Path
        :param setting: The setting of the page.
        :type setting: PageSetting
        """
        with Image.open(page_image) as image:
            draw = ImageDraw.Draw(image)
            for line in setting.lines:
                left, top, right, bottom = line.box.pixel_bounds(setting.width_px, setting.height_px)
                draw.rectangle((left, top, right - 1, bottom - 1), fill=PAPER)

            for index, picture in enumerate(setting.pictures):
                name = PICTURE_FILE.format(position=position, index=index)
                bounds = picture.pixel_bounds(setting.width_px, setting.height_px)

                cut = BytesIO()
                image.crop(bounds).save(cut, format='PNG')
                book.add_item(epub.EpubItem(file_name=name, media_type=PNG_MEDIA_TYPE, content=cut.getvalue()))

                box = picture.scaled(setting.points_per_pixel)
                style = EpubBinder._box(box.left, box.top, box.width, box.height)
                ET.SubElement(body, 'img', {'class': 'picture', 'src': name, 'alt': '', 'style': style})

    @staticmethod
    def _line(body: ET.Element, line: SetLine, setting: PageSetting) -> None:
        """Place a line of the setting in its frame on the page.

        :param body: The element of the page.
        :type body: ET.Element
        :param line: The line.
        :type line: SetLine
        :param setting: The setting of the page, which names the typeface.
        :type setting: PageSetting
        """
        box = line.box.scaled(setting.points_per_pixel)
        style = EpubBinder._box(box.left, box.top, box.width, box.height) + LINE_STYLE.format(
            family=setting.family, size=_px(line.size), height=_px(box.height)
        )
        element = ET.SubElement(body, 'p', {'class': f'line {line.align.value}', 'style': style})
        element.text = line.text

    @staticmethod
    def _box(left: float, top: float, width: float, height: float) -> str:
        """Write the frame of an element of a page as its style.

        :param left: Left edge in points.
        :type left: float
        :param top: Top edge in points.
        :type top: float
        :param width: Width in points.
        :type width: float
        :param height: Height in points.
        :type height: float
        :returns: The style.
        :rtype: str
        """
        return BOX_STYLE.format(left=_px(left), top=_px(top), width=_px(width), height=_px(height))
