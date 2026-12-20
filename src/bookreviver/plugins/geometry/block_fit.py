"""Find the minimum-area book block satisfying an empirical coverage constraint."""

import math
from fractions import Fraction
from heapq import heappush_max, heappushpop_max
from typing import TYPE_CHECKING

from bookreviver.domain.text_scale import PERCENT

if TYPE_CHECKING:
    from collections.abc import Sequence


type Dimensions = tuple[float, float]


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
