"""Combine scan resolution and type measurements for book sizing and final placement.

Both passes share the same uniform scale. DPI conversion is independent of the limit on type correction.
"""

from attrs import frozen

from bookreviver.domain.stages import ReviewReason

# An explicit failed reference differs from the absence of a Text size step.
NO_MEASUREMENT = 0.0

# The change of size, in percent of the target line height, that a page may be brought through, as the step starts with
DEFAULT_MAX_SCALE_CHANGE: float = 25.0
PERCENT: float = 100.0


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
