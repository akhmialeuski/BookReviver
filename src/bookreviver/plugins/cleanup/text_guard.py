"""Recover connected print lost during stain or show-through suppression."""

from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.plugins.cleanup.stroke_topology import INK_CONNECTIVITY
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
    """Restore an empty print block only when disabling suppression recovers ink.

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
    if picture is not None:
        baseline = np.logical_and(baseline, ~picture)

    recovered = [index for index, area in empty.items() if baseline[area].any()]
    if recovered:
        _restore_components(ink=ink, baseline=baseline, areas=[empty[index] for index in recovered])

    return recovered


def _restore_components(ink: NDArray[np.bool_], baseline: NDArray[np.bool_], areas: list[Area]) -> None:
    """Recover complete components intersecting the missing print.

    :param ink: Foreground mask updated in place.
    :type ink: NDArray[np.bool_]
    :param baseline: Foreground before suppression, excluding artwork.
    :type baseline: NDArray[np.bool_]
    :param areas: Missing print rectangles in raster coordinates.
    :type areas: list[Area]
    """
    # Geodesic reconstruction from the missing blocks preserves a stroke
    # crossing a tight detector box. Artwork is a barrier, so ink cannot
    # travel through a picture to an unrelated mark on the other side.
    count, components = cv2.connectedComponents(baseline.astype(np.uint8), connectivity=INK_CONNECTIVITY)
    labels = np.asarray(components, dtype=np.int32)
    restore = np.zeros(count, dtype=np.bool_)
    for area in areas:
        restore[labels[area][baseline[area]]] = True
    ink |= restore[labels]
