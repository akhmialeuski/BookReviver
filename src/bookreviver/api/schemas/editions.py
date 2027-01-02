"""Schemas of the editions of a book, the pages the Typesetting stage set bound into one file of a format."""

from datetime import datetime
from typing import TYPE_CHECKING, Self

from pydantic import Field

from bookreviver.api.schemas.base import RequestModel, ResponseModel
from bookreviver.domain.editions import EditionFormat

if TYPE_CHECKING:
    from bookreviver.domain.editions import EditionStatus


class EditionForm(RequestModel):
    """The edition to bind.

    :ivar format: The format of the file.
    """

    format: EditionFormat = Field(description='The format of the file to bind')


class EditionSchema(ResponseModel):
    """The last edition of a format the book was bound in.

    :ivar format: The format of the file.
    :ivar built_at: When the edition was bound.
    :ivar size_bytes: Size of the file in bytes.
    :ivar pages: The number of pages of the file.
    :ivar set_pages: The number of pages of the file bound from their setting, the others being empty, not set yet.
    :ivar current: Whether the edition shows the book as it is now; false once a page was set, set again or left out,
                   or the description or the numbering of the book changed.
    """

    format: EditionFormat
    built_at: datetime
    size_bytes: int
    pages: int
    set_pages: int
    current: bool

    @classmethod
    def of(cls, status: EditionStatus) -> Self:
        """Build the schema of an edition and its state.

        :param status: The edition with whether it shows the pages as set now.
        :type status: EditionStatus
        :returns: The schema.
        :rtype: Self
        """
        edition = status.edition
        return cls(
            format=edition.format,
            built_at=edition.built_at,
            size_bytes=edition.size_bytes,
            pages=len(edition.versions),
            set_pages=edition.set_pages,
            current=status.current,
        )
