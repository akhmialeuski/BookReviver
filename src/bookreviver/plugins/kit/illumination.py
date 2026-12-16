"""Morphological flat-field correction on grayscale and colour originals."""

from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.plugins.kit.cv_image import WHITE, odd_size

if TYPE_CHECKING:
    from bookreviver.plugins.kit.cv_image import Samples


def paper_field(image: Samples, span: float, *, edge_ink: bool = False) -> Samples:
    """Estimate the local paper colour without brightening the estimated edge of a gutter.

    :param edge_ink: Restrict both morphological passes to observed samples on tightly cropped pages.
    :type edge_ink: bool
    :param image: Original grayscale or BGR samples.
    :type image: Samples
    :param span: Width covering an ink stroke in raster pixels.
    :type span: float
    :returns: Per-channel illumination envelope.
    :rtype: Samples
    """
    # Closing = local maximum followed by local minimum. The minimum at a border needs
    # maxima *outside* the image. Replicating the dilated edge instead of the input edge
    # would raise the envelope there, leaving a dark band after division.
    height, width = image.shape[:2]
    radius = odd_size(span) // 2
    # A window wider than the image can only add copies of already present edge samples.
    dx, dy = min(radius, width - 1), min(radius, height - 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2 * dx + 1, 2 * dy + 1))
    if edge_ink:
        # OpenCV's default morphology border is neutral for each operation.
        # A cropped stroke therefore ends at the sheet boundary instead of
        # being replicated indefinitely and mistaken for a broad shadow.
        return np.asarray(cv2.morphologyEx(image, cv2.MORPH_CLOSE, kernel), dtype=np.uint8)
    padded = cv2.copyMakeBorder(image, dy, dy, dx, dx, cv2.BORDER_REPLICATE)
    closed = cv2.morphologyEx(padded, cv2.MORPH_CLOSE, kernel)
    return np.asarray(closed[dy : dy + height, dx : dx + width], dtype=np.uint8)


def flatten_light(image: Samples, span: float) -> Samples:
    """Divide out multiplicative shading before stain separation or thresholding.

    :param image: Scan before thresholding.
    :type image: Samples
    :param span: Width of the closing window.
    :type span: float
    :returns: Reflectance on white paper, preserving zero-valued ink.
    :rtype: Samples
    """
    background = paper_field(image, span)
    return np.asarray(cv2.divide(image, np.maximum(background, 1), scale=WHITE), dtype=np.uint8)
