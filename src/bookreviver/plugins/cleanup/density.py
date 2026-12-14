"""Separate neutral ink from one measured stain on paper normalised to white.

Beer-Lambert attenuation gives a linear model in optical density. Scanner RGB is an approximation to
reflectance, so use a sample from the same scan. A grey stain cannot be separated from neutral ink.
"""

from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.plugins.kit.cv_image import COLOR_PLANES, WHITE

if TYPE_CHECKING:
    from bookreviver.plugins.kit.cv_image import Samples

# One count regularises black pixels. The table keeps logarithms out of the per-pixel loop.
_DENSITY = np.log((WHITE + 1) / (np.arange(WHITE + 1, dtype=np.float32) + 1))
_STRIP_ROWS: int = 256


def ink_weights(sample: str) -> tuple[float, ...]:
    """Compute the least squares weights that remove the stain and pass neutral ink unchanged.

    :param sample: Stain colour on white paper as #RRGGBB.
    :type sample: str
    :returns: Weights for the blue, green and red densities.
    :rtype: tuple[float, ...]
    :raises ValueError: If the sample is indistinguishable from neutral ink.
    """
    stain = _DENSITY[list(reversed(bytes.fromhex(sample[1:])))].astype(np.float64)
    centred = stain - stain.mean()
    variance = float(centred @ centred)
    if variance == 0:
        err_msg = 'The stain sample must have a colour. Grey is indistinguishable from neutral ink.'
        raise ValueError(err_msg)
    # Eliminate the intercept in D = ink + amount * stain. The normal equation for amount is scalar.
    weights = 1 / COLOR_PLANES - centred * stain.mean() / variance
    return tuple(float(weight) for weight in weights)


def separate_ink(balanced: Samples, sample: str, strength: float) -> Samples:
    """Estimate the neutral part by nonnegative least squares, processing strips to bound working memory.

    :param balanced: BGR scan divided by its estimated paper colour.
    :type balanced: Samples
    :param sample: Colour of the stain on white.
    :type sample: str
    :param strength: One removes the fitted stain, lesser values keep part of it.
    :type strength: float
    :returns: Grayscale reflectance of the remaining ink.
    :rtype: Samples
    """
    weights = np.array([ink_weights(sample=sample)], dtype=np.float32)
    result = np.empty(balanced.shape[:2], dtype=np.uint8)
    for top in range(0, len(result), _STRIP_ROWS):
        band = slice(top, top + _STRIP_ROWS)
        density = cv2.LUT(balanced[band], _DENSITY)
        ink = cv2.transform(density, weights)
        mean = cv2.transform(density, np.full_like(weights, 1 / COLOR_PLANES))
        # If the stain coefficient is negative, the constrained optimum is neutral ink alone.
        # If the ink coefficient is negative, the optimum has zero ink. Clamp before blending.
        removed = mean - np.clip(ink, 0, mean)
        remaining = np.maximum(0, mean - strength * removed)
        result[band] = np.rint((WHITE + 1) * np.exp(-remaining) - 1)
    return result
