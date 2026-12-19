"""Test the optical density projection independently of paper correction and thresholding."""

import numpy as np
import pytest

from bookreviver.plugins.cleanup.density import ThreeDyes, TwoDyes

INK = '#7F7F7F'
FIRST = '#7F3F1F'
SECOND = '#1F7F3F'
# The seed of the random densities, so a strip is the same every time
SEED: int = 11
# The largest optical density of a random strip, darker than any scan gives
MAX_DENSITY: float = 3.0


class TestThreeDyes:
    """Tests for ThreeDyes."""

    def test_all_active_subsets(self) -> None:
        """Recover exact powers of two, including white paper and overlapping stains."""
        # In BGR order the reference densities are integer multiples of log(2).
        concentrations = np.indices((2, 2, 2)).reshape(3, -1).T
        powers = concentrations @ np.array([[1, 1, 1], [3, 2, 1], [2, 1, 3]])
        pixels = ((256 >> powers) - 1).astype(np.uint8)
        result = ThreeDyes(INK, FIRST, SECOND).separate(pixels[None, :, :], strength=1)
        np.testing.assert_array_equal(result[0], (256 >> concentrations[:, 0]) - 1)

    def test_projection_outside_the_cone(self) -> None:
        """Recover a boundary optimum when the unconstrained concentrations would be negative."""
        # The residual is orthogonal to ink and the first stain and has negative
        # inner product with the second. These are the NNLS optimality conditions.
        residual = np.array([1, -2, 1], dtype=float)
        density = np.array([4, 3, 2]) * np.log(2) - residual
        actual = ThreeDyes(INK, FIRST, SECOND).ink_density(density[None, None, :])
        np.testing.assert_allclose(actual, np.log(2))

    @pytest.mark.parametrize('second', [FIRST, '#FFFFFF', '#3F3F3F'])
    def test_reject_dependent_samples(self, second: str) -> None:
        """Reject ambiguous calibrations.

        :param second: Redundant or white stain.
        :type second: str
        """
        with pytest.raises(ValueError, match='independent'):
            ThreeDyes(INK, FIRST, second)

    @pytest.mark.parametrize('second', ['#1F7F3F', '#7F5F3F'])
    def test_projection_matches_explicit_faces(self, second: str) -> None:
        """Compare acute and obtuse projected cones against an independent active-set enumeration.

        :param second: Second absorber determining the angle after elimination.
        :type second: str
        """
        colours = (INK, FIRST, second)
        rgb = np.array([list(bytes.fromhex(value[1:])) for value in colours])
        basis = np.log(256 / (rgb[:, ::-1].T + 1))

        # Include pure channels and points outside the positive mixture cone.
        density = np.indices((4, 4, 4)).reshape(3, -1).astype(float)
        error = np.sum(density**2, axis=0)
        expected = np.zeros_like(error)

        for bits in range(1, 1 << len(colours)):
            active = [i for i in range(len(colours)) if bits & (1 << i)]
            subspace = basis[:, active]
            coefficients = np.linalg.lstsq(subspace, density, rcond=None)[0]
            residual = np.sum((density - subspace @ coefficients) ** 2, axis=0)
            valid = np.all(coefficients >= 0, axis=0) & (residual < error)

            error[valid] = residual[valid]
            expected[valid] = coefficients[0, valid] * basis[:, 0].mean() if 0 in active else 0

        actual = ThreeDyes(*colours).ink_density(np.ascontiguousarray(density.T[None, :, :]))
        # Scale roundoff by the condition number and the largest input density.
        tolerance = np.finfo(float).eps * np.linalg.cond(basis) * np.linalg.norm(density, axis=0).max()
        np.testing.assert_allclose(actual[0], expected, atol=tolerance)

    @pytest.mark.parametrize('dtype', [np.uint8, np.float32])
    def test_dark_overlap_preserves_fractional_counts(self, dtype: type[np.uint8 | np.float32]) -> None:
        """Compare a dark stroke against an independent double-precision solution.

        :param dtype: The closing or fitted background representation.
        :type dtype: type[np.uint8] | type[np.float32]
        """
        paper = np.array([251, 211, 123])
        samples = np.array([[125, 105, 61], [125, 52, 15], [31, 105, 30]])
        overlap = np.array([7, 12, 1])

        basis = np.log(256 / (1 + samples * 255 / paper)).T
        observed = np.log(256 / (1 + overlap * 255 / paper))
        coefficients = np.linalg.solve(basis, observed)
        assert np.all(coefficients > 0)

        expected = np.rint(256 * np.exp(-coefficients[0] * basis[:, 0].mean()) - 1)

        model = ThreeDyes('#7d693d', '#7d340f', '#1f691e', '#fbd37b')
        scan = overlap[::-1].astype(np.uint8).reshape(1, 1, 3)
        field = paper[::-1].reshape(1, 1, 3)
        background = field.astype(np.uint8) if dtype is np.uint8 else field.astype(np.float32)

        np.testing.assert_equal(model.separate(scan, strength=1, background=background)[0, 0], expected)

    def test_one_saturated_stain_with_another_free(self) -> None:
        """Recover ink when only the first stain reaches its upper bound."""
        # The KKT residual is orthogonal to ink and the second stain and has
        # positive dot product with the first, so increasing it would help.
        basis = np.array([[1, 1, 1], [3, 2, 1], [2, 1, 3]])
        density = (np.array([1, 1, 0.5]) @ basis + [2, -1, -1]) * np.log(2)
        model = ThreeDyes(INK, FIRST, SECOND)

        actual = model.ink_density(density[None, None, :], bounded=True)

        np.testing.assert_allclose(actual, np.log(2))


class TestTwoDyes:
    """Tests for TwoDyes."""

    def test_the_ink_is_never_negative_nor_more_than_the_ink_alone_absorbs(self) -> None:
        """Verify every pixel keeps an ink density between none and the mean density, which a grey ink absorbs alone."""
        density = np.random.default_rng(SEED).uniform(0, MAX_DENSITY, (4, 5, 3))

        ink = TwoDyes(INK, FIRST).ink_density(density)

        assert ink.min() >= 0
        assert np.all(ink <= density.mean(axis=2))

    def test_a_page_without_a_stain_keeps_its_tones(self) -> None:
        """Verify a page of grey ink alone comes back as the same grey once the stain is removed."""
        grey = np.full((3, 4, 3), int(INK[1:3], 16), dtype=np.uint8)

        assert np.array_equal(TwoDyes(INK, FIRST).separate(grey, strength=1), grey[:, :, 0])

    def test_bounded_stain_recovers_ink(self) -> None:
        """Keep absorption beyond the measured stain even along its exact colour ray."""
        scan = np.array([[[3, 15, 63]]], dtype=np.uint8)
        paper = np.full_like(scan, 255)
        dyes = TwoDyes(INK, FIRST)

        np.testing.assert_array_equal(dyes.separate(scan, 1, background=paper), 255)
        np.testing.assert_array_equal(dyes.separate(scan, 1, background=paper, bounded=True), 63)
