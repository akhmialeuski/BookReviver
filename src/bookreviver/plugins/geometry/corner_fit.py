"""Discrete least squares for independent left and right edge curls."""

from typing import TYPE_CHECKING

import numpy as np
from attrs import frozen

if TYPE_CHECKING:
    from bookreviver.plugins.kit.cv_image import Floats

PERCENT = 100
# Half a sheet is the largest domain on which the two hinges never overlap.
MAX_GUTTER_PERCENT = PERCENT // 2
MIN_GUTTER_PERCENT = 1
FLAT_WIDTH = 0.0
SECOND_DIFFERENCE = 2


@frozen
class Projection:
    """Sufficient statistics for every candidate hinge after removing the straight edge."""

    trend: Floats
    norm: Floats
    response: Floats

    @classmethod
    def of(cls, distance: Floats, widths: Floats, trend: Floats, residual: Floats) -> Projection:
        """Project all squared hinges onto the complement of the affine design.

        :param distance: Distance from the chosen side as a fraction of paper width.
        :type distance: Floats
        :param widths: Candidate fractions of paper width.
        :type widths: Floats
        :param trend: Orthonormal basis of intercept and slope.
        :type trend: Floats
        :param residual: Detrended edge observations.
        :type residual: Floats
        :returns: Products needed by the two-variable regression.
        :rtype: Projection
        """
        hinges = np.maximum(0, widths[:, None] - distance)
        np.square(hinges, out=hinges)
        affine = np.einsum('ij,jk->ik', hinges, trend)
        norm = np.einsum('ij,ij->i', hinges, hinges) - np.einsum('ij,ij->i', affine, affine)
        response = np.einsum('ij,j->i', hinges, residual)
        return cls(affine, norm, response)

    def best_pair(self, other: Projection) -> tuple[int, int]:
        """Select the global minimum residual on the Cartesian product of knot positions.

        :param other: Statistics for the opposite side.
        :type other: Projection
        :returns: Left and right indices of the winning pair.
        :rtype: tuple[int, int]
        """
        # Frisch-Waugh-Lovell eliminates intercept and slope. The original
        # left and right hinges have disjoint support, so their residual
        # cross product is just the negative product of their projections.
        cross = -np.einsum('ik,jk->ij', self.trend, other.trend)
        determinant = self.norm[:, None] * other.norm - cross**2

        # Explained sum of squares bᵀG⁻¹b for the remaining two coefficients.
        # Maximising it minimises RSS. Exclude rank-deficient pairs.
        explained = self.response[:, None] ** 2 * other.norm + self.norm[:, None] * other.response**2
        explained -= 2 * cross * self.response[:, None] * other.response

        scores = np.divide(explained, determinant, where=determinant > 0, out=np.full_like(explained, -np.inf))
        left, right = np.unravel_index(scores.argmax(), scores.shape)

        return int(left), int(right)


def corner_widths(place: Floats, heights: Floats) -> tuple[float, float]:
    """Fit independent curl widths at all observed column boundaries and whole percentages.

    :param place: Normalised sample centres ordered from left to right.
    :type place: Floats
    :param heights: Observed edge ordinates.
    :type heights: Floats
    :returns: Left and right widths as percentages of the paper.
    :rtype: tuple[float, float]
    """
    if not np.diff(heights, n=SECOND_DIFFERENCE).any():
        return FLAT_WIDTH, FLAT_WIDTH

    # Include the shared-width grid, plus all detector boundaries. Search
    # resolution then follows the observed sheet without a tuning tolerance.
    boundaries = (place[:-1] + place[1:]) / 2
    positions = np.concatenate((np.arange(MIN_GUTTER_PERCENT, MAX_GUTTER_PERCENT + 1), boundaries * PERCENT))
    widths = np.unique(positions[(positions >= MIN_GUTTER_PERCENT) & (positions <= MAX_GUTTER_PERCENT)])

    trend, _ = np.linalg.qr(np.column_stack((np.ones_like(place), place)))
    residual = heights - trend @ (trend.T @ heights)

    fractions = np.asarray(widths / PERCENT, dtype=np.float64)
    left = Projection.of(place, fractions, trend, residual)
    right = Projection.of(1 - place, fractions, trend, residual)

    first, last = left.best_pair(right)
    return float(widths[first]), float(widths[last])
