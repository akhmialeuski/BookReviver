"""Tests for the rule that decides whether a page is scaled to the type of the book, and by what factor."""

import pytest

from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.text_scale import (
    BookType,
    TypeParam,
    TypeSample,
    TypeSetting,
    TypeTarget,
    scale_factor,
)

TARGET_PX: float = 20.0
LIMIT_PERCENT: float = 25.0
# A limit wide enough to bring a page a third below the target to it
WIDE_LIMIT_PERCENT: float = 50.0
# The line height of a book, a page a third below it, one exactly a quarter below and one just past that
BOOK_PITCH_PX: float = 30.0
FAR_PITCH_PX: float = 20.0
AT_LIMIT_PITCH_PX: float = 22.5
PAST_LIMIT_PITCH_PX: float = 22.4
# The resolution of the book and of a scan of it, a tag no scanner of print gives, and the letter of the book
BOOK_DPI: float = 300.0
SCAN_DPI: float = 600.0
WRONG_DPI: float = 72.0
BOOK_LETTER_PX: float = 20.0
# A line height the user gives, which differs from the one the pages measure
HAND_PITCH_PX: float = 36.0


class TestScaleFactor:
    """Tests for scale_factor(), with a target of 20 pixels and a limit of 25 percent, so 15 and 25 are at the limit."""

    @pytest.mark.parametrize(
        ('measured', 'factor'),
        [(20.0, 1.0), (16.0, 1.25), (25.0, 0.8), (15.0, 20.0 / 15.0)],
        ids=['on-target', 'smaller-within', 'larger-at-the-limit', 'smaller-at-the-limit'],
    )
    def test_a_line_height_up_to_the_limit_is_scaled_to_the_target(self, measured: float, factor: float) -> None:
        """Verify a line height as far from the target as the limit allows, or less, gets the factor to the target.

        :param measured: Line height of the page in pixels.
        :type measured: float
        :param factor: The factor that brings it to the target.
        :type factor: float
        """
        assert scale_factor(measured, TARGET_PX, LIMIT_PERCENT) == pytest.approx(factor)

    @pytest.mark.parametrize('far', [25.5, 14.5], ids=['larger-past-the-limit', 'smaller-past-the-limit'])
    def test_a_line_height_past_the_limit_is_left_as_it_is(self, far: float) -> None:
        """Verify a line height farther from the target than the limit gets no factor, so its page is not scaled.

        :param far: Line height of the page in pixels.
        :type far: float
        """
        assert scale_factor(far, TARGET_PX, LIMIT_PERCENT) is None

    def test_a_limit_of_zero_still_scales_a_page_on_the_target(self) -> None:
        """Verify a page on the target gets the factor 1 when the limit is zero."""
        assert scale_factor(TARGET_PX, TARGET_PX, 0.0) == pytest.approx(1.0)

    def test_a_limit_of_zero_leaves_a_page_off_the_target_as_it_is(self) -> None:
        """Verify a page off the target gets no factor when the limit is zero, since no change of size is allowed."""
        assert scale_factor(TARGET_PX + 0.5, TARGET_PX, 0.0) is None


class TestTypeTarget:
    """Tests for TypeTarget.factor, with a target line height of 30 pixels and a limit of 25 percent."""

    @pytest.mark.parametrize(
        ('pitch', 'limit', 'factor', 'reason'),
        [
            (FAR_PITCH_PX, LIMIT_PERCENT, 1.0, ReviewReason.TEXT_SIZE),
            (FAR_PITCH_PX, WIDE_LIMIT_PERCENT, BOOK_PITCH_PX / FAR_PITCH_PX, None),
            (AT_LIMIT_PITCH_PX, LIMIT_PERCENT, BOOK_PITCH_PX / AT_LIMIT_PITCH_PX, None),
            (PAST_LIMIT_PITCH_PX, LIMIT_PERCENT, 1.0, ReviewReason.TEXT_SIZE),
            (FAR_PITCH_PX, 0.0, 1.0, ReviewReason.TEXT_SIZE),
            (BOOK_PITCH_PX, 0.0, 1.0, None),
        ],
        ids=[
            'beyond-the-default-limit',
            'a-wider-limit',
            'exactly-at-the-limit',
            'just-past-the-limit',
            'no-change-allowed',
            'on-the-target-with-no-change-allowed',
        ],
    )
    def test_a_page_is_brought_to_the_target_within_the_limit(
        self, pitch: float, limit: float, factor: float, reason: ReviewReason | None
    ) -> None:
        """Verify a page is brought to the line height of the book only as far as the limit allows.

        :param pitch: Line height of the page in pixels.
        :type pitch: float
        :param limit: How far the type may be from the target, in percent.
        :type limit: float
        :param factor: The factor the page gets.
        :type factor: float
        :param reason: Why the page is left for review, or None.
        :type reason: ReviewReason | None
        """
        target = TypeTarget(dpi=0.0, letters=0.0, pitch=BOOK_PITCH_PX, limit=limit)

        assert target.factor(source=0.0, letters=0.0, pitch=pitch, keep=False) == (pytest.approx(factor), reason)

    def test_a_page_that_keeps_its_type_is_only_brought_to_the_resolution(self) -> None:
        """Verify a page that keeps its type is converted to the resolution of the book and no further."""
        target = TypeTarget(dpi=BOOK_DPI, letters=0.0, pitch=BOOK_PITCH_PX, limit=LIMIT_PERCENT)

        assert target.factor(source=SCAN_DPI, letters=0.0, pitch=FAR_PITCH_PX, keep=True) == (BOOK_DPI / SCAN_DPI, None)

    def test_a_page_without_a_measure_is_left_for_review(self) -> None:
        """Verify a page whose type was not measured keeps the resolution factor and asks to be looked at."""
        target = TypeTarget(dpi=0.0, letters=0.0, pitch=BOOK_PITCH_PX, limit=LIMIT_PERCENT)

        assert target.factor(source=0.0, letters=0.0, pitch=0.0, keep=False) == (1.0, ReviewReason.LOW_CONFIDENCE)

    def test_a_trusted_letter_is_brought_to_the_target_past_the_limit(self) -> None:
        """Verify a reference letter trusted over the resolution of the scan sets the factor whatever the limit."""
        target = TypeTarget(dpi=BOOK_DPI, letters=BOOK_LETTER_PX, pitch=0.0, limit=0.0)

        factor = target.factor(source=WRONG_DPI, letters=BOOK_LETTER_PX * 2, pitch=0.0, keep=False, match=True)

        assert factor == (0.5, None)


class TestBookType:
    """Tests for the resolution, the letter height and the line height BookType settles a book on."""

    def test_the_pages_are_compared_at_one_resolution(self) -> None:
        """Verify the medians are taken at the resolution of the book and leave out a page that keeps its type."""
        samples = [
            TypeSample(letters=20.0, line_height=36.0, dpi=300.0),
            TypeSample(letters=40.0, line_height=96.0, dpi=600.0),
            TypeSample(letters=9.0, line_height=16.0, dpi=300.0, keep_type=True),
        ]

        assert BookType(samples).settings({}) == {
            TypeParam.BOOK_DPI: BOOK_DPI,
            TypeParam.LETTER_HEIGHT: BOOK_LETTER_PX,
            TypeParam.LINE_HEIGHT: 42.0,
        }

    def test_a_run_of_some_pages_keeps_the_type_of_the_rest(self) -> None:
        """Verify the targets the other pages were brought to win over what the pages of the run measured."""
        held = TypeSetting(dpi=BOOK_DPI, letters=BOOK_LETTER_PX, line_height=42.0)
        single = BookType([TypeSample(letters=40.0, line_height=96.0, dpi=600.0)])

        assert single.target({}, held) == TypeTarget(
            dpi=BOOK_DPI, letters=BOOK_LETTER_PX, pitch=42.0, limit=LIMIT_PERCENT
        )

    def test_a_held_resolution_alone_lets_the_run_measure_the_type(self) -> None:
        """Verify a book whose other pages kept their type gives the run its resolution and nothing more."""
        single = BookType([TypeSample(letters=40.0, line_height=96.0, dpi=600.0)])

        target = single.target({}, TypeSetting(dpi=BOOK_DPI))

        assert (target.dpi, target.letters, target.pitch) == (BOOK_DPI, BOOK_LETTER_PX, 48.0)

    def test_uncalibrated_scans_cannot_move_a_known_physical_reference(self) -> None:
        """Verify only calibrated pages establish the type and the resolution when one is available."""
        known = TypeSample(letters=20.0, dpi=300.0)
        wrong = TypeSample(letters=40.0, dpi=WRONG_DPI, match=True)
        unknown = TypeSample(letters=40.0, match=True)

        assert BookType([known, wrong, unknown]).settings({}) == BookType([known]).settings({})

    @pytest.mark.parametrize('tag', [None, WRONG_DPI, 600.0])
    def test_unreliable_resolution_cannot_change_the_book_pitch(self, tag: float | None) -> None:
        """Verify the raw line spacing is not counted when a trusted physical measure is available.

        :param tag: Absent or superseded resolution of the second page.
        :type tag: float | None
        """
        reference = TypeSample(letters=9.0, line_height=20.0, dpi=300.0)
        other = TypeSample(letters=18.0, line_height=40.0, dpi=tag, match=True)

        assert BookType([reference, other]).settings({}) == BookType([reference]).settings({})

    def test_pitch_uses_the_glyph_ratio_when_only_the_short_page_has_dpi(self) -> None:
        """Verify the reference letter of a page of one line still converts the line height of a trusted letter."""
        title = TypeSample(letters=9.0, dpi=300.0)
        other = TypeSample(letters=18.0, line_height=40.0, dpi=WRONG_DPI, match=True)

        assert BookType([title, other]).settings({})[TypeParam.LINE_HEIGHT] == pytest.approx(20.0)

    def test_a_book_without_a_resolution_is_given_none(self) -> None:
        """Verify the pages of a book that carry no resolution, such as photographs, give no resolution of the book."""
        samples = [TypeSample(letters=14.0, line_height=BOOK_PITCH_PX) for _ in range(3)]

        assert BookType(samples).settings({}) == {TypeParam.LETTER_HEIGHT: 14.0, TypeParam.LINE_HEIGHT: BOOK_PITCH_PX}

    def test_a_line_height_set_by_hand_stays_and_suppresses_the_letter_height(self) -> None:
        """Verify a line height the user gave without a letter height stays, and leaves the letter height out."""
        samples = [TypeSample(letters=14.0, line_height=BOOK_PITCH_PX)]

        settings = BookType(samples).settings({TypeParam.LINE_HEIGHT: HAND_PITCH_PX})

        assert settings == {TypeParam.LINE_HEIGHT: HAND_PITCH_PX}

    def test_a_letter_height_set_by_hand_stays(self) -> None:
        """Verify a letter height the user gave stays beside the line height of the book."""
        samples = [TypeSample(letters=14.0, line_height=BOOK_PITCH_PX)]

        settings = BookType(samples).settings({TypeParam.LETTER_HEIGHT: BOOK_LETTER_PX})

        assert settings == {TypeParam.LETTER_HEIGHT: BOOK_LETTER_PX, TypeParam.LINE_HEIGHT: BOOK_PITCH_PX}

    def test_a_resolution_set_by_hand_is_the_resolution_of_the_book(self) -> None:
        """Verify the resolution in the parameters wins over the median of the scans."""
        samples = [TypeSample(letters=20.0, dpi=300.0)]

        assert BookType(samples).target({TypeParam.BOOK_DPI: SCAN_DPI}).dpi == pytest.approx(SCAN_DPI)
