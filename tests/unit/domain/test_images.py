"""Tests for the images of a page: the policy of their format and the renditions of a version."""

import pytest

from bookreviver.domain.images import ColorMode, ImagePolicy, Rendition, Renditions

EXPECTED_ARG: str = 'expected'


class TestImagePolicy:
    """Tests for ImagePolicy.full_format(), the rule of decision 22 of the book model."""

    @pytest.mark.parametrize(
        ('policy', 'color_mode', EXPECTED_ARG),
        [
            (ImagePolicy.COMPACT, ColorMode.BILEVEL, Rendition.FULL_PNG),
            (ImagePolicy.LOSSLESS, ColorMode.BILEVEL, Rendition.FULL_PNG),
            (ImagePolicy.COMPACT, ColorMode.GRAY, Rendition.FULL_JPEG),
            (ImagePolicy.LOSSLESS, ColorMode.GRAY, Rendition.FULL_PNG),
            (ImagePolicy.COMPACT, ColorMode.COLOR, Rendition.FULL_JPEG),
            (ImagePolicy.LOSSLESS, ColorMode.COLOR, Rendition.FULL_PNG),
            (ImagePolicy.COMPACT, ColorMode.UNKNOWN, Rendition.FULL_JPEG),
            (ImagePolicy.LOSSLESS, ColorMode.UNKNOWN, Rendition.FULL_PNG),
        ],
    )
    def test_full_format(self, policy: ImagePolicy, color_mode: ColorMode, expected: Rendition) -> None:
        """Verify a bilevel page is a PNG under both policies and any other page follows the policy.

        :param policy: Image policy of the book.
        :type policy: ImagePolicy
        :param color_mode: Colour mode of the page.
        :type color_mode: ColorMode
        :param expected: Format of the ``full`` image the rule must give.
        :type expected: Rendition
        """
        assert policy.full_format(color_mode) == expected


class TestRenditions:
    """Tests for the format of the ``full`` image that Renditions records."""

    def test_full_defaults_to_jpeg(self) -> None:
        """Verify renditions written before the format was recorded read as JPEG."""
        assert Renditions().full is Rendition.FULL_JPEG

    @pytest.mark.parametrize('full', [Rendition.PREVIEW, Rendition.THUMBNAIL, Rendition.TILES])
    def test_full_that_is_not_a_full_format_is_rejected(self, full: Rendition) -> None:
        """Reject a ``full`` that names a preview, a thumbnail or a pyramid, which no image of full size can be.

        :param full: Rendition that is not a format of the ``full`` image.
        :type full: Rendition
        """
        with pytest.raises(ValueError, match='full'):
            Renditions(full=full)
