"""Morphological flat-field correction on grayscale and colour originals."""

from typing import TYPE_CHECKING, Final

import cv2
import numpy as np

from bookreviver.plugins.kit.cv_image import BLACK, WHITE, odd_size

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.plugins.kit.cv_image import Samples

# One scanner level, the least light a pixel of paper is taken to reflect, so a black estimate never divides by zero
LEAST_LIGHT: Final[int] = 1


def close_paper(
    image: Samples | NDArray[np.float32], kernel: cv2.typing.MatLike, excluded: NDArray[np.bool_]
) -> cv2.typing.MatLike:
    """Restrict both extrema of a morphological closing to observed paper.

    :param image: Samples in scanner units.
    :type image: Samples | NDArray[np.float32]
    :param kernel: Structuring element for both extrema.
    :type kernel: cv2.typing.MatLike
    :param excluded: Centres outside the paper domain.
    :type excluded: NDArray[np.bool_]
    :returns: Closed light field on observed centres.
    :rtype: cv2.typing.MatLike
    """
    # Black is neutral for dilation and white for erosion. Masking the
    # intermediate maxima also prevents paint leaking through a thin border.
    observed = image.copy()
    observed[excluded] = BLACK
    peaks = cv2.dilate(observed, kernel)
    peaks[excluded] = WHITE
    return cv2.erode(peaks, kernel)


def paper_field(image: Samples, span: float, *, edge_ink: bool = False, protected: Samples | None = None) -> Samples:
    """Estimate the local paper colour without brightening the estimated edge of a gutter.

    :param image: Original grayscale or BGR samples.
    :type image: Samples
    :param span: Width covering an ink stroke in raster pixels.
    :type span: float
    :param edge_ink: Restrict both morphological passes to observed samples on tightly cropped pages.
    :type edge_ink: bool
    :param protected: Optional artwork mask, excluded from both extrema.
    :type protected: Samples | None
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

    if not edge_ink:
        image = np.asarray(cv2.copyMakeBorder(image, dy, dy, dx, dx, cv2.BORDER_REPLICATE), dtype=np.uint8)
        if protected is not None:
            protected = np.asarray(cv2.copyMakeBorder(protected, dy, dy, dx, dx, cv2.BORDER_REPLICATE), dtype=np.uint8)

    if protected is None:
        # OpenCV uses the neutral value for each extremum at the outer border.
        closed = cv2.morphologyEx(image, cv2.MORPH_CLOSE, kernel)
    else:
        closed = close_paper(image, kernel, protected != 0)

    if edge_ink:
        return np.asarray(closed, dtype=np.uint8)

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
    return divide_light(image, paper_field(image, span))


def divide_light(image: Samples, background: Samples | NDArray[np.float32]) -> Samples:
    """Divide a scan by the light of its paper, so the paper comes out white and the ink keeps its share of the light.

    :param image: Scan before thresholding.
    :type image: Samples
    :param background: The light of the paper at each pixel, as ``paper_field`` or a fit of the light estimates it.
    :type background: Samples | NDArray[np.float32]
    :returns: Reflectance on white paper, preserving zero-valued ink.
    :rtype: Samples
    """
    return np.asarray(cv2.divide(image, np.maximum(background, LEAST_LIGHT), scale=WHITE), dtype=np.uint8)
