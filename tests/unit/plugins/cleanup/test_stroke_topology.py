"""Tests for the strokes the cleanup keeps whole while it smooths the ink, checked against labels of the whole page."""

from itertools import product
from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.plugins.cleanup.binarize_params import SauvolaParams
from bookreviver.plugins.cleanup.stroke_topology import INK_CONNECTIVITY, PAPER_CONNECTIVITY, preserve_strokes
from bookreviver.plugins.cleanup.thresholds import InkMask

if TYPE_CHECKING:
    from numpy.typing import NDArray

LOCAL_SIDE = 3
PATCH = (LOCAL_SIDE, LOCAL_SIDE)
CENTRE = LOCAL_SIDE // 2
EXTERIOR_BORDER = 1
EXTERIOR_LABELS = 2
SEED = 259
SHEET = (293, 417)
PIXEL_STATES = (False, True)
UNIT_SCALE = 1.0
RULE = np.s_[10, 30:60]
DOT = np.s_[21, 35]
SQUARE = np.s_[30:45, 30:45]
COUNTER = np.s_[36, 36]
CORNER = np.s_[30, 30]


def _signature(ink: NDArray[np.bool_]) -> tuple[int, int]:
    """Count connected marks and holes using full image labels.

    :param ink: Foreground pixels.
    :type ink: NDArray[np.bool_]
    :returns: Number of marks and enclosed white regions.
    :rtype: tuple[int, int]
    """
    paper = np.pad(~ink, EXTERIOR_BORDER, constant_values=True)
    marks, _ = cv2.connectedComponents(ink.astype(np.uint8), connectivity=INK_CONNECTIVITY)
    regions, _ = cv2.connectedComponents(paper.astype(np.uint8), connectivity=PAPER_CONNECTIVITY)
    return marks - 1, regions - EXTERIOR_LABELS


class TestPreserveStrokes:
    """Tests for preserve_strokes."""

    def test_all_centre_flips(self) -> None:
        """Validate every local birth and deletion against global component counts."""
        for values in product(PIXEL_STATES, repeat=LOCAL_SIDE**2):
            original = np.asarray(values).reshape(PATCH)
            candidate = original.copy()
            candidate[CENTRE, CENTRE] ^= True
            actual = preserve_strokes(ink=original, proposed=candidate)
            assert _signature(actual) == _signature(original)

    def test_parallel_changes_are_orientation_independent(self) -> None:
        """Simultaneously changing adjacent samples must not depend on processing direction."""
        rng = np.random.default_rng(SEED)
        original = np.asarray(rng.choice(PIXEL_STATES, size=SHEET), dtype=np.bool_)
        proposed = np.asarray(rng.choice(PIXEL_STATES, size=SHEET), dtype=np.bool_)

        actual = preserve_strokes(ink=original, proposed=proposed)

        assert _signature(actual) == _signature(original)
        assert np.any(actual != original)

        for transform in (np.rot90, np.fliplr, np.flipud):
            alternative = preserve_strokes(ink=transform(original), proposed=transform(proposed))
            np.testing.assert_array_equal(alternative, transform(actual))


class TestInkMaskFinish:
    """Tests for InkMask.finish with and without the strokes kept."""

    def test_smoothing_preserves_rules_dots_and_counters(self) -> None:
        """Round a solid corner while keeping the narrowest printable features."""
        original = np.zeros(SHEET, dtype=np.bool_)
        original[RULE] = True
        original[DOT] = True
        original[SQUARE] = True
        original[COUNTER] = False

        gray = InkMask.paint(ink=original)
        params = SauvolaParams(smooth=True)
        safe = InkMask(gray, params, window_factor=UNIT_SCALE, sigma_factor=UNIT_SCALE).finish(original)

        assert safe[RULE].all()
        assert safe[DOT]
        assert not safe[COUNTER]
        assert not safe[CORNER]
        assert _signature(safe) == _signature(original)

        unrestricted = SauvolaParams(smooth=True, preserve_strokes=False)
        changed = InkMask(gray, unrestricted, window_factor=UNIT_SCALE, sigma_factor=UNIT_SCALE).finish(original)

        assert not changed[DOT]
        assert changed[COUNTER]
