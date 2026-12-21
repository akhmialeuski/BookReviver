"""Separate a measured printing ink from one or two measured stains on paper normalised to white.

Beer-Lambert attenuation gives a linear model in optical density. Scanner RGB is an approximation to
reflectance, so use a sample from the same scan. The samples must have independent density vectors.
"""

from abc import ABC, abstractmethod
from functools import lru_cache
from typing import TYPE_CHECKING, Final, override

import cv2
import numpy as np

from bookreviver.plugins.kit.cv_image import COLOR_PLANES, WHITE
from bookreviver.plugins.kit.illumination import LEAST_LIGHT

if TYPE_CHECKING:
    from bookreviver.plugins.kit.cv_image import Floats, Samples
    from bookreviver.plugins.kit.pictures import Planes

# One count added to every sample keeps the density of a black pixel finite, and the table of the density of every
# sample keeps the logarithm out of the loop over the pixels
DARK_COUNT: Final[int] = 1
_DENSITY: Final[Floats] = np.log((WHITE + DARK_COUNT) / (np.arange(WHITE + 1, dtype=np.float32) + DARK_COUNT))
# The rows of a strip of the page, which bound the memory the densities of one strip take
_STRIP_ROWS: Final[int] = 256
# Paper that is already white, beside which a swatch needs no correction
WHITE_PAPER_RGB: Final[str] = '#FFFFFF'
# The strength that leaves the stains in the density of the page, which turns the separation off
KEEP_STAINS: Final[float] = 0.0
# The strength that removes the whole fitted stain, at which the density left is that of the ink alone
FITTED_STAIN: Final[float] = 1.0


def _density_vector(colour: str, paper: str) -> Floats:
    """Calibrate a reference directly in continuous reflectance.

    :param colour: Sample from the source scan.
    :type colour: str
    :param paper: Unprinted paper under the same light.
    :type paper: str
    :returns: BGR optical densities.
    :rtype: Floats
    :raises ValueError: For a paper channel with zero reflectance.
    """
    substrate = np.frombuffer(bytes.fromhex(paper[1:]), dtype=np.uint8)[::-1]
    if not substrate.all():
        message = 'All paper channels must have positive reflectance.'
        raise ValueError(message)
    sample = np.frombuffer(bytes.fromhex(colour[1:]), dtype=np.uint8)[::-1].astype(np.float64)
    values = np.minimum(WHITE, sample * WHITE / substrate)
    return np.log((WHITE + DARK_COUNT) / (values + DARK_COUNT))


def _absorption(image: Samples, background: Samples | Planes | None, rows: slice) -> Planes:
    """Compute a strip of density without rounding dark corrected channels to whole counts.

    :param image: Scan, or white-balanced pixels if no field is supplied.
    :type image: Samples
    :param background: Paper estimate in scanner units.
    :type background: Samples | Planes | None
    :param rows: Strip to convert.
    :type rows: slice
    :returns: BGR optical density.
    :rtype: Planes
    """
    if background is None:
        return np.asarray(cv2.LUT(image[rows], _DENSITY), dtype=np.float32)
    # Division before logarithms must retain fractional counts: a one-count
    # error in a dark channel can move the NNLS solution onto a different face.
    field = np.maximum(background[rows], LEAST_LIGHT)
    values = cv2.divide(image[rows], field, scale=WHITE, dtype=cv2.CV_32F)
    np.minimum(values, WHITE, out=values)
    return np.asarray(np.log((WHITE + DARK_COUNT) / (values + DARK_COUNT)), dtype=np.float32)


def ink_weights(sample: str, ink_rgb: str, paper: str = WHITE_PAPER_RGB) -> tuple[Floats, Floats, float]:
    """Solve for ink with both absorbers present and with ink alone.

    :param sample: Stain colour as #RRGGBB.
    :type sample: str
    :param ink_rgb: A clean stroke on white paper as #RRGGBB.
    :type ink_rgb: str
    :param paper: Paper colour at the samples.
    :type paper: str
    :returns: Linear forms for both components, ink alone and projected density of one stain sample.
    :rtype: tuple[Floats, Floats, float]
    :raises ValueError: If the samples cannot be separated.
    """
    ink = _density_vector(ink_rgb, paper)
    stain = _density_vector(sample, paper)

    # Solve once for all three colour channels. The SVD rank test rejects white samples and
    # proportional densities, including two greys, without a hand-picked colour distance.
    basis = np.column_stack((ink, stain))
    solution, _, rank, _ = np.linalg.lstsq(basis, np.eye(COLOR_PLANES), rcond=None)
    if rank < basis.shape[1]:
        err_msg = 'Choose non-white ink and stain samples with independent optical densities.'
        raise ValueError(err_msg)

    # Express the ink contribution in mean optical density so sample darkness cancels.
    alone = ink * ink.mean() / (ink @ ink)
    return solution[0] * ink.mean(), alone, float(alone @ stain)


class Dyes(ABC):
    """A calibrated model of the ink and the stains on a page, which tells the density the ink alone leaves on a pixel.

    The models differ only in how they part the ink from the stains, so the strips, the blend and the way back to
    reflectance are here once.
    """

    @abstractmethod
    def ink_density(self, density: Floats, *, bounded: bool = False) -> Floats:
        """Give the optical density the ink alone leaves on every pixel of a strip.

        :param density: BGR optical densities for one strip.
        :type density: Floats
        :param bounded: Limit each stain to one measured sample.
        :type bounded: bool
        :returns: Mean absorption due to the ink alone, never negative.
        :rtype: Floats
        """

    def separate(
        self, balanced: Samples, strength: float, *, background: Samples | Planes | None = None, bounded: bool = False
    ) -> Samples:
        """Remove the requested fraction of the stains, a strip at a time to bound the memory it takes.

        :param balanced: BGR image, corrected when no background is supplied.
        :type balanced: Samples
        :param strength: Fraction of the estimated stain density to remove: one removes the fitted stains, lesser
                         values keep part of them.
        :type strength: float
        :param background: Continuous illumination estimate if using the original scan.
        :type background: Samples | Planes | None
        :param bounded: Limit stain concentrations to the calibration samples.
        :type bounded: bool
        :returns: Grayscale reflectance including the retained ink.
        :rtype: Samples
        """
        result = np.empty(balanced.shape[:2], dtype=np.uint8)
        for top in range(0, len(result), _STRIP_ROWS):
            rows = slice(top, top + _STRIP_ROWS)
            density = np.asarray(_absorption(balanced, background, rows), dtype=np.float64)
            remaining = self.ink_density(density, bounded=bounded)
            if strength != FITTED_STAIN:
                mean = density.mean(axis=2)
                remaining = np.maximum(0, mean + strength * (remaining - mean))

            result[rows] = np.rint((WHITE + DARK_COUNT) * np.exp(-remaining) - DARK_COUNT)

        return result


class TwoDyes(Dyes):
    """A calibrated ink and one stain, solved by least squares with both concentrations kept nonnegative."""

    def __init__(self, ink: str, stain: str, paper: str = WHITE_PAPER_RGB) -> None:
        """Solve once for the ink with the stain present and for the ink alone.

        :param ink: Printing ink on that paper.
        :type ink: str
        :param stain: Stain colour on that paper.
        :type stain: str
        :param paper: Paper colour at the samples.
        :type paper: str
        :raises ValueError: If the samples cannot be separated.
        """
        both, alone, self._stain = ink_weights(sample=stain, ink_rgb=ink, paper=paper)
        self._weights = np.asarray([both])
        self._boundary = np.asarray([alone])
        # Grey ink absorbs alone what the mean of the channels does, so its bound needs no transform of its own. The
        # solve leaves its weights a rounding away from a third, and that rounding differs between machines
        self._neutral = np.allclose(self._boundary, 1 / COLOR_PLANES)

    @override
    def ink_density(self, density: Floats, *, bounded: bool = False) -> Floats:
        """Clamp the ink of every pixel between the least the fitted stain leaves and what the ink alone absorbs.

        :param density: BGR optical densities for one strip.
        :type density: Floats
        :param bounded: Limit the fitted stain to one measured sample.
        :type bounded: bool
        :returns: Mean absorption due to the ink alone.
        :rtype: Floats
        """
        ink = np.asarray(cv2.transform(density, self._weights), dtype=np.float64)
        upper = density.mean(axis=2) if self._neutral else np.asarray(cv2.transform(density, self._boundary))
        # If the stain coefficient is negative, the constrained optimum is ink alone. At the opposite bound, subtract
        # one whole stain sample before projecting the residual onto the nonnegative ink ray.
        lower = np.maximum(0, upper - self._stain) if bounded else 0
        return np.asarray(np.clip(ink, lower, upper), dtype=np.float64)


class ThreeDyes(Dyes):
    """A calibrated three-channel ink and two-stain model with nonnegative concentrations."""

    def __init__(self, ink: str, first: str, second: str, paper: str = WHITE_PAPER_RGB) -> None:
        """Factor the basis once and project the two stains orthogonally to the ink.

        :param ink: Printing ink on that paper.
        :type ink: str
        :param first: First stain colour.
        :type first: str
        :param second: Second stain colour.
        :type second: str
        :param paper: Paper colour at the samples.
        :type paper: str
        :raises ValueError: For linearly dependent optical densities.
        """
        basis = np.column_stack([_density_vector(rgb, paper) for rgb in (ink, first, second)])
        solution, _, rank, _ = np.linalg.lstsq(basis, np.eye(COLOR_PLANES), rcond=None)
        if rank != COLOR_PLANES:
            message = 'Choose ink and two stain colours with independent optical densities.'
            raise ValueError(message)

        # First leave the ink coefficient free. Eliminating it by orthogonal
        # projection leaves only a two-ray cone in the plane normal to the ink.
        axis = basis[:, 0]
        projection = axis / (axis @ axis)
        overlap = projection @ basis[:, 1:]
        a, b = (basis[:, 1:] - np.outer(axis, overlap)).T

        self._a_from_b = float((a @ b) / (a @ a))
        self._b_from_a = float((a @ b) / (b @ b))
        self._ink_cost = overlap * axis.mean()

        # A single transform gives the ink-only projection and the two
        # unrestricted stain concentrations (unchanged by elimination).
        solution[0] = projection * axis.mean()
        self._weights = solution

    @override
    def ink_density(self, density: Floats, *, bounded: bool = False) -> Floats:
        """Select the closest feasible optical-density projection for every pixel.

        :param density: BGR optical densities for one strip.
        :type density: Floats
        :param bounded: Limit each stain to one measured sample.
        :type bounded: bool
        :returns: Mean absorption due to the ink alone.
        :rtype: Floats
        """
        ink, a, b = cv2.split(cv2.transform(density, self._weights))

        # Eliminate one coordinate at a time. With a free first coordinate,
        # the second is the unrestricted value clipped to its interval.
        # Transfer its excess onto the first ray. Convexity then lets us
        # clip the first coordinate too. Reverse the roles for the second.
        if bounded:
            first = np.clip(a + self._a_from_b * (b - np.clip(b, 0, 1)), 0, 1)
            second = np.clip(b + self._b_from_a * (a - np.clip(a, 0, 1)), 0, 1)
        else:
            first = np.maximum(0, a + self._a_from_b * np.minimum(b, 0))
            second = np.maximum(0, b + self._b_from_a * np.minimum(a, 0))

        # The loss minimised over nonnegative stains is convex in ink.
        # A negative minimiser therefore moves to zero when constrained.
        return np.maximum(0, ink - self._ink_cost[0] * first - self._ink_cost[1] * second)


@lru_cache
def three_dyes(ink: str, first: str, second: str, paper: str) -> ThreeDyes:
    """Reuse the same read-only projection matrices across validation and book pages.

    :param ink: Ink sample.
    :type ink: str
    :param first: First stain.
    :type first: str
    :param second: Second stain.
    :type second: str
    :param paper: Colour of the substrate.
    :type paper: str
    :returns: Calibrated projections.
    :rtype: ThreeDyes
    """
    return ThreeDyes(ink, first, second, paper)
