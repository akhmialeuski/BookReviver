"""Trace a binary picture mask as ordered editable zones, including text apertures."""

from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.domain.geometry import Point, Zone, ZoneMode

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.plugins.kit.cv_image import Samples

PICTURE_CONNECTIVITY = 8
BACKGROUND_LABEL = 0
ZONE_VALUE = 1
# Twice the pixel-centre coordinate is an integer, including exact ties.
HALF_CELLS = 2


def _centres(source: int, reduced: int) -> NDArray[np.intp]:
    """Map centres in the source raster to half-open detector cells.

    :param source: Full axis length.
    :type source: int
    :param reduced: Detector axis length.
    :type reduced: int
    :returns: Cell indices, one per output position.
    :rtype: NDArray[np.intp]
    """
    return (np.arange(source, dtype=np.intp) * HALF_CELLS + 1) * reduced // (HALF_CELLS * source)


def _polygon(path: cv2.typing.MatLike, mode: ZoneMode) -> Zone:
    """Encode a single contour, including isolated points and strokes.

    :param path: Exterior boundary in page coordinates.
    :type path: cv2.typing.MatLike
    :param mode: Operation at the current nesting level.
    :type mode: ZoneMode
    :returns: Editable zone.
    :rtype: Zone
    """
    points = tuple(Point(x=int(x), y=int(y)) for x, y in path[:, 0, :])
    if len(points) < Zone.MIN_POINTS:
        # A one-cell spot or straight stroke has coincident polygon edges.
        # Closing it at its start preserves exactly that degenerate boundary.
        points += (points[0],) * (Zone.MIN_POINTS - len(points))
    return Zone(mode=mode, points=points)


def _expanded_zone(path: cv2.typing.MatLike, x: NDArray[np.intp], y: NDArray[np.intp], mode: ZoneMode) -> Zone:
    """Expand one filled detector contour independently of overlapping bounds.

    :param path: Exterior detector contour.
    :type path: cv2.typing.MatLike
    :param x: Detector columns for page pixels.
    :type x: NDArray[np.intp]
    :param y: Detector rows for page pixels.
    :type y: NDArray[np.intp]
    :param mode: Operation at this depth.
    :type mode: ZoneMode
    :returns: Contour in page coordinates.
    :rtype: Zone
    """
    left, top, w, h = cv2.boundingRect(path)
    start, end = np.searchsorted(x, [left, left + w]).tolist()
    upper, lower = np.searchsorted(y, [top, top + h]).tolist()

    # Only this exterior is expanded, keeping the working masks at
    # detector resolution even when the page contains many figures.
    local = np.zeros((h, w), dtype=np.uint8)
    cv2.fillPoly(local, [path], ZONE_VALUE, offset=(-left, -top))
    part = local[np.ix_(y[upper:lower] - top, x[start:end] - left)]

    paths, _ = cv2.findContours(part, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE, offset=(start, upper))

    return _polygon(paths[0], mode)


def trace_pictures(mask: Samples, size: tuple[int, int]) -> list[Zone]:
    """Encode nested artwork and enclosed paper without eroding either boundary.

    :param mask: Selected detector components.
    :type mask: Samples
    :param size: Width and height of the full raster.
    :type size: tuple[int, int]
    :returns: Outer regions first, so inner regions may restore an island.
    :rtype: list[Zone]
    """
    width, height = size
    rows, cols = mask.shape

    # Full-resolution masks already lie on the output grid. Suzuki border
    # following with collinear compression preserves their inclusive edges.
    axes = None if size == (cols, rows) else (_centres(width, cols), _centres(height, rows))

    regions: list[Zone] = []
    mode = ZoneMode.ADD
    pending = mask

    # Alternating exterior fills encode the exact set difference at each
    # nesting depth. A paper outline can itself enclose a diagonal stroke
    # connected to the outer rim. Component area alone cannot order those.
    while pending.any():
        paths, _ = cv2.findContours(pending, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        covered = np.zeros_like(pending)
        for path in paths:
            cv2.fillPoly(covered, [path], ZONE_VALUE)
            regions.append(_polygon(path, mode) if axes is None else _expanded_zone(path, *axes, mode))

        # Every pass removes the current exterior boundary. Only strictly
        # enclosed pixels remain, so no depth limit or tolerance is needed.
        pending = np.asarray(cv2.subtract(covered, pending), dtype=np.uint8)
        mode = ZoneMode.REMOVE if mode is ZoneMode.ADD else ZoneMode.ADD

    return regions
