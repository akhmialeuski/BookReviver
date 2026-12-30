"""Combine scan resolution and type measurements into the one scale of the type of a page.

``geometry.text_size`` measures the type of a page and decides the factor, and ``geometry.normalize`` applies it in the
same resampling that places the page, so the strokes are interpolated once. The pages of a book are compared at one
resolution: ``BookType`` takes the median of what the pages measured, which is the target a run lays over the step
where its parameters leave it at 0, and ``TypeTarget`` brings one page to it. DPI conversion is independent of the
limit on type correction.
"""

import statistics
from typing import TYPE_CHECKING

from attrs import evolve, frozen

from bookreviver.domain.labels import LabeledStrEnum
from bookreviver.domain.stages import ReviewReason

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.metadata import MetadataMap

# An explicit failed reference differs from the absence of a Text size step.
NO_MEASUREMENT = 0.0

# The change of size, in percent of the target line height, that a page may be brought through, as the step starts with
DEFAULT_MAX_SCALE_CHANGE: float = 25.0
PERCENT: float = 100.0


class TypeParam(LabeledStrEnum):
    """Names of the parameters of the step ``geometry.text_size`` that set the scale of the type of a page."""

    BOOK_DPI = 'book_dpi', 'Resolution of the finished book'
    LETTER_HEIGHT = 'letter_height', 'Height of body type in output pixels'
    KEEP_TYPE = 'keep_type', 'Keep the physical type size of this page'
    LINE_HEIGHT = 'line_height', 'Distance between the lines of text, in pixels'
    MAX_SCALE_CHANGE = 'max_scale_change', 'Largest change of the size of the text, in percent'
    METHOD = 'method', 'How the type of the page is measured'


class TypeMethod(LabeledStrEnum):
    """How ``geometry.text_size`` measures the type of a page."""

    # Tesseract reads the reference characters in the body text
    LETTERS = 'letters', 'Reference characters'
    # The height of the ink of the block and the distance between its lines, without recognition
    LINES = 'lines', 'Lines of text'


def scale_factor(measured: float, wanted: float, max_change: float) -> float | None:
    """Work out the factor that brings the line height of a box to the target, or tell that the page is left as it is.

    A line height that is farther from the target than ``max_change`` percent of the target is not scaled, and a line
    height exactly ``max_change`` percent away still is.

    :param measured: Distance between the lines of the box, in pixels, more than zero.
    :type measured: float
    :param wanted: The target distance between the lines, in pixels, more than zero.
    :type wanted: float
    :param max_change: How far the line height may be from the target, in percent of the target.
    :type max_change: float
    :returns: The factor to scale the box by, or None when the page is too far from the target to be scaled.
    :rtype: float | None
    """
    # How far the text of the page is from the size of the book, as a share of the size of the book
    if abs(measured - wanted) / wanted * PERCENT > max_change:
        return None
    return wanted / measured


@frozen(kw_only=True)
class TypeTarget:
    """A physical scale followed by an optional correction for the measured type size.

    :ivar dpi: Resolution of the book, or zero when the pages are not brought to one.
    :ivar letters: Height of the reference letter in pixels of the book, or zero to go by the line height.
    :ivar pitch: Distance between the lines in pixels of the book, or zero when the book has none.
    :ivar limit: How far the type of a page may be from the target, in percent of the target, before it is left for
                 review.
    """

    dpi: float
    letters: float
    pitch: float
    limit: float

    def resolution(self, source: float) -> float:
        """Convert input pixels to book pixels without imposing a limit intended for type differences.

        :param source: Input resolution, zero if unknown.
        :type source: float
        :returns: Uniform DPI conversion.
        :rtype: float
        """
        return self.dpi / source if self.dpi and source > 0 else 1.0

    def factor(
        self, source: float, letters: float, pitch: float, *, keep: bool, match: bool = False
    ) -> tuple[float, ReviewReason | None]:
        """Compose the two similarities before sampling, so small strokes are interpolated only once.

        :param source: Scan resolution, zero if unknown.
        :type source: float
        :param letters: Measured height of the type or zero.
        :type letters: float
        :param pitch: Measured line spacing or zero.
        :type pitch: float
        :param keep: Preserve the physical type size of a special page.
        :type keep: bool
        :param match: Trust a measured reference character over an unreliable resolution tag.
        :type match: bool
        :returns: Uniform scale and an optional request to inspect the type.
        :rtype: tuple[float, ReviewReason | None]
        """
        base = self.resolution(source=source)
        measured, wanted = (letters, self.letters) if self.letters else (pitch, self.pitch)

        if keep or not wanted:
            return base, None
        if measured <= 0:
            return base, ReviewReason.LOW_CONFIDENCE
        if match and self.letters:
            return wanted / measured, None

        correction = scale_factor(measured=measured * base, wanted=wanted, max_change=self.limit)
        if correction is None:
            return base, ReviewReason.TEXT_SIZE

        return wanted / measured, None


@frozen(kw_only=True)
class TypeSample:
    """What the step measured of the type of one page, in the pixels of the page it read.

    :ivar letters: Height of the reference letter, or zero when the step measured none.
    :ivar line_height: Distance between the lines, or zero when the page has none.
    :ivar dpi: Resolution of the page, or None when it has none.
    :ivar keep_type: Whether the page keeps the physical size of its type, which leaves it out of the medians.
    :ivar match: Whether the letter is trusted over the resolution the scan recorded.
    :ivar corrected: Whether the resolution of the page was corrected by hand.
    """

    letters: float = 0.0
    line_height: float = 0.0
    dpi: float | None = None
    keep_type: bool = False
    match: bool = False
    corrected: bool = False

    @property
    def calibrated_dpi(self) -> float | None:
        """A manual correction or a scanner tag that has not been rejected, which sets the physical scale."""
        return self.dpi if self.corrected or not self.match else None

    def fitted(self, target: TypeTarget) -> TypeFit:
        """Bring the page to the type of the book, by the one rule a run of the step and a measure of the book follow.

        :param target: The type of the book, with the limit of the step that measured the page.
        :type target: TypeTarget
        :returns: The factor of the page, the resolution it brings the page to, and whether the page is a page of text.
        :rtype: TypeFit
        """
        source = self.calibrated_dpi or 0.0
        factor, review = target.factor(
            source=source, letters=self.letters, pitch=self.line_height, keep=self.keep_type, match=self.match
        )
        return TypeFit(
            factor=factor,
            dpi=target.dpi or source * factor,
            body=review is None and not self.keep_type and bool(self.letters or self.line_height),
            review=review,
        )


@frozen(kw_only=True)
class TypeFit:
    """The factor one page is brought to the type of the book by, and what it makes of the page.

    :ivar factor: The factor Margins scales the page by.
    :ivar dpi: The resolution of the page after the factor, or zero when neither the book nor the scan has one.
    :ivar body: Whether the type of the page is the body type of the book, which makes the page a page of text.
    :ivar review: Why the page needs a look, or None.
    """

    factor: float
    dpi: float
    body: bool
    review: ReviewReason | None = None


@frozen(kw_only=True)
class TypeSetting:
    """The type targets one page was brought to, which a run of some pages keeps for the rest of the book.

    :ivar dpi: Resolution of the book, or zero when the pages are not brought to one.
    :ivar letters: Height of the reference letter in pixels of the book, or zero.
    :ivar line_height: Distance between the lines in pixels of the book, or zero.
    """

    dpi: float = 0.0
    letters: float = 0.0
    line_height: float = 0.0


class BookType:
    """Works the targets of the type of a book out of what the pages measured, every page of text with one vote."""

    def __init__(self, samples: Sequence[TypeSample]) -> None:
        """Take the measures of the pages of a book.

        :param samples: What the step measured on each page, empty for a run that keeps the targets of the book.
        :type samples: Sequence[TypeSample]
        """
        self._samples = samples
        dpis = [dpi for sample in samples if (dpi := sample.calibrated_dpi)]
        self._dpi = statistics.median(dpis) if dpis else 0.0

    def _median(self, dpi: float, *, pitch: bool, letters: float = 0.0) -> float:
        """Compare lengths in one unit, preferring physically calibrated pages.

        :param dpi: Common book resolution.
        :type dpi: float
        :param pitch: Measure line spacing instead of letter height.
        :type pitch: bool
        :param letters: Available reference height in book pixels.
        :type letters: float
        :returns: Median of the best available comparable measurements.
        :rtype: float
        """
        calibrated: list[float] = []
        matched: list[float] = []
        raw: list[float] = []

        for sample in self._samples:
            value = sample.line_height if pitch else sample.letters
            if sample.keep_type or not value:
                continue

            if dpi and (source := sample.calibrated_dpi):
                calibrated.append(value * dpi / source)
            elif pitch and letters and sample.letters and sample.match:
                # Similarity preserves the ratio of pitch to glyph height. A
                # discarded DPI tag must not re-enter through the line spacing.
                matched.append(value * letters / sample.letters)
            else:
                raw.append(value)

        values = calibrated or matched or raw
        return statistics.median(values) if values else 0.0

    def target(self, current: MetadataMap, held: TypeSetting | None = None) -> TypeTarget:
        """Compare physical type sizes before computing either median.

        :param current: The parameters of the step, whose resolution set by hand is the one of the book.
        :type current: MetadataMap
        :param held: The targets the other pages of the book were brought to, during a run of some pages.
        :type held: TypeSetting | None
        :returns: The common scale of the book.
        :rtype: TypeTarget
        """
        dpi = float(current.get(TypeParam.BOOK_DPI, 0)) or (held.dpi if held else self._dpi)

        # A retained plate can establish the DPI but its recipe cannot supply letter heights or leading for the
        # selected text pages.
        if held and (held.letters or held.line_height):
            letters, pitch = held.letters, held.line_height
        else:
            letters = self._median(dpi, pitch=False)
            pitch = self._median(dpi, pitch=True, letters=letters)

        return TypeTarget(
            dpi=dpi,
            pitch=round(pitch, 1),
            letters=round(letters, 1),
            limit=float(current.get(TypeParam.MAX_SCALE_CHANGE, DEFAULT_MAX_SCALE_CHANGE)),
        )

    def settings(self, current: MetadataMap, held: TypeSetting | None = None) -> dict[str, float]:
        """Give the targets of the book as parameters of the step, leaving out the unknown ones.

        A target set by hand stays, since the step brings the pages to it, and a line height set by hand suppresses the
        automatic letter height, as the step goes by the letter first.

        :param current: The parameters of the step.
        :type current: MetadataMap
        :param held: The targets the other pages of the book were brought to, during a run of some pages.
        :type held: TypeSetting | None
        :returns: The nonzero resolution, letter height and line height, by the name of the parameter of each.
        :rtype: dict[str, float]
        """
        target = self.target(current, held)
        pitch = float(current.get(TypeParam.LINE_HEIGHT, 0))
        letters = float(current.get(TypeParam.LETTER_HEIGHT, 0))
        target = evolve(target, pitch=pitch or target.pitch, letters=letters or (0.0 if pitch else target.letters))
        fields = {
            TypeParam.LINE_HEIGHT: target.pitch,
            TypeParam.BOOK_DPI: target.dpi,
            TypeParam.LETTER_HEIGHT: target.letters,
        }
        return {key.value: value for key, value in fields.items() if value}
