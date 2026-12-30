"""Tests for the half of the Text size step that reads the book, in the answers that need no book."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.text_scale import TypeParam, TypeSample, TypeSetting
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.text_size import TEXT_SIZE_KEY
from bookreviver.plugins.geometry.text_size_book import TextSizeBook, retained, sample_of
from tests.harness.builders.domain import make_page, make_page_version

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.versions import PageVersion

# The resolution of a book, one two recipes cannot share with it, and the type its pages were brought to
BOOK_DPI: int = 300
CONFLICTING_DPI: int = 600
LETTER_PX: float = 14.0
LINE_PX: float = 30.0
# The type a chapter set in another size was brought to
CHAPTER_LINE_PX: float = 36.0


def placed(params: MetadataMap) -> PageVersion:
    """Make a version of a page the Text size step ran with the given parameters.

    :param params: The parameters the step ran with.
    :type params: MetadataMap
    :returns: The version.
    :rtype: PageVersion
    """
    return evolve(make_page_version(page_id=make_page().id), params=params)


class TestTextSizeBook:
    """Tests for TextSizeBook."""

    def test_explicit_dpi_is_an_equality_constraint(self) -> None:
        """Verify contradictory resolutions of the book are refused and missing settings are ignored."""
        plugin = TextSizeBook(TEXT_SIZE_KEY)
        explicit = {TypeParam.BOOK_DPI.value: BOOK_DPI}
        other = {TypeParam.BOOK_DPI.value: CONFLICTING_DPI}

        assert plugin.common_inputs([{}, {}]) == {}
        assert plugin.common_inputs([{}, explicit, explicit]) == explicit
        assert plugin.common_inputs([explicit, {}]) == explicit
        with pytest.raises(ConflictError, match=TypeParam.BOOK_DPI.value):
            plugin.common_inputs([explicit, other, {}])

    @pytest.mark.parametrize(
        ('params', 'left'),
        [
            ({}, True),
            ({TypeParam.BOOK_DPI: BOOK_DPI}, True),
            ({TypeParam.LINE_HEIGHT: LINE_PX}, True),
            ({TypeParam.LETTER_HEIGHT: LETTER_PX, TypeParam.LINE_HEIGHT: 0}, True),
            ({TypeParam.LINE_HEIGHT: LINE_PX, TypeParam.BOOK_DPI: BOOK_DPI}, False),
            ({TypeParam.LETTER_HEIGHT: LETTER_PX, TypeParam.BOOK_DPI: BOOK_DPI}, False),
        ],
        ids=[
            'nothing-given',
            'only-the-resolution',
            'a-line-height',
            'a-letter-height',
            'a-line-height-and-the-resolution',
            'a-letter-height-and-the-resolution',
        ],
    )
    def test_one_height_of_the_type_settles_the_step(self, params: MetadataMap, *, left: bool) -> None:
        """Verify the step leaves a field to the book until a height of the type and the resolution have a value.

        :param params: Parameters of the step as a recipe stores them.
        :type params: MetadataMap
        :param left: Whether the type is left to the book.
        :type left: bool
        """
        assert TextSizeBook(TEXT_SIZE_KEY).leaves_to_book(params) is left

    def test_the_step_brings_no_page_to_a_size(self) -> None:
        """Verify the step tells no page size, which only the Margins step sets."""
        assert TextSizeBook(TEXT_SIZE_KEY).page_size({TypeParam.LINE_HEIGHT: LINE_PX}) is None


class TestSampleOf:
    """Tests for sample_of."""

    def test_the_sample_is_what_the_step_recorded(self) -> None:
        """Verify the letter, the line height, the resolution and the trust of the page are read from its version."""
        version = evolve(
            placed({TypeParam.KEEP_TYPE: True}),
            data={
                VersionData.GLYPH_HEIGHT: LETTER_PX,
                VersionData.LINE_HEIGHT_PX: LINE_PX,
                VersionData.SCAN_DPI: BOOK_DPI,
                VersionData.MATCH_TYPE: True,
                VersionData.DPI_CORRECTED: True,
            },
        )

        assert sample_of(version) == TypeSample(
            letters=LETTER_PX, line_height=LINE_PX, dpi=BOOK_DPI, keep_type=True, match=True, corrected=True
        )

    def test_a_page_the_step_passed_unchanged_gives_no_sample(self) -> None:
        """Verify a skipped page does not vote on the type of the book."""
        assert sample_of(evolve(placed({}), data={VersionData.SKIPPED: True})) is None


class TestRetained:
    """Tests for retained."""

    def test_the_type_most_pages_of_text_were_brought_to_is_kept(self) -> None:
        """Verify the majority of the pages of text decides, and the pages that kept their type do not vote."""
        body: MetadataMap = {TypeParam.BOOK_DPI: BOOK_DPI, TypeParam.LINE_HEIGHT: LINE_PX}
        chapter: MetadataMap = {TypeParam.BOOK_DPI: BOOK_DPI, TypeParam.LINE_HEIGHT: CHAPTER_LINE_PX}
        kept: MetadataMap = {**chapter, TypeParam.KEEP_TYPE: True}
        versions = [placed(params) for params in (body, chapter, kept, kept, body)]

        assert retained(versions) == TypeSetting(dpi=BOOK_DPI, line_height=LINE_PX)

    def test_a_book_of_kept_type_keeps_its_resolution(self) -> None:
        """Verify a book whose every page kept its type gives the run only the resolution of the book."""
        versions = [placed({TypeParam.BOOK_DPI: BOOK_DPI, TypeParam.KEEP_TYPE: True})]

        assert retained(versions) == TypeSetting(dpi=BOOK_DPI)

    def test_a_book_brought_to_nothing_keeps_nothing(self) -> None:
        """Verify a book whose pages were not brought to a type yet leaves the run to measure it."""
        assert retained([placed({})]) is None
