"""The layout of one page as an export gives it, and the formats it can be written in."""

from typing import TYPE_CHECKING

from attrs import field, frozen, validators

from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from datetime import datetime

    from bookreviver.domain.geometry import LayoutRegion


class LayoutFormat(LabeledStrEnum):
    """A format the layout of a page is exported in."""

    PAGE_XML = 'page-xml', 'PAGE XML 2019, which eScriptorium, Kraken and the libraries read'


@frozen
class PageLayout:
    """The blocks of a page in reading order, on the image they were found on.

    :ivar image_name: The name of the file of the image, by which a reader of the export pairs it with the image.
    :ivar width: The width of the image in pixels.
    :ivar height: The height of the image in pixels.
    :ivar blocks: The blocks in reading order, in the pixels of the image.
    :ivar created: When the layout was made, so that the same layout always gives the same document.
    """

    image_name: str = field(validator=validators.min_len(1))
    width: int = field(validator=validators.gt(0))
    height: int = field(validator=validators.gt(0))
    blocks: tuple[LayoutRegion, ...]
    created: datetime


@frozen
class LayoutDocument:
    """The layout of a page written in a format, with the name its file and the image of the page share.

    :ivar name: The name of the file without its extension, which the image of the page has too.
    :ivar content: The document.
    """

    name: str = field(validator=validators.min_len(1))
    content: bytes
