"""Separate a measured printing ink from one measured stain on paper normalised to white.

Beer-Lambert attenuation gives a linear model in optical density. Scanner RGB is an approximation to
reflectance, so use a sample from the same scan. The samples must have independent density vectors.
"""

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
