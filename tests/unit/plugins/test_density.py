"""Test the optical density projection independently of paper correction and thresholding."""

import numpy as np
import pytest

from bookreviver.plugins.cleanup.density import ThreeDyes, on_white

INK = '#7F7F7F'
FIRST = '#7F3F1F'
SECOND = '#1F7F3F'


def test_all_active_subsets() -> None:
    """Recover exact powers of two, including white paper and overlapping stains."""
    # In BGR order the reference densities are integer multiples of log(2).
    concentrations = np.indices((2, 2, 2)).reshape(3, -1).T
    powers = concentrations @ np.array([[1, 1, 1], [3, 2, 1], [2, 1, 3]])
    pixels = ((256 >> powers) - 1).astype(np.uint8)
    result = ThreeDyes(INK, FIRST, SECOND).separate(pixels[None, :, :], strength=1)
    np.testing.assert_array_equal(result[0], (256 >> concentrations[:, 0]) - 1)


def test_projection_outside_the_cone() -> None:
    """Recover a boundary optimum when the unconstrained concentrations would be negative."""
    # The residual is orthogonal to ink and the first stain and has negative
    # inner product with the second. These are the NNLS optimality conditions.
    residual = np.array([1, -2, 1], dtype=float)
    density = np.array([4, 3, 2]) * np.log(2) - residual
    actual = ThreeDyes(INK, FIRST, SECOND).ink_density(density[None, None, :])
    np.testing.assert_allclose(actual, np.log(2))


@pytest.mark.parametrize('second', [FIRST, '#FFFFFF', '#3F3F3F'])
def test_reject_dependent_samples(second: str) -> None:
    """Reject ambiguous calibrations.

    :param second: Redundant or white stain.
    :type second: str
    """
    with pytest.raises(ValueError, match='independent'):
        ThreeDyes(INK, FIRST, second)


@pytest.mark.parametrize(('local', 'expected'), [(True, '#889280'), (False, '#88917f')])
def test_paper_reference(*, local: bool, expected: str) -> None:
    """Match each illumination method's quantisation, including a half count.

    :param local: Select local closing.
    :type local: bool
    :param expected: Corrected RGB.
    :type expected: str
    """
    assert on_white('#808040', '#f0e080', local=local) == expected
