"""Choose book frames by absolute deviation or minimum area subject to coverage."""

import math
from fractions import Fraction
from heapq import heappush_max, heappushpop_max
from typing import TYPE_CHECKING, Self

from attrs import frozen

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import MarginScale, NormalizeParam
from bookreviver.domain.text_scale import PERCENT

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.metadata import MetadataMap


type Dimensions = tuple[float, float]

# A page this close to the medoid on both axes, as a share of the medoid, is an ordinary page the frame holds whole
ORDINARY_REACH: float = 0.05


def _deviations(extents: Sequence[int]) -> dict[int, int]:
    """Sum absolute pixel distances to every observed extent in one sorted pass.

    :param extents: Projected widths or heights on the output grid.
    :type extents: Sequence[int]
    :returns: Total distance at each distinct coordinate.
    :rtype: dict[int, int]
    """
    # Moving the candidate right increases every distance to its left
    # and decreases every distance to its right. Ties travel zero pixels.
    ordered = sorted(extents)
    previous = ordered[0]
    distance = sum(ordered) - len(ordered) * previous
    costs: dict[int, int] = {}

    for left, value in enumerate(ordered):
        right = len(ordered) - left
        distance += (value - previous) * (left - right)
        costs[value] = distance
        previous = value

    return costs


def representative_block(boxes: Sequence[Dimensions]) -> Dimensions:
    """Choose the Manhattan medoid of the projected text blocks.

    :param boxes: Nonempty measured blocks after DPI, type and fixed-axis adjustments.
    :type boxes: Sequence[Dimensions]
    :returns: Original fractional dimensions of the winning measurement.
    :rtype: Dimensions
    """
    # A medoid keeps the two dimensions together. A strict majority on
    # one pixel pair wins regardless of the size of the remaining pages.
    # Two sorted sweeps avoid a quadratic matrix of pairwise distances.
    widths = _deviations(extents=[round(width) for width, _ in boxes])
    heights = _deviations(extents=[round(height) for _, height in boxes])

    # On a tie prefer more space for print, then width, independent of page order.
    return min(
        boxes,
        key=lambda box: (
            widths[round(box[0])] + heights[round(box[1])],
            -box[0] * box[1],
            -box[0],
        ),
    )


def representative_frame(boxes: Sequence[Dimensions]) -> Dimensions:
    """Hold every ordinary page whole in a frame found by the medoid of the text blocks.

    :param boxes: Nonempty measured blocks after DPI, type and fixed-axis adjustments.
    :type boxes: Sequence[Dimensions]
    :returns: The largest width and height among the pages within the reach of the settled medoid on both axes.
    :rtype: Dimensions
    """
    # A book of one format scatters its frames by a few pixels, so the medoid alone sits in the middle of the
    # ordinary pages and would reduce every page above it. The reach keeps chapter endings, notes and plates out.
    ordinary = boxes
    seen: set[Dimensions] = set()

    # Exceptions pull the first medoid towards them, so it is taken again over the pages within its reach until it
    # settles. The medoids already seen end the loop when two of them alternate.
    while (medoid := representative_block(boxes=ordinary)) not in seen:
        seen.add(medoid)
        width, height = medoid
        ordinary = [
            (wide, tall)
            for wide, tall in boxes
            if abs(wide - width) <= ORDINARY_REACH * width and abs(tall - height) <= ORDINARY_REACH * height
        ]

    return max(wide for wide, _ in ordinary), max(tall for _, tall in ordinary)


def smallest_block(boxes: Sequence[Dimensions], coverage: float) -> Dimensions:
    """Minimise the area of a common axis-aligned block without rotating or stretching print.

    :param boxes: Nonempty text extents in book pixels after physical and type correction.
    :type boxes: Sequence[Dimensions]
    :param coverage: Required percentage of pages fitting both dimensions at their intended scale.
    :type coverage: float
    :returns: Width and height, favouring the narrower block on an exact area tie.
    :rtype: Dimensions
    """
    # Compute the ceiling on the decimal percentage. A binary rounding error at
    # an integer boundary must never require one extra page.
    required = math.ceil(Fraction(str(coverage)) * len(boxes) / Fraction(PERCENT))

    # An optimum has the width of a real page. At each width the smallest feasible
    # height is the k-th smallest seen so far. A bounded max heap maintains that
    # order statistic as widths increase, giving O(n log n) including the sort.
    heights: list[float] = []
    best = (math.inf, math.inf, math.inf)
    for width, height in sorted(boxes):
        if len(heights) < required:
            heappush_max(heights, height)
        else:
            heappushpop_max(heights, height)
        if len(heights) == required:
            best = min(best, (width * heights[0], width, heights[0]))

    _, width, height = best
    return width, height


@frozen(kw_only=True)
class SheetConstraint:
    """A single fixed sheet axis, with the same millimetre scale as final placement.

    :ivar width: Fixed sheet width in pixels, or zero when the height is the fixed axis.
    :ivar height: Fixed sheet height in pixels, or zero when the width is the fixed axis.
    :ivar sides: Inner and outer margins together, in millimetres.
    :ivar vertical: Top and bottom margins together, in millimetres.
    :ivar dpi: Physical print scale, or zero for a nominal block.
    """

    width: int
    height: int
    sides: float
    vertical: float
    dpi: float

    @classmethod
    def of(cls, current: MetadataMap, margins: Mapping[str, float], dpi: float) -> Self | None:
        """Resolve a partially specified sheet before measuring the free dimension.

        :param current: Effective recipe including shared dimensions.
        :type current: MetadataMap
        :param margins: Four margins in millimetres.
        :type margins: Mapping[str, float]
        :param dpi: Physical print scale, zero for a nominal block.
        :type dpi: float
        :returns: One constraint, or None for an unconstrained or fully specified sheet.
        :rtype: Self | None
        """
        width = int(current.get(NormalizeParam.PAGE_WIDTH, 0))
        height = int(current.get(NormalizeParam.PAGE_HEIGHT, 0))
        if bool(width) == bool(height):
            return None
        return cls(
            width=width,
            height=height,
            sides=margins[NormalizeParam.MARGIN_INNER] + margins[NormalizeParam.MARGIN_OUTER],
            vertical=margins[NormalizeParam.MARGIN_TOP] + margins[NormalizeParam.MARGIN_BOTTOM],
            dpi=dpi,
        )

    def fit(self, box: Dimensions) -> Dimensions:
        """Contain a single block without increasing its print scale.

        :param box: Block extent after DPI and type normalisation.
        :type box: Dimensions
        :returns: Extents at the largest permitted uniform scale.
        :rtype: Dimensions
        :raises ConflictError: If the specified dimension cannot contain the margins.
        """
        width, height = box
        scale = MarginScale.of_sheet(dpi=self.dpi, page_width=self.width, side_margins_mm=self.sides)

        if scale is None:
            # With no DPI, each millimetre is the fitted width divided by the
            # nominal block width. The vertical margins therefore scale with
            # the same factor as the image. Solve the height equation directly.
            scale = MarginScale.from_block(width)
            ratio = self.height / (height + scale.pixels(self.vertical))
        else:
            axis, size, margin = (
                (NormalizeParam.PAGE_WIDTH, self.width, self.sides)
                if self.width
                else (NormalizeParam.PAGE_HEIGHT, self.height, self.vertical)
            )
            available = size - scale.pixels(margin)
            if available <= 0:
                message = (
                    f'The fixed {axis} of {size} px leaves no room for content after '
                    f'{margin:g} mm of margins ({scale.pixels(margin):.0f} px).'
                )
                raise ConflictError(message)

            ratio = available / (width if self.width else height)

        factor = min(1.0, ratio)
        return width * factor, height * factor
