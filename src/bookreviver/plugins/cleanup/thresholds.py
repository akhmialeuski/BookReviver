"""Adaptive ink classifiers and post-threshold edge treatment."""

from typing import TYPE_CHECKING, ClassVar, Final

import cv2
import doxapy
import numpy as np

from bookreviver.domain.step_settings import BinarizationMethod
from bookreviver.plugins.cleanup.binarize_params import MIN_WINDOW_PX, THICKNESS_LIMIT
from bookreviver.plugins.cleanup.stroke_topology import preserve_strokes
from bookreviver.plugins.kit.base import METHOD_KEY
from bookreviver.plugins.kit.cv_image import BLACK, WHITE

if TYPE_CHECKING:
    from collections.abc import Iterator

    from numpy.typing import NDArray

    from bookreviver.plugins.cleanup.binarize_params import CommonParams
    from bookreviver.plugins.kit.cv_image import Floats, Samples

# How far the level the blurred ink is cut at moves across the span of the thickness slider
THICKNESS_REACH: float = 0.8
# The level the blurred ink is cut at when the strokes are left as they are
NEUTRAL_CUT: float = 0.5
# The blur in pixels of the scan that rounds the edge, and the one that only moves it, which is gentler so a thin
# stroke survives
SMOOTH_SIGMA_PX: float = 1.0
SHIFT_SIGMA_PX: float = 0.7
WINDOW_PARAM: Final[str] = 'window'
K_PARAM: Final[str] = 'k'
DUMP_MODE: Final[str] = 'json'
# The algorithm of Doxa that each method offered by the step is
ALGORITHMS: Final[dict[BinarizationMethod, doxapy.Binarization.Algorithms]] = {
    BinarizationMethod.SAUVOLA: doxapy.Binarization.Algorithms.SAUVOLA,
    BinarizationMethod.WOLF: doxapy.Binarization.Algorithms.WOLF,
    BinarizationMethod.ISAUVOLA: doxapy.Binarization.Algorithms.ISAUVOLA,
    BinarizationMethod.SU: doxapy.Binarization.Algorithms.SU,
    BinarizationMethod.GATOS: doxapy.Binarization.Algorithms.GATOS,
    BinarizationMethod.NICK: doxapy.Binarization.Algorithms.NICK,
    BinarizationMethod.BRADLEY: doxapy.Binarization.Algorithms.BRADLEY,
}


class InkMask:
    """Finds the ink of a gray page by a method of Doxa, and moves and rounds its edge.

    :ivar unsmoothed: The ink before its edges were smoothed, or None while they were not.
    """

    NEIGHBOURHOOD_KEYS: ClassVar[frozenset[str]] = frozenset({WINDOW_PARAM, K_PARAM})

    def __init__(self, gray: Samples, params: CommonParams, *, window_factor: float, sigma_factor: float) -> None:
        """Take the page and what the user asked of its ink.

        :param gray: Single-plane samples of the page.
        :type gray: Samples
        :param params: The parameters of the method that was chosen.
        :type params: CommonParams
        :param window_factor: Size of the page over the size of the scan, by which the window is multiplied.
        :type window_factor: float
        :param sigma_factor: Size of the page over the size of the scan, at least 1, by which the blur is multiplied.
        :type sigma_factor: float
        """
        self._gray = np.ascontiguousarray(gray)
        self._params = params
        self._window_factor = window_factor
        self._sigma_factor = sigma_factor
        self.unsmoothed: NDArray[np.bool_] | None = None

    @staticmethod
    def paint(ink: NDArray[np.bool_]) -> Samples:
        """Paint the ink black on white.

        :param ink: True where the pixel is ink.
        :type ink: NDArray[np.bool_]
        :returns: A plane of black and white samples.
        :rtype: Samples
        """
        return np.multiply(~ink, WHITE, dtype=np.uint8)

    def find(self, artwork: Samples | None = None) -> NDArray[np.bool_]:
        """Find the ink.

        :param artwork: Optional excluded samples in local classifiers.
        :type artwork: Samples | None
        :returns: True where the pixel is ink.
        :rtype: NDArray[np.bool_]
        """
        method = BinarizationMethod(self._params.model_dump(mode=DUMP_MODE)[METHOD_KEY])
        options = self._params.model_dump(mode=DUMP_MODE, include=set(self.NEIGHBOURHOOD_KEYS))

        if WINDOW_PARAM in options:
            options[WINDOW_PARAM] = max(MIN_WINDOW_PX, round(options[WINDOW_PARAM] * self._window_factor))

        if artwork is not None:
            window = MaskedWindow(self._gray, artwork, options[WINDOW_PARAM])
            return self.finish(window.classify(method, options.get(K_PARAM, 0)), artwork)

        binarization = doxapy.Binarization(ALGORITHMS[method])
        binarization.initialize(self._gray)
        binary = np.empty_like(self._gray)
        binarization.to_binary(binary, options)

        return self.finish(binary == BLACK)

    def otsu(self, selection: Samples | None, *, artwork: Samples | None = None) -> tuple[float, NDArray[np.bool_]]:
        """Calculate a single threshold from the selected histogram and apply it across the page.

        :param selection: Nonzero pixels vote in the histogram, or None for the whole scan.
        :type selection: Samples | None
        :param artwork: Picture mask excluded from stroke smoothing and thickness adjustment.
        :type artwork: Samples | None
        :returns: The actual threshold and the edge-treated text.
        :rtype: tuple[float, NDArray[np.bool_]]
        """
        # Otsu maximises between-class variance. A large dark illustration can otherwise
        # form that second class by itself and leave faint strokes in the paper class.
        flags = cv2.THRESH_BINARY | cv2.THRESH_OTSU

        if selection is not None:
            # A constant or empty frame admits no split into two nonempty
            # classes. Measure all exposed paper to include captions outside
            # the frame, without letting the plate vote in their threshold.
            low, high, _, _ = cv2.minMaxLoc(self._gray, mask=selection)
            if low == high:
                selection = None if artwork is None else np.asarray(artwork == 0, dtype=np.uint8)

        if selection is None:
            threshold, binary = cv2.threshold(self._gray, BLACK, WHITE, flags)
            ink = binary == BLACK
        else:
            threshold, _ = cv2.thresholdWithMask(self._gray, np.empty_like(self._gray), selection, BLACK, WHITE, flags)
            # The frame limits measurement only. Keep marginalia outside it.
            ink = self._gray <= threshold

        if artwork is not None:
            # The numerator of normalised Gaussian convolution must have the
            # same support as its denominator. Marginal text remains eligible.
            ink[artwork != 0] = False

        return float(threshold), self.finish(np.asarray(ink, dtype=np.bool_), artwork)

    def finish(self, ink: NDArray[np.bool_], artwork: Samples | None = None) -> NDArray[np.bool_]:
        """Apply the same requested edge treatment to all classifiers.

        :param ink: Predicted ink mask.
        :type ink: NDArray[np.bool_]
        :param artwork: Pixels excluded from edge smoothing.
        :type artwork: Samples | None
        :returns: Ink after optional edge shifts and smoothing.
        :rtype: NDArray[np.bool_]
        """
        # Both variants share classifier output, even for neural inference.
        # Hold stroke thickness constant so only smoothing changes.
        self.unsmoothed = None
        if self._params.smooth and self._params.verify_smoothing:
            self.unsmoothed = self._edges(ink=ink, artwork=artwork, smooth=False)
        return self._edges(ink=ink, artwork=artwork, smooth=self._params.smooth)

    def _edges(self, ink: NDArray[np.bool_], artwork: Samples | None, *, smooth: bool) -> NDArray[np.bool_]:
        """Apply one edge policy to the shared classifier mask.

        :param ink: Classifier result.
        :type ink: NDArray[np.bool_]
        :param artwork: Mask of excluded artwork.
        :type artwork: Samples | None
        :param smooth: Whether to smooth this variant.
        :type smooth: bool
        :returns: Adjusted ink.
        :rtype: NDArray[np.bool_]
        """
        if self._params.thickness == 0 and not smooth:
            return ink

        sigma = (SMOOTH_SIGMA_PX if smooth else SHIFT_SIGMA_PX) * self._sigma_factor
        soft = cv2.GaussianBlur(ink.astype(np.float32), (0, 0), sigma)

        if artwork is not None:
            # Normalised Gaussian convolution excludes the missing side of a stroke.
            mass = cv2.GaussianBlur((artwork == 0).astype(np.float32), (0, 0), sigma)
            np.divide(soft, mass, out=soft, where=mass > 0)

        cut = NEUTRAL_CUT - NEUTRAL_CUT * THICKNESS_REACH * self._params.thickness / THICKNESS_LIMIT
        proposed = np.asarray(soft > cut, dtype=np.bool_)

        if smooth and self._params.preserve_strokes:
            if artwork is not None:
                proposed[artwork != 0] = False
            return preserve_strokes(ink=ink, proposed=proposed)

        return proposed


# Doxa v0.9.9 uses the midpoint of the 8-bit range for Sauvola
# and a 15 percent drop from the local mean for Bradley.
SAUVOLA_RANGE = (WHITE + 1) / 2
BRADLEY_DROP = 0.15
# Bound working memory for double-precision moments independently of sheet height.
STRIP_ROWS = 256


class MaskedWindow:
    """Local thresholds using OpenCV box sums over observed text pixels only.

    :ivar gray: Gray samples of the page.
    :ivar valid: One where a sample is text and may enter a window, zero under protected artwork.
    :ivar window: Side of the neighbourhood of each threshold, in pixels.
    """

    def __init__(self, gray: Samples, artwork: Samples, window: int) -> None:
        """Keep the scan and the validity mask in the same pixel grid.

        :param gray: Grayscale text input.
        :type gray: Samples
        :param artwork: Nonzero for protected artwork.
        :type artwork: Samples
        :param window: Side of the local neighbourhood.
        :type window: int
        """
        self.gray = gray
        self.valid = np.asarray(artwork == 0, dtype=np.uint8)
        self.window = window

    def _moments(self, *, variance: bool) -> Iterator[tuple[slice, Floats, Floats]]:
        """Yield the mean and optional standard deviation on complete neighbourhoods.

        :param variance: Compute the second moment for contrast-aware methods.
        :type variance: bool
        :returns: Strip, mean and standard deviation.
        :rtype: Iterator[tuple[slice, Floats, Floats]]
        """
        size = (self.window, self.window)
        # Match Doxa ChanCalc's asymmetric support for even window sizes.
        radius = self.window // 2
        anchor = (self.window - radius - 1,) * 2

        for top in range(0, len(self.gray), STRIP_ROWS):
            start = max(0, top - radius)
            stop = min(len(self.gray), top + STRIP_ROWS)
            area = slice(start, stop + radius)
            core = slice(top - start, stop - start)

            valid = self.valid[area]
            samples = self.gray[area] * valid

            # Constant zero outside the raster gives clipped windows. Empty
            # neighbourhoods occur only under artwork and never vote for ink.
            count = cv2.boxFilter(
                valid, cv2.CV_64F, size, anchor=anchor, normalize=False, borderType=cv2.BORDER_CONSTANT
            )[core]
            np.maximum(count, 1, out=count)

            mean = cv2.boxFilter(
                samples, cv2.CV_64F, size, anchor=anchor, normalize=False, borderType=cv2.BORDER_CONSTANT
            )[core]
            np.divide(mean, count, out=mean)

            if variance:
                moment = cv2.sqrBoxFilter(
                    samples, cv2.CV_64F, size, anchor=anchor, normalize=False, borderType=cv2.BORDER_CONSTANT
                )[core]
                deviation = np.sqrt(np.maximum(moment / count - mean * mean, 0))
            else:
                deviation = np.zeros_like(mean)

            yield slice(top, stop), np.asarray(mean, dtype=np.float64), np.asarray(deviation, dtype=np.float64)

    def classify(self, method: BinarizationMethod, k: float) -> NDArray[np.bool_]:
        """Apply the Doxa local criteria with the same mask for global Wolf statistics.

        :param method: Requested local formula.
        :type method: BinarizationMethod
        :param k: Contrast coefficient.
        :type k: float
        :raises ValueError: If a method does not support masked windows.
        :returns: Text foreground without picture pixels.
        :rtype: NDArray[np.bool_]
        """
        ink = np.zeros_like(self.gray, dtype=np.bool_)
        maximum = minimum = 0.0

        if method is BinarizationMethod.WOLF:
            # Wolf normalises by the maximum deviation over the whole page.
            # A first strip pass avoids storing a full page of float64 maps.
            minimum = cv2.minMaxLoc(self.gray, mask=self.valid)[0]
            maximum = max(
                float(np.max(std, where=self.valid[rows] != 0, initial=0.0))
                for rows, _, std in self._moments(variance=True)
            )
            if not maximum:
                return ink

        for rows, mean, std in self._moments(variance=method is not BinarizationMethod.BRADLEY):
            match method:
                case BinarizationMethod.SAUVOLA:
                    threshold = mean * (1 + k * (std / SAUVOLA_RANGE - 1))
                case BinarizationMethod.NICK:
                    threshold = mean + k * np.hypot(std, mean)
                case BinarizationMethod.WOLF:
                    threshold = mean - k * (1 - std / maximum) * (mean - minimum)
                case BinarizationMethod.BRADLEY:
                    threshold = mean * (1 - BRADLEY_DROP)
                case _:
                    msg = f'No masked local threshold for {method}.'
                    raise ValueError(msg)

            ink[rows] = (self.gray[rows] <= threshold) & (self.valid[rows] != 0)

        return ink
