"""The parameters every method of ``layout.blocks`` shares, and those of the Docling Heron model."""

from typing import TYPE_CHECKING, Literal

from pydantic import ConfigDict, Field

from bookreviver.domain.layout import LayoutMethod
from bookreviver.plugins.kit.base import METHOD_TITLE, Params
from bookreviver.plugins.kit.heron import CONFIDENCE, OVERLAP, detect
from bookreviver.plugins.layout.page_numbers import DEFAULT_BOOK_PAGE_NUMBERS, NumberPlace

if TYPE_CHECKING:
    from PIL import Image

    from bookreviver.plugins.kit.heron import Block
    from bookreviver.ports.processing import ProcessorSettings


class BlocksParams(Params):
    """What every method of the step shares: how pins replace detections, and how pictures are protected.

    :ivar overlap: Share of a found block's own area a pinned block may hold before the found block yields to it, and
                   the share of the union two found blocks may have in common before the weaker is dropped.
    :ivar protect_blocks: Whether the pixels of a picture keep their original values when the paper is corrected.
    :ivar trace_pictures: Whether a picture follows the contours of its tones instead of its rectangle.
    :ivar book_page_numbers: Whether the step reads the numbers at the head and the foot of the page and names the
                             number in the places the book prints its numbers in.
    :ivar page_number_places: Where the book prints its numbers, empty to leave them to the book.
    """

    overlap: float = Field(
        default=OVERLAP,
        ge=0,
        le=1,
        title='Maximum shared area',
        description=(
            'Drop a found block when a pinned block holds more than this share of it, '
            'and the weaker of two found blocks that share more than this share of their union.'
        ),
    )
    protect_blocks: bool = Field(
        default=True,
        title='Protect detected pictures',
        description='Keep the original pixels inside the pictures found on the page during paper correction.',
    )
    trace_pictures: bool = Field(
        default=False,
        title='Trace continuous tones inside pictures',
        description='Trace artwork contours and leave enclosed paper available for text processing.',
    )
    book_page_numbers: bool = Field(
        default=DEFAULT_BOOK_PAGE_NUMBERS,
        title='Page numbers by the book',
        description=(
            'Read the numbers at the head and the foot of the page, find where the book prints its numbers from the '
            'pages numbered in Order, and name the number in that place on every page, cutting it out of an ornament '
            'it touches. Until the book is measured, a run goes over the pages twice when they print numbers.'
        ),
    )
    # A default of a value, which pydantic copies for each model, so the form of a new step knows it is empty
    page_number_places: list[NumberPlace] = Field(
        default=[],
        title='Page number places',
        description='Where the pages print their number, as shares of the page. Leave empty to find them by the book.',
    )


class HeronParams(BlocksParams):
    """The blocks found by the Docling Heron model.

    :ivar method: Docling Heron.
    :ivar confidence: Confidence below which a block the model finds is dropped.
    """

    model_config = ConfigDict(title='Docling Heron')

    method: Literal[LayoutMethod.HERON] = Field(
        default=LayoutMethod.HERON,
        title=METHOD_TITLE,
        description='A neural model finds and names every block. It is downloaded once. Without it, choose '
        'the classical method.',
    )
    confidence: float = Field(
        default=CONFIDENCE,
        gt=0,
        le=1,
        title='Minimum model confidence',
        description='Drop a block the model is less sure of than this, from 0 to 1.',
    )

    def detect(self, page: Image.Image, settings: ProcessorSettings | None, _dpi: float | None) -> list[Block]:
        """Find the blocks of a page with the model.

        :param page: The page, at the scale of the run.
        :type page: Image.Image
        :param settings: Where the models of the processors are kept.
        :type settings: ProcessorSettings | None
        :param _dpi: The resolution of the page, which the model does not read.
        :type _dpi: float | None
        :returns: The blocks the model is sure enough of, without duplicates.
        :rtype: list[Block]
        :raises ConflictError: If the model is not configured or cannot be downloaded.
        """
        return detect(page, settings, self.confidence, self.overlap)
