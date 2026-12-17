"""Separate a measured printing ink from one or two measured stains on paper normalised to white.

Beer-Lambert attenuation gives a linear model in optical density. Scanner RGB is an approximation to
reflectance, so use a sample from the same scan. The samples must have independent density vectors.
"""

from itertools import combinations
from typing import TYPE_CHECKING, Final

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


class ThreeDyes:
    """A calibrated three-channel ink and two-stain model with nonnegative concentrations."""

    def __init__(self, ink: str, first: str, second: str) -> None:
        """Prepare all active subsets once for the entire image.

        :param ink: Printing ink on corrected white paper.
        :type ink: str
        :param first: First stain colour.
        :type first: str
        :param second: Second stain colour.
        :type second: str
        :raises ValueError: For linearly dependent optical densities.
        """
        basis = np.column_stack([_density_vector(rgb) for rgb in (ink, first, second)])
        if np.linalg.matrix_rank(basis) != COLOR_PLANES:
            message = 'Choose ink and two stain colours with independent optical densities.'
            raise ValueError(message)
        self._ink_mean = float(basis[:, 0].mean())
        self._faces: list[tuple[Floats, Floats]] = []
        identity = np.eye(COLOR_PLANES)
        for count in range(COLOR_PLANES, 0, -1):
            for active in combinations(range(COLOR_PLANES), count):
                # The NNLS optimum solves ordinary least squares on its nonzero
                # coordinates. RGB has only seven nonempty subsets. Factor each
                # once by SVD and apply the projections in parallel to all pixels.
                weights = np.zeros_like(identity)
                solution, *_ = np.linalg.lstsq(basis[:, active], identity, rcond=None)
                weights[list(active)] = solution
                self._faces.append((weights, identity - basis @ weights))

    def ink_density(self, density: Floats) -> Floats:
        """Select the closest feasible optical-density projection for every pixel.

        :param density: BGR optical densities for one strip.
        :type density: Floats
        :returns: Mean absorption due to the ink alone.
        :rtype: Floats
        """
        # The empty subset is the origin. On each face negative concentrations
        # are infeasible, so its boundary is considered on a smaller face instead.
        best = np.einsum('ijk,ijk->ij', density, density)
        ink = np.zeros(density.shape[:2], dtype=np.float64)
        for weights, residual in self._faces:
            coefficients = cv2.transform(density, weights)
            difference = cv2.transform(density, residual)
            error = np.einsum('ijk,ijk->ij', difference, difference)
            use = (error < best) & (coefficients >= 0).all(axis=2)
            np.copyto(best, error, where=use)
            np.copyto(ink, coefficients[..., 0], where=use)
        return ink * self._ink_mean

    def separate(self, balanced: Samples, strength: float) -> Samples:
        """Remove the requested fraction of both stains with bounded temporary storage.

        :param balanced: Corrected BGR image.
        :type balanced: Samples
        :param strength: Fraction of the estimated stain density to remove.
        :type strength: float
        :returns: Grayscale reflectance including the retained ink.
        :rtype: Samples
        """
        result = np.empty(balanced.shape[:2], dtype=np.uint8)
        for top in range(0, len(result), _STRIP_ROWS):
            rows = slice(top, top + _STRIP_ROWS)
            density = np.asarray(cv2.LUT(balanced[rows], _DENSITY), dtype=np.float64)
            mean = density.mean(axis=2)
            remaining = np.maximum(0, mean + strength * (self.ink_density(density) - mean))
            result[rows] = np.rint((WHITE + DARK_COUNT) * np.exp(-remaining) - DARK_COUNT)
        return result


def separate_ink(balanced: Samples, sample: str, ink_rgb: str, strength: float) -> Samples:
    """Estimate ink by nonnegative least squares, processing strips to bound working memory.

    :param balanced: BGR scan divided by its estimated paper colour.
    :type balanced: Samples
    :param sample: Colour of the stain on white.
    :type sample: str
    :param ink_rgb: Reference colour of the printing ink on white paper.
    :type ink_rgb: str
    :param strength: One removes the fitted stain, lesser values keep part of it.
    :type strength: float
    :returns: Grayscale reflectance of the remaining ink.
    :rtype: Samples
    """
    both, alone = ink_weights(sample=sample, ink_rgb=ink_rgb)
    weights = np.asarray([both], dtype=np.float32)
    boundary = np.asarray([alone], dtype=np.float32)
    average = np.full_like(weights, 1 / COLOR_PLANES)
    neutral = np.array_equal(boundary, average)
    result = np.empty(balanced.shape[:2], dtype=np.uint8)
    for top in range(0, len(result), _STRIP_ROWS):
        band = slice(top, top + _STRIP_ROWS)
        density = cv2.LUT(balanced[band], _DENSITY)
        ink = cv2.transform(density, weights)
        mean = cv2.transform(density, average)
        upper = mean if neutral else cv2.transform(density, boundary)
        # If the stain coefficient is negative, the constrained optimum is ink alone.
        # If the ink coefficient is negative, the optimum has zero ink. Clamp before blending.
        removed = mean - np.clip(ink, 0, upper)
        remaining = np.maximum(0, mean - strength * removed)
        result[band] = np.rint((WHITE + DARK_COUNT) * np.exp(-remaining) - DARK_COUNT)
    return result
