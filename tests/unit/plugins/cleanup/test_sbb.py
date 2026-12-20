"""Tests for the tiles of the SBB model and the blending of their probabilities."""

import numpy as np
import pytest

from bookreviver.plugins.cleanup.sbb import TileOutput, tile_origins, tile_weights


class TestTileWeights:
    """Tests for tile_origins and tile_weights."""

    @pytest.mark.parametrize('length', [1, 359, 360, 361, 719, 720, 721, 1000])
    def test_tile_coverage(self, length: int) -> None:
        """Every pixel has unit mass and blending adds no model evaluations.

        :param length: Source extent along one axis.
        :type length: int
        """
        core = 360
        regular = tile_origins(length, core, blend=False)
        blended = tile_origins(length, core, blend=True)
        assert len(regular) == len(blended)

        weights = tile_weights(length, core, blended)
        total = np.zeros(length, dtype=np.float32)
        for start in blended:
            total[start : start + core] += weights[start]

        np.testing.assert_allclose(total, 1)


class TestTileOutputMask:
    """Tests for TileOutput.mask."""

    def test_posterior_blending_precedes_thresholding(self) -> None:
        """A low-confidence ink vote cannot erase a stronger background prediction at a seam."""
        origins = (0, 2)
        output = TileOutput((1, 6), 4, 0.5)
        output.enable_blending((0,), origins)

        output.add(0, 0, np.array([[1, 1, 0.6, 0.6]], dtype=np.float32))
        output.add(0, 2, np.array([[0.1, 0.1, 0, 0]], dtype=np.float32))

        np.testing.assert_array_equal(output.mask(), [[True, True, False, False, False, False]])

    def test_equal_probabilities_never_cross_the_cutoff(self) -> None:
        """Summing independently rounded weights must preserve an exact tie in two dimensions."""
        core = 41
        origins = tile_origins(60, core, blend=True)
        output = TileOutput((60, 60), core, 0.5)
        output.enable_blending(origins, origins)

        for y in origins:
            for x in origins:
                output.add(y, x, np.full((core, core), 0.5, dtype=np.float32))

        assert not output.mask().any()
