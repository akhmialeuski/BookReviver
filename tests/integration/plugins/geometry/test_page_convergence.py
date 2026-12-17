"""Verify convergence independently of the curvature of either page edge."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.step_settings import DewarpMethod
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.dewarp import Dewarp
from tests.harness.images.runner import run_on


@pytest.mark.parametrize(('upper', 'lower'), [(46, -46), (-35, 25), (12, 65), (31, 31)])
def test_convergence_with_straight_edges(tmp_path: Path, upper: int, lower: int) -> None:
    """Correct opposing and unequal slopes while keeping a rigid tilt for Deskew.

    :param tmp_path: Working directory.
    :type tmp_path: Path
    :param upper: Rise of the upper paper edge across the page.
    :type upper: int
    :param lower: Rise of the lower paper edge across the page.
    :type lower: int
    """
    width, height = 780, 1050
    margin = 100
    y, x = np.indices((height, width))
    position = x / (width - 1) - 0.5
    paper = (y >= margin + upper * position) & (y < height - margin + lower * position)
    source = tmp_path / 'edges.png'
    Image.fromarray(paper.astype(np.uint8) * 255).save(source)
    output = run_on(Dewarp(), source, tmp_path, {'method': DewarpMethod.PAGE_EDGES})
    assert output.data[VersionData.SKIPPED] == (upper == lower)
    assert output.image is not None
    with Image.open(output.image) as page:
        result = np.asarray(page) > 127
    if upper == lower:
        np.testing.assert_array_equal(result, paper)
    else:
        # A fitted edge on a sampled image can fall on either adjacent pixel.
        for mask in (result, result[::-1]):
            assert np.ptp(mask.argmax(axis=0)) <= 1
