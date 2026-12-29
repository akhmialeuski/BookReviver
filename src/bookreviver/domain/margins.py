"""The margins of a page in millimetres, and the pixels of a page they make.

The margins of ``geometry.normalize`` are lengths on the paper of the book, so a page scanned at 300 dpi, one scanned at
600 dpi and a photograph all get the same margin, which a number of pixels cannot give. A scan carries its resolution,
and the scale of a page is that resolution after the step scaled the box. A page that has none takes the width of the
content box of the book for a text block of ``NOMINAL_BLOCK_MM`` millimetres, so its margins stay in proportion to the
text.

The step that places a page and the measure of the book, which sizes the page, work the pixels out here, so a page of
the size by the book holds the margins the step puts round its box.
"""

from typing import TYPE_CHECKING, Self

from attrs import frozen

from bookreviver.domain.labels import LabeledStrEnum

# Every automatic dimension must also be a valid explicit input to the rendering pass.
MIN_PAGE_PX: int = 64


class MarginsBy(LabeledStrEnum):
    """How the side margins of a page are told apart."""

    INNER_OUTER = 'inner-outer', 'Inner and outer, by the side of the page in the book'
    LEFT_RIGHT = 'left-right', 'Left and right, the same on every page'


class MarginsSource(LabeledStrEnum):
    """Who sets the margins of the step ``geometry.normalize``: the measure of the book or the user."""

    MEASURED = 'measured', 'Measured from the pages of the book'
    MANUAL = 'manual', 'Set by hand'


class NormalizeParam(LabeledStrEnum):
    """Names of the parameters of the step ``geometry.normalize`` that measuring the book reads or writes."""

    MARGINS_SOURCE = 'margins_source', 'Who sets the margins'
    PAGE_WIDTH = 'page_width', 'Width of the page, in pixels'
    REFERENCE_PAGE = 'reference_page', 'Position of the reference block for book sizing'
    REPRESENTATIVE_BLOCK = 'representative_block', 'Use the most representative text block as the book template'
    MINIMUM_AREA = 'minimum_area', 'Minimise block area for the requested share of text pages'
    HEIGHT_COVERAGE = 'height_coverage', 'Share of text blocks to fit without vertical reduction'
    PAGE_HEIGHT = 'page_height', 'Height of the page, in pixels'
    MARGIN_TOP = 'margin_top', 'Margin at the top, in millimetres'
    MARGIN_BOTTOM = 'margin_bottom', 'Margin at the bottom, in millimetres'
    MARGIN_INNER = 'margin_inner', 'Margin at the gutter, in millimetres'
    MARGIN_OUTER = 'margin_outer', 'Margin at the outer edge, in millimetres'


if TYPE_CHECKING:
    from collections.abc import Mapping

MM_PER_INCH: float = 25.4
# The width of the content box of a book, which a page of unknown resolution takes its millimetres from
NOMINAL_BLOCK_MM: float = 100.0
# Margins of a book page: a little more at the bottom and at the gutter, as books are set
DEFAULT_MARGINS_MM: Mapping[NormalizeParam, float] = {
    NormalizeParam.MARGIN_TOP: 10.0,
    NormalizeParam.MARGIN_BOTTOM: 15.0,
    NormalizeParam.MARGIN_INNER: 15.0,
    NormalizeParam.MARGIN_OUTER: 10.0,
}


@frozen
class MarginScale:
    """How many pixels of a page are a millimetre of its paper.

    :ivar pixels_per_mm: Pixels in a millimetre, more than zero.
    """

    pixels_per_mm: float

    @classmethod
    def from_dpi(cls, dpi: float) -> Self:
        """Take the scale of a page whose resolution is known.

        :param dpi: Pixels of the page in an inch of its paper.
        :type dpi: float
        :returns: The scale.
        :rtype: Self
        """
        return cls(dpi / MM_PER_INCH)

    @classmethod
    def from_block(cls, block_width: float) -> Self:
        """Take the scale of a page of unknown resolution from the width of its content box.

        :param block_width: Width in pixels of the content box, which is taken for ``NOMINAL_BLOCK_MM`` millimetres.
        :type block_width: float
        :returns: The scale.
        :rtype: Self
        """
        return cls(block_width / NOMINAL_BLOCK_MM)

    @classmethod
    def from_page(cls, page_width: float, side_margins_mm: float) -> Self:
        """Take the scale of a page of unknown resolution from the width of the page of the book.

        The page of the book holds the content box of the book and the two side margins, and the box is taken for
        ``NOMINAL_BLOCK_MM`` millimetres, so the pages of one book get one scale whatever their own boxes are.

        :param page_width: Width in pixels of the page of the book.
        :type page_width: float
        :param side_margins_mm: The two side margins together, in millimetres.
        :type side_margins_mm: float
        :returns: The scale.
        :rtype: Self
        """
        return cls(page_width / (NOMINAL_BLOCK_MM + side_margins_mm))

    @classmethod
    def of_sheet(cls, *, dpi: float | None, page_width: float, side_margins_mm: float) -> Self | None:
        """Take the scale the sheet of a page gives: its resolution when it has one, else the width of the book page.

        :param dpi: Resolution of the page after its box is scaled, or None or zero when the page has none.
        :type dpi: float | None
        :param page_width: Width in pixels of the page of the book, or zero when the box decides it.
        :type page_width: float
        :param side_margins_mm: The two side margins together, in millimetres.
        :type side_margins_mm: float
        :returns: The scale, or None when the sheet gives neither, and the content box alone can give one.
        :rtype: Self | None
        """
        if dpi:
            return cls.from_dpi(dpi)

        if page_width:
            return cls.from_page(page_width, side_margins_mm)

        return None

    def pixels(self, millimetres: float) -> float:
        """Give the pixels a length of the paper takes.

        :param millimetres: The length in millimetres.
        :type millimetres: float
        :returns: The length in pixels.
        :rtype: float
        """
        return millimetres * self.pixels_per_mm

    def millimetres(self, pixels: float) -> float:
        """Give the length of the paper that some pixels cover.

        :param pixels: The length in pixels.
        :type pixels: float
        :returns: The length in millimetres.
        :rtype: float
        """
        return pixels / self.pixels_per_mm


class SheetAnchor(LabeledStrEnum):
    """Where a box stands in the room the margins leave along one axis of the page, as its alignment laid it."""

    START = 'start', 'Against the margin at the left or the top'
    CENTER = 'center', 'In the middle of the room'
    END = 'end', 'Against the margin at the right or the bottom'


@frozen(kw_only=True)
class AxisPlacement:
    """One dimension of a block measured from the chosen sheet edge.

    :ivar extent: Length of the block along the axis.
    :ivar gap: Distance of the block from the edge of the sheet it is measured from.
    :ivar reverse: Whether that edge is the right or the bottom one, so the gap is taken from the far end.
    :ivar anchor: Where the alignment laid the block in the room, which the editor keeps while the block moves.
    """

    extent: float
    gap: float
    reverse: bool
    anchor: SheetAnchor

    def offset(self, size: float) -> float:
        """Convert the anchored gap to an origin on the full sheet.

        :param size: Sheet extent.
        :type size: float
        :returns: Position from the left or top.
        :rtype: float
        """
        return size - self.extent - self.gap if self.reverse else self.gap

    def raster(self, size: int, scale: float) -> tuple[int, int]:
        """Quantise the gap and extent before reflecting the interval.

        :param size: Number of pixels on the sheet axis.
        :type size: int
        :param scale: Preview scale.
        :type scale: float
        :returns: Integer origin and length.
        :rtype: tuple[int, int]
        """
        # Rounding an origin and a fractional extent independently costs a
        # pixel on the far edge. Reflection on the integer lattice is exact.
        extent = min(size, max(1, round(self.extent * scale)))
        gap = min(size - extent, max(0, round(self.gap * scale)))
        return (size - extent - gap if self.reverse else gap), extent
