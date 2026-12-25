"""The book bound as one PDF from the pages the Typesetting stage set, each a PDF of one page, with PyMuPDF.

Each page keeps the text Typst set, with the subset of its font, and the pictures cut from the page. ``insert_pdf``
copies the pages one after another, a blank leaf is an empty page of the paper of its setting, and the file is saved
with its unused objects collected and its streams compressed. The document information names the title, the authors
and the subject of the book, and the catalogue its first language, which a reader of the screen speaks the text in. A
PDF has no field for the identifier of a book, and its trailer names the file by an identifier of its own, so the
identifier is not written.
"""

import enum
import json
from typing import TYPE_CHECKING, override

import pymupdf
from anyio import to_thread

from bookreviver.domain.books import ContributorRole
from bookreviver.domain.languages import language_tag
from bookreviver.domain.typesetting import PageSetting
from bookreviver.ports.imaging import BookBinder

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from bookreviver.domain.books import BookDetails
    from bookreviver.ports.imaging import BoundPage

NO_PAGES: str = 'A book is bound from one page at least.'
AUTHOR_SEPARATOR: str = ', '
# The application named as the creator of the file
CREATOR: str = 'BookReviver'
# Every object no page reaches is dropped and duplicates merged, the highest level PyMuPDF has
GARBAGE_LEVEL: int = 4


class PdfMetadata(enum.StrEnum):
    """Keys of the document information PyMuPDF writes with ``set_metadata``."""

    TITLE = 'title'
    AUTHOR = 'author'
    SUBJECT = 'subject'
    CREATOR = 'creator'


class PdfBinder(BookBinder):
    """Binds the pages set in type into one PDF."""

    @override
    async def bind(self, pages: Sequence[BoundPage], details: BookDetails, identifier: str, target: Path) -> None:
        """Copy the PDF of every page into one file, in their order, and describe the book in it.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param identifier: A name every edition of the book carries, which a PDF has no field for.
        :type identifier: str
        :param target: Path of the file to write.
        :type target: Path
        :raises ValueError: If no page is given.
        """
        if not pages:
            raise ValueError(NO_PAGES)
        del identifier
        await to_thread.run_sync(self.write, pages, details, target)

    @staticmethod
    def write(pages: Sequence[BoundPage], details: BookDetails, target: Path) -> None:
        """Write the file, which blocks, so the caller runs it in a worker thread.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param target: Path of the file to write.
        :type target: Path
        """
        authors = [person.name for person in details.contributors if person.role is ContributorRole.AUTHOR]
        with pymupdf.open() as book:
            for page in pages:
                if page.document is None:
                    width, height = PageSetting.from_data(
                        json.loads(page.setting.read_text(encoding='utf-8'))
                    ).size_in_points
                    book.new_page(width=width, height=height)
                    continue
                with pymupdf.open(page.document) as document:
                    book.insert_pdf(document)
            book.set_metadata(
                {
                    PdfMetadata.TITLE: details.title,
                    PdfMetadata.AUTHOR: AUTHOR_SEPARATOR.join(authors),
                    PdfMetadata.SUBJECT: details.subtitle,
                    PdfMetadata.CREATOR: CREATOR,
                }
            )
            if details.languages:
                book.set_language(language_tag(details.languages[0]))
            book.save(target, garbage=GARBAGE_LEVEL, deflate=True)
