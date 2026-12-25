"""Fakes of the BookBinder and PageLabelWriter ports, which write the book as JSON a test reads with ``json``.

The binder writes the title, the tag of the first language, the identifier and the text of every line of every page, none for a blank leaf, and the
writer of the numbering adds the numbers the pages print to the same file.
"""

import json
from typing import TYPE_CHECKING, override

import anyio

from bookreviver.domain.languages import language_tag
from bookreviver.domain.typesetting import PageSetting
from bookreviver.ports.imaging import BookBinder, PageLabelWriter

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from bookreviver.domain.books import BookDetails
    from bookreviver.domain.page_label_rules import BookLabeling
    from bookreviver.ports.imaging import BoundPage

TITLE_KEY: str = 'title'
LANGUAGE_KEY: str = 'language'
IDENTIFIER_KEY: str = 'identifier'
PAGES_KEY: str = 'pages'
PRINTED_KEY: str = 'printed'
NO_PAGES: str = 'A book is bound from one page at least.'


class FakeBookBinder(BookBinder):
    """Writes the title, the tag of the first language, the identifier and the text of every line of every page, none for a blank leaf."""

    @override
    async def bind(self, pages: Sequence[BoundPage], details: BookDetails, identifier: str, target: Path) -> None:
        """Write the book as JSON.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param identifier: A name every edition of the book carries.
        :type identifier: str
        :param target: Path of the file to write.
        :type target: Path
        :raises ValueError: If no page is given.
        """
        if not pages:
            raise ValueError(NO_PAGES)
        settings = [
            PageSetting.from_data(json.loads(await anyio.Path(page.setting).read_text(encoding='utf-8')))
            for page in pages
        ]
        book = {
            TITLE_KEY: details.title,
            LANGUAGE_KEY: language_tag(details.languages[0]) if details.languages else '',
            IDENTIFIER_KEY: identifier,
            PAGES_KEY: [
                [] if page.document is None else [line.text for line in setting.lines]
                for page, setting in zip(pages, settings, strict=True)
            ],
        }
        await anyio.Path(target).write_text(json.dumps(book, ensure_ascii=False), encoding='utf-8')


class FakePageLabelWriter(PageLabelWriter):
    """Adds the numbers the pages print, with the position of each page from 0, to the book the fake binder wrote."""

    @override
    async def write(self, target: Path, labeling: BookLabeling) -> None:
        """Replace the numbers the book keeps with the numbers the pages print.

        :param target: The book the fake binder wrote.
        :type target: Path
        :param labeling: The numbering of the pages of the book.
        :type labeling: BookLabeling
        """
        path = anyio.Path(target)
        book = json.loads(await path.read_text(encoding='utf-8'))
        book[PRINTED_KEY] = [[number.index, number.label] for number in labeling.printed]
        await path.write_text(json.dumps(book, ensure_ascii=False), encoding='utf-8')
