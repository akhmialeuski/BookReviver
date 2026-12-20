"""Compare two versions of the same thresholded text using local Tesseract evidence."""

from typing import TYPE_CHECKING

import numpy as np
from attrs import frozen
from PIL import Image

from bookreviver.plugins.cleanup.thresholds import InkMask
from bookreviver.plugins.kit.tess import tesseract

if TYPE_CHECKING:
    from numpy.typing import NDArray
    from tesserocr import PyTessBaseAPI

    from bookreviver.domain.step_settings import OcrLanguage
    from bookreviver.ports.processing import ProcessorSettings


@frozen
class Reading:
    """Mean word confidence and alphanumeric character count, without retaining page text.

    :ivar confidence: Mean confidence of the words Tesseract read, in percent.
    :ivar characters: How many letters and digits it read.
    """

    confidence: int
    characters: int

    @classmethod
    def measure(cls, engine: PyTessBaseAPI, ink: NDArray[np.bool_]) -> Reading:
        """Recognize one binary candidate in the book language.

        :param engine: Tesseract instance local to the comparison.
        :type engine: PyTessBaseAPI
        :param ink: Candidate without illustrations or artificial margins.
        :type ink: NDArray[np.bool_]
        :returns: Recognition evidence for the text layer.
        :rtype: Reading
        """
        # Both candidates are already binary. Pass bilevel pixels without
        # dithering and discard adaptive data learned from the other candidate.
        engine.ClearAdaptiveClassifier()
        page = Image.fromarray(InkMask.paint(ink=ink)).convert('1', dither=Image.Dither.NONE)
        engine.SetImage(page)
        text = engine.GetUTF8Text() or ''
        return cls(confidence=engine.MeanTextConf(), characters=sum(c.isalnum() for c in text))


@frozen
class SmoothingCheck:
    """Auditable decision on the text layer before any local stain recovery.

    :ivar original: The reading of the ink before its edges were smoothed.
    :ivar smoothed: The reading of the ink after its edges were smoothed.
    :ivar accepted: Whether the smoothed ink is kept.
    """

    original: Reading
    smoothed: Reading
    accepted: bool

    @classmethod
    def compare(cls, original: Reading, smoothed: Reading) -> SmoothingCheck:
        """Require strictly higher confidence without reducing recognised print.

        :param original: Evidence before edge smoothing.
        :type original: Reading
        :param smoothed: Evidence after edge smoothing.
        :type smoothed: Reading
        :returns: A tie, empty recognition or loss of characters retains the unsmoothed layer.
        :rtype: SmoothingCheck
        """
        # Mean confidence alone can rise when the most difficult words
        # disappear. Character coverage must not regress on the same crop.
        accepted = (
            smoothed.characters > 0
            and smoothed.characters >= original.characters
            and smoothed.confidence > original.confidence
        )
        return cls(original=original, smoothed=smoothed, accepted=accepted)


def check_smoothing(
    original: NDArray[np.bool_],
    smoothed: NDArray[np.bool_],
    picture: NDArray[np.bool_] | None,
    settings: ProcessorSettings | None,
    language: OcrLanguage,
) -> SmoothingCheck | None:
    """Evaluate only visible text on the same scan for both candidates.

    :param original: Thresholded text with the requested stroke thickness.
    :type original: NDArray[np.bool_]
    :param smoothed: Smoothed variant at that same thickness.
    :type smoothed: NDArray[np.bool_]
    :param picture: Final protected picture mask on the scan.
    :type picture: NDArray[np.bool_] | None
    :param settings: Location of the OCR weights.
    :type settings: ProcessorSettings | None
    :param language: Tesseract trained language.
    :type language: OcrLanguage
    :returns: Comparison or None if there is no visible difference.
    :rtype: SmoothingCheck | None
    """
    if picture is not None:
        visible = ~picture
        original = np.logical_and(original, visible)
        smoothed = np.logical_and(smoothed, visible)
    if np.array_equal(original, smoothed):
        return None
    with tesseract(settings=settings, language=language) as engine:
        before = Reading.measure(engine=engine, ink=original)
        after = Reading.measure(engine=engine, ink=smoothed)
    return SmoothingCheck.compare(original=before, smoothed=after)
