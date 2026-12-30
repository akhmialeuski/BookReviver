"""What a page prints apart from the lines that were read: its pictures, ornaments and rules, and any text not read.

The set page shows these as they are on the page. Its lines are taken out of the ink of the page, each with a margin
that holds its accents and descenders, and what ink is left is joined over the gaps of a picture into regions. The
ink is what is darker than the threshold of Otsu of the page, which on a page of black text lies midway between ink
and paper, so the light tones of a picture count as paper. The picture zones Layout recorded, with the corrections of
the user, are joined to the ink, so a picture is kept whole where the book knows it. A region
too small to be more than a speck is left out. A region is anything else the page printed: a picture, an ornament, a
rule, or a word the text lacks, which then stays on the set page as it was printed rather than being lost.
"""

from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.domain.geometry import Rect
from bookreviver.plugins.kit.cv_image import BACKGROUND_ONLY_LABELS, WHITE, OtsuSplit, odd_size
from bookreviver.plugins.kit.pictures import PictureZones

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.geometry import Regions
    from bookreviver.plugins.kit.cv_image import Samples

# The margin each line is taken out of the ink with, as a share of the height of a line
LINE_MARGIN: float = 0.25
# The gap the parts of one picture are joined over, as a share of the height of a line
JOIN_SHARE: float = 0.5
# The least area of a region, in the square of the height of a line, below which it is a speck
MIN_REGION_LINES: float = 1.0
# The height of a line of a page that has no line read, as a share of the height of the page
FALLBACK_LINE_SHARE: float = 0.015
CONNECTIVITY: int = 8


def leftover_regions(gray: Samples, lines: Sequence[Rect], zones: Regions | None) -> list[Rect]:
    """Find the regions of ink of a page that lie outside its lines, joined with the picture zones of the page.

    :param gray: The page in gray samples.
    :type gray: Samples
    :param lines: The frames of the lines that were read, in the pixels of the page.
    :type lines: Sequence[Rect]
    :param zones: The picture zones Layout recorded, in the pixels of the page, or None for a page without them.
    :type zones: Regions | None
    :returns: The frames of the regions, top to bottom.
    :rtype: list[Rect]
    """
    line_height = float(np.median([line.height for line in lines])) if lines else FALLBACK_LINE_SHARE * gray.shape[0]
    ink = _ink_outside(gray, with_margin(lines))
    if zones is not None:
        ink |= PictureZones.paint(gray.shape, zones)
    if not ink.any():
        return []

    join = odd_size(JOIN_SHARE * line_height)
    joined = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (join, join)))
    count, _, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=CONNECTIVITY)
    least = MIN_REGION_LINES * line_height**2
    regions = [
        Rect(left=float(left), top=float(top), width=float(box_width), height=float(box_height))
        for left, top, box_width, box_height, _ in stats[BACKGROUND_ONLY_LABELS:count]
        if box_width * box_height >= least
    ]
    return sorted(regions, key=lambda region: (region.top, region.left))


def with_margin(lines: Sequence[Rect]) -> list[Rect]:
    """Grow the frames of the lines by the margin that holds their accents and descenders.

    A line is taken out of the ink of the page and out of a piece cut from it with the same frame, so ink the regions
    leave beside a line is never kept in a picture.

    :param lines: The frames of the lines that were read.
    :type lines: Sequence[Rect]
    :returns: The frames grown by a share of the median height of the lines on every side.
    :rtype: list[Rect]
    """
    margin = LINE_MARGIN * float(np.median([line.height for line in lines])) if lines else 0.0
    return [
        Rect(
            left=line.left - margin,
            top=line.top - margin,
            width=line.width + 2 * margin,
            height=line.height + 2 * margin,
        )
        for line in lines
    ]


def _ink_outside(gray: Samples, lines: Sequence[Rect]) -> Samples:
    """Take the ink of a page, which is darker than the threshold of Otsu, with its lines taken out.

    :param gray: The page in gray samples.
    :type gray: Samples
    :param lines: The frames of the lines that were read, grown by their margin.
    :type lines: Sequence[Rect]
    :returns: 1 where the page has ink outside its lines, else 0.
    :rtype: Samples
    """
    height, width = gray.shape[:2]
    ink = np.asarray(gray <= OtsuSplit.of(gray).threshold, dtype=np.uint8)
    for line in lines:
        left, top, right, bottom = line.pixel_bounds(width, height)
        ink[top:bottom, left:right] = 0

    return ink


def cut(image: Samples, region: Rect, lines: Sequence[Rect]) -> Samples:
    """Cut a region out of the page, with the lines that cross it painted white with their margin.

    :param image: The page as it was read, gray or in colour.
    :type image: Samples
    :param region: The frame of the region.
    :type region: Rect
    :param lines: The frames of the lines that were read, which the set page sets in type.
    :type lines: Sequence[Rect]
    :returns: The samples of the region.
    :rtype: Samples
    """
    height, width = image.shape[:2]
    left, top, right, bottom = region.pixel_bounds(width, height)
    piece = np.array(image[top:bottom, left:right])
    for line in with_margin(lines):
        if line.intersects(region):
            line_left, line_top, line_right, line_bottom = line.pixel_bounds(width, height)
            rows = slice(max(line_top - top, 0), max(line_bottom - top, 0))
            piece[rows, max(line_left - left, 0) : max(line_right - left, 0)] = WHITE

    return piece
