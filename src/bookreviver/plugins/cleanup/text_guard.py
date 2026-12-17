"""Compare stain removal against the same threshold on the unseparated scan."""

from typing import TYPE_CHECKING

import numpy as np

from bookreviver.plugins.kit.print_areas import print_areas

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

    from bookreviver.plugins.cleanup.output_raster import OutputRaster
    from bookreviver.plugins.kit.print_areas import Area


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
    areas = print_areas(blocks=blocks, shape=ink.shape, scale=raster.ratio, dx=raster.dx, dy=raster.dy)
    for index, area in areas.items():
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
