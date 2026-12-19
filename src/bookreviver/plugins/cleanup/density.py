"""Separate a measured printing ink from one or two measured stains on paper normalised to white.

Beer-Lambert attenuation gives a linear model in optical density. Scanner RGB is an approximation to
reflectance, so use a sample from the same scan. The samples must have independent density vectors.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Final, override

import cv2
import numpy as np

from bookreviver.plugins.kit.cv_image import COLOR_PLANES, WHITE

if TYPE_CHECKING:
    from bookreviver.plugins.kit.cv_image import Floats, Samples

# One count added to every sample keeps the density of a black pixel finite, and the table of the density of every
# sample keeps the logarithm out of the loop over the pixels
DARK_COUNT: Final[int] = 1
_DENSITY: Final[Floats] = np.log((WHITE + DARK_COUNT) / (np.arange(WHITE + 1, dtype=np.float32) + DARK_COUNT))
# The rows of a strip of the page, which bound the memory the densities of one strip take
_STRIP_ROWS: Final[int] = 256
# Paper that is already white, beside which a swatch needs no correction
WHITE_PAPER_RGB: Final[str] = '#FFFFFF'
# The strength that removes the whole fitted stain, at which the density left is that of the ink alone
FITTED_STAIN: Final[float] = 1.0


def on_white(colour: str, paper: str, *, local: bool) -> str:
    """Apply the same flat-field correction to a measured swatch as to the scan.

    :param colour: Sample taken from the source scan.
    :type colour: str
    :param paper: Unprinted paper beside the sample.
    :type paper: str
    :param local: Use the local closing path with OpenCV rounding.
    :type local: bool
    :returns: Reference on white paper in RGB order.
    :rtype: str
    :raises ValueError: If a channel has no measurable paper reflectance.
    """
    if paper.upper() == WHITE_PAPER_RGB:
        return colour

    substrate = np.frombuffer(bytes.fromhex(paper[1:]), dtype=np.uint8)
    if not substrate.all():
        message = 'All paper channels must have positive reflectance.'
        raise ValueError(message)

    sample = np.frombuffer(bytes.fromhex(colour[1:]), dtype=np.uint8)
    # A channel-wise ratio cancels the paper tint and lighting shared by the
    # swatches. Match the quantisation of flatten_light or level_light exactly.
    if local:
        result = cv2.divide(sample.reshape(1, 1, -1), substrate.reshape(1, 1, -1), scale=WHITE)
    else:
        result = np.minimum(sample.astype(np.float32) * WHITE / substrate, WHITE).astype(np.uint8)

    return '#' + result.tobytes().hex()


def _density_vector(colour: str) -> Floats:
    """Convert a corrected RGB sample to a BGR column of optical densities.

    :param colour: Reference colour in #RRGGBB form.
    :type colour: str
    :returns: Optical densities in OpenCV channel order.
    :rtype: Floats
    """
    values = np.frombuffer(bytes.fromhex(colour[1:]), dtype=np.uint8)[::-1].astype(np.float64)
    return np.log((WHITE + DARK_COUNT) / (values + DARK_COUNT))


def ink_weights(sample: str, ink_rgb: str) -> tuple[Floats, Floats]:
    """Solve for ink with both absorbers present and with ink alone.

    :param sample: Stain colour on white paper as #RRGGBB.
    :type sample: str
    :param ink_rgb: A clean stroke on white paper as #RRGGBB.
    :type ink_rgb: str
    :returns: Linear forms for the unconstrained solution and its ink-only boundary.
    :rtype: tuple[Floats, Floats]
    :raises ValueError: If the samples cannot be separated.
    """
    ink = _density_vector(ink_rgb)
    stain = _density_vector(sample)
    # Solve once for all three colour channels. The SVD rank test rejects white samples and
    # proportional densities, including two greys, without a hand-picked colour distance.
    basis = np.column_stack((ink, stain))
    solution, _, rank, _ = np.linalg.lstsq(basis, np.eye(COLOR_PLANES), rcond=None)
    if rank < basis.shape[1]:
        err_msg = 'Choose non-white ink and stain samples with independent optical densities.'
        raise ValueError(err_msg)
    # Express the ink contribution in mean optical density so sample darkness cancels.
    return solution[0] * ink.mean(), ink * ink.mean() / (ink @ ink)


class Dyes(ABC):
    """A calibrated model of the ink and the stains on a page, which tells the density the ink alone leaves on a pixel.

    The models differ only in how they part the ink from the stains, so the strips, the blend and the way back to
    reflectance are here once.
    """

    @abstractmethod
    def ink_density(self, density: Floats) -> Floats:
        """Give the optical density the ink alone leaves on every pixel of a strip.

        :param density: BGR optical densities for one strip.
        :type density: Floats
        :returns: Mean absorption due to the ink alone, never negative.
        :rtype: Floats
        """

    def separate(self, balanced: Samples, strength: float) -> Samples:
        """Remove the requested fraction of the stains, a strip at a time to bound the memory it takes.

        :param balanced: BGR scan divided by its estimated paper colour.
        :type balanced: Samples
        :param strength: Fraction of the estimated stain density to remove: one removes the fitted stains, lesser
                         values keep part of them.
        :type strength: float
        :returns: Grayscale reflectance including the retained ink.
        :rtype: Samples
        """
        result = np.empty(balanced.shape[:2], dtype=np.uint8)
        for top in range(0, len(result), _STRIP_ROWS):
            rows = slice(top, top + _STRIP_ROWS)
            density = np.asarray(cv2.LUT(balanced[rows], _DENSITY), dtype=np.float64)
            remaining = self.ink_density(density)
            if strength != FITTED_STAIN:
                mean = density.mean(axis=2)
                remaining = np.maximum(0, mean + strength * (remaining - mean))

            result[rows] = np.rint((WHITE + DARK_COUNT) * np.exp(-remaining) - DARK_COUNT)

        return result


class TwoDyes(Dyes):
    """A calibrated ink and one stain, solved by least squares with both concentrations kept nonnegative."""

    def __init__(self, ink: str, stain: str) -> None:
        """Solve once for the ink with the stain present and for the ink alone.

        :param ink: Printing ink on corrected white paper.
        :type ink: str
        :param stain: Stain colour on corrected white paper.
        :type stain: str
        :raises ValueError: If the samples cannot be separated.
        """
        both, alone = ink_weights(sample=stain, ink_rgb=ink)
        self._weights = np.asarray([both])
        self._boundary = np.asarray([alone])
        # Grey ink absorbs alone what the mean of the channels does, so its bound needs no transform of its own. The
        # solve leaves its weights a rounding away from a third, and that rounding differs between machines
        self._neutral = np.allclose(self._boundary, 1 / COLOR_PLANES)

    @override
    def ink_density(self, density: Floats) -> Floats:
        """Clamp the ink of every pixel between none and what the ink alone would absorb.

        :param density: BGR optical densities for one strip.
        :type density: Floats
        :returns: Mean absorption due to the ink alone.
        :rtype: Floats
        """
        ink = np.asarray(cv2.transform(density, self._weights), dtype=np.float64)
        upper = density.mean(axis=2) if self._neutral else np.asarray(cv2.transform(density, self._boundary))
        # If the stain coefficient is negative, the constrained optimum is ink alone.
        # If the ink coefficient is negative, the optimum has zero ink.
        return np.clip(ink, 0, upper)


class ThreeDyes(Dyes):
    """A calibrated three-channel ink and two-stain model with nonnegative concentrations."""

    def __init__(self, ink: str, first: str, second: str) -> None:
        """Factor the basis once and project the two stains orthogonally to the ink.

        :param ink: Printing ink on corrected white paper.
        :type ink: str
        :param first: First stain colour.
        :type first: str
        :param second: Second stain colour.
        :type second: str
        :raises ValueError: For linearly dependent optical densities.
        """
        basis = np.column_stack([_density_vector(rgb) for rgb in (ink, first, second)])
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
    def ink_density(self, density: Floats) -> Floats:
        """Select the closest feasible optical-density projection for every pixel.

        :param density: BGR optical densities for one strip.
        :type density: Floats
        :returns: Mean absorption due to the ink alone.
        :rtype: Floats
        """
        ink, a, b = cv2.split(cv2.transform(density, self._weights))
        # In the projected plane a negative coordinate puts the optimum
        # on a bounding ray or at the origin. Transfer its projection onto
        # the other ray before clipping. This also handles obtuse cones.
        first = np.maximum(0, a + self._a_from_b * np.minimum(b, 0))
        second = np.maximum(0, b + self._b_from_a * np.minimum(a, 0))
        # The loss minimised over nonnegative stains is convex in ink.
        # A negative minimiser therefore moves to zero when constrained.
        return np.maximum(0, ink - self._ink_cost[0] * first - self._ink_cost[1] * second)
