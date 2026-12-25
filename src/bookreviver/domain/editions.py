"""The editions of a book: the book set anew in type and bound into one file of a format a reader opens.

An edition is bound from the versions the Typesetting stage made of the pages kept in the book, in book order, one
page of the file for each page, which is empty for a page not set. The book keeps the last edition of each format,
with the versions it was bound from, so it tells when the pages were set again after it and the edition no longer
shows them.
"""

from typing import TYPE_CHECKING

from attrs import field, frozen, validators

from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from datetime import datetime

    from bookreviver.domain.ids import EditionId, PageVersionId

# The name of the file of a page among the files of a book, from the position of the page in the book counted from 1,
# which an export of the layout of a page and the content document of a page in an EPUB both carry
PAGE_NAME: str = 'page-{position:04d}'


class EditionFormat(LabeledStrEnum):
    """A format a book is bound in."""

    PDF = 'pdf', 'PDF, the pages as they were set, with their page labels'
    EPUB = 'epub', 'EPUB 3 with fixed pages, its text selectable, with the page list of the paper book'
    DJVU = 'djvu', 'DjVu, the pages drawn at the resolution of the scans, with their text and page titles'


@frozen(kw_only=True)
class Edition:
    """The last edition of a format the book was bound in.

    :ivar id: Identifier of the edition, which names the directory of its file.
    :ivar format: The format of the file.
    :ivar built_at: When the edition was bound.
    :ivar size_bytes: Size of the file in bytes.
    :ivar versions: The versions of the Typesetting stage the pages of the file were bound from, in book order, with
                    None for an empty page.
    :ivar digest: Digest of the description and the numbering of the book the file was bound with, which tells a change
                  of either since.
    """

    id: EditionId
    format: EditionFormat
    built_at: datetime
    size_bytes: int = field(validator=validators.gt(0))
    versions: tuple[PageVersionId | None, ...] = field(validator=validators.min_len(1))
    digest: str = field(validator=validators.min_len(1))

    @property
    def set_pages(self) -> int:
        """The number of pages of the file bound from a setting, the rest being empty."""
        return sum(version is not None for version in self.versions)


@frozen(kw_only=True)
class EditionStatus:
    """An edition the book keeps, with whether it shows the pages as they are set now.

    :ivar edition: The edition.
    :ivar current: Whether the edition was bound from the versions every page kept in the book is set in now, so a new
                   edition would show the same pages.
    """

    edition: Edition
    current: bool
