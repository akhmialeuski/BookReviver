"""Tests for the restoration of the paper of a page in memory, without the files of a step."""

import numpy as np
import pytest

from bookreviver.plugins.background.paper import PaperParams, restore
from bookreviver.ports.processing import FULL_SCALE

# Every tone of a byte once, as a square, so the first samples of a mask are the darkest tones
TONES: int = 256
TONE_SIDE: int = 16
# The smallest window, so the median of the paper is all that changes the tone
SMALLEST_SPAN: int = 1


class TestRestore:
    """Tests for restore."""

    @pytest.mark.parametrize('count', [1, 2, 127, 128, 255, 256])
    def test_histogram_median_matches_sorted_samples(self, count: int) -> None:
        """Include even populations, repeated tones, extremes and a strided view.

        :param count: Number of unmasked samples.
        :type count: int
        """
        values = np.arange(TONES, dtype=np.uint8).reshape(TONE_SIDE, TONE_SIDE)
        image = np.stack([values, 255 - values, values % 3], axis=-1)[:, ::-1]
        mask = np.asarray(values >= count, dtype=np.uint8)
        expected = np.median(image[mask == 0], axis=0).astype(np.uint8)

        _, tone, _ = restore(image, mask, PaperParams(span=SMALLEST_SPAN), FULL_SCALE)

        np.testing.assert_array_equal(tone, expected)
