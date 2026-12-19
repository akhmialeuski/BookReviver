"""Verify UVDoc against the geometry of a single ruled table, including sideways pages."""

from typing import TYPE_CHECKING, Self

import cv2
import numpy as np
from attrs import frozen

from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.kit.cv_image import COLOR_PLANES, WHITE
from bookreviver.plugins.kit.illumination import flatten_light

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.plugins.geometry.mesh_warp import FlatteningField
    from bookreviver.plugins.kit.cv_image import Floats, Samples

# A single rectangle could just be the border of the page.
MIN_CELLS: int = 2


@frozen
class TableGrid:
    """Connected cell interiors and their mean deviation from axis-aligned rectangles.

    :ivar labels: The label of the component of every pixel, in the pixels of the image.
    :ivar cells: The labels of the cells, the components the ruling encloses.
    :ivar centres: The centre of every cell, in the pixels of the image.
    :ivar error: The mean share of the bounding box of a cell that the cell leaves empty, zero for true rectangles.
    """

    labels: NDArray[np.int32]
    cells: NDArray[np.intp]
    centres: Floats
    error: float

    @classmethod
    def measure(cls, image: Samples, span: float) -> Self | None:
        """Isolate the largest connected ruling and find enclosed background components.

        :param image: Scan or corrected image.
        :type image: Samples
        :param span: Illumination window for measurement only, zero to disable.
        :type span: float
        :returns: Measured grid or None without enough enclosed cells.
        :rtype: Self | None
        """
        gray = np.asarray(
            cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == COLOR_PLANES else image, dtype=np.uint8
        )

        if span:
            gray = flatten_light(gray, span)

        _, ink = cv2.threshold(gray, 0, WHITE, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
        if count <= 1:
            return None

        largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        # Complementary 8/4 connectivity prevents diagonal cracks leaking across
        # a ruling. Padding connects all exterior regions even at a clipped edge.
        background = np.pad(np.asarray(labels != largest, dtype=np.uint8), 1, constant_values=1)
        count, holes, boxes, centres = cv2.connectedComponentsWithStats(background, connectivity=4)

        indices = np.arange(1, count, dtype=np.intp)
        cells = indices[indices != holes[0, 0]]
        if len(cells) < MIN_CELLS:
            return None

        # Rectangularity is invariant to independent axis scales in the continuous
        # limit. Equal weights keep a large merged heading from dominating the score.
        area = boxes[cells, cv2.CC_STAT_WIDTH].astype(np.float64) * boxes[cells, cv2.CC_STAT_HEIGHT]
        error = float(np.mean(1 - boxes[cells, cv2.CC_STAT_AREA] / area))
        return cls(np.asarray(holes[1:-1, 1:-1], dtype=np.int32), cells, centres[cells] - 1, error)

    def matches(self, candidate: Self, field: FlatteningField) -> bool:
        """Require a bijection from corrected cell centres into original components.

        :param candidate: Measured output grid.
        :type candidate: Self
        :param field: Mapping from corrected pixels to source pixels.
        :type field: FlatteningField
        :returns: Whether every original cell receives exactly one centre.
        :rtype: bool
        """
        if len(self.cells) != len(candidate.cells):
            return False
        x, y = field.source_points(candidate.centres[:, 0], candidate.centres[:, 1])
        cols, rows = np.rint(x).astype(np.intp), np.rint(y).astype(np.intp)
        h, w = self.labels.shape
        if np.any((cols < 0) | (cols >= w) | (rows < 0) | (rows >= h)):
            return False
        return bool(np.array_equal(np.sort(self.labels[rows, cols]), self.cells))


@frozen
class GridCheck:
    """What the check of a corrected table found: why it was refused, and the two grids when their cells matched.

    :ivar reason: Why the correction is refused, or None when its cells became more rectangular.
    :ivar matched: The grid of the source and the grid of the correction, or None when either has no grid or their
                   cells do not match one to one.
    """

    reason: ReviewReason | None
    matched: tuple[TableGrid, TableGrid] | None = None


def check_grid(source: Samples, result: Samples, field: FlatteningField, span: float) -> GridCheck:
    """Accept only a corresponding grid whose cells became more rectangular.

    :param source: Input scan.
    :type source: Samples
    :param result: Candidate scan.
    :type result: Samples
    :param field: UVDoc displacement field.
    :type field: FlatteningField
    :param span: Width of the illumination filter.
    :type span: float
    :returns: The reason on failure, None on improvement, with the two grids once their cells match.
    :rtype: GridCheck
    """
    before = TableGrid.measure(source, span)
    if before is None:
        return GridCheck(ReviewReason.LOW_CONFIDENCE)

    after = TableGrid.measure(result, span)
    if after is None or not before.matches(after, field):
        return GridCheck(ReviewReason.LOW_CONFIDENCE)

    return GridCheck(None if after.error < before.error else ReviewReason.HIGH_RESIDUAL, (before, after))
