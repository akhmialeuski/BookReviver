"""Compare stain removal against the same threshold on the unseparated scan."""

from typing import TYPE_CHECKING

import numpy as np

from bookreviver.domain.geometry import Rect

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

    from bookreviver.plugins.cleanup.output_raster import OutputRaster

# Only regions explicitly classified as print are evidence of missing ink.
PRINT_KINDS = frozenset(
    {
        'text',
        'list_item',
        'title',
        'section_header',
        'caption',
        'footnote',
        'page_header',
        'page_footer',
        'formula',
        'code',
    }
)
KIND_KEY = 'kind'
RECT_KEY = 'rect'
type Area = tuple[slice, slice]


def _areas(blocks: list[object], raster: OutputRaster) -> dict[int, Area]:
    """Map full-resolution layout blocks to the current output sheet.

    :param blocks: Layout in reading order.
    :type blocks: list[object]
    :param raster: Scan placement including preview scale and DPI enlargement.
    :type raster: OutputRaster
    :returns: Pixel bounds of visible printed blocks by original index.
    :rtype: dict[int, Area]
    """
    height, width = raster.page.shape[:2]
    areas: dict[int, Area] = {}
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get(KIND_KEY) not in PRINT_KINDS:
            continue
        rect = Rect.from_data(block[RECT_KEY]).scaled(raster.ratio)
        placed = Rect(left=rect.left + raster.dx, top=rect.top + raster.dy, width=rect.width, height=rect.height)
        left, top, right, bottom = placed.pixel_bounds(width=width, height=height)
        if left < right and top < bottom:
            areas[index] = slice(top, bottom), slice(left, right)
    return areas


def recover_print(
    ink: NDArray[np.bool_],
    blocks: list[object],
    raster: OutputRaster,
    picture: NDArray[np.bool_] | None,
    reference: Callable[[], NDArray[np.bool_]],
) -> list[int]:
    """Restore an empty print block only when disabling stain removal recovers ink.

    :param ink: Candidate ink mask, updated in place.
    :type ink: NDArray[np.bool_]
    :param blocks: Layout blocks in reading order.
    :type blocks: list[object]
    :param raster: Current sheet coordinates.
    :type raster: OutputRaster
    :param picture: Protected artwork, including manual corrections.
    :type picture: NDArray[np.bool_] | None
    :param reference: Same threshold without colour separation, evaluated at most once.
    :type reference: Callable[[], NDArray[np.bool_]]
    :returns: Indices of restored blocks for review.
    :rtype: list[int]
    """
    # Compare exact foreground occupancy outside artwork. Collect the empty
    # blocks first so overlapping rectangles cannot affect each other's test.
    empty: dict[int, Area] = {}
    for index, area in _areas(blocks=blocks, raster=raster).items():
        if picture is None:
            if not ink[area].any():
                empty[index] = area
        elif not picture[area].all() and not np.any(ink[area], where=~picture[area]):
            empty[index] = area
    if not empty:
        return []
    # Global thresholds and local windows must see the same neighbours as
    # the first pass. Cropping out a block would change both statistics.
    baseline = reference()
    recovered: list[int] = []
    for index, area in empty.items():
        visible = baseline[area] if picture is None else baseline[area] & ~picture[area]
        if visible.any():
            ink[area] |= visible
            recovered.append(index)
    return recovered
