"""Verify convergence independently of the curvature of either page edge."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Mesh, Point
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.step_settings import DewarpMethod
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.dewarp import Dewarp
from bookreviver.plugins.geometry.dewarp_methods import CurveSet
from bookreviver.plugins.geometry.mesh_warp import FlatteningField, Unfound
from bookreviver.plugins.geometry.text_lines import LineSample, TextLineSearch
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


def test_manual_polynomial_crosses_between_ordered_nodes() -> None:
    """Check the sampled cubic between nodes, including overshoot near the left edge."""
    xs = (0, 130, 260, 390)
    top = tuple(Point(x=x, y=200) for x in xs)
    bottom = tuple(Point(x=x, y=y) for x, y in zip(xs, (205, 205, 305, 305), strict=True))
    with pytest.raises(ConflictError, match='stay in order'):
        FlatteningField.from_mesh(Mesh(rows=(top, bottom)), 391)


def test_automatic_crossing_declines_the_candidate() -> None:
    """An automatic fold must remain reviewable without rendering or aborting a batch."""
    x = np.linspace(0, 390, 40)
    rows = [LineSample(x=x, y=200 + slope * x) for slope in (0.25, -0.25)]
    found = CurveSet(rows, 391).flattening(max_residual=3)
    assert isinstance(found, Unfound)
    assert found.reason is ReviewReason.LOW_CONFIDENCE
    assert found.mesh is not None


@pytest.mark.parametrize('local', [True, False])
@pytest.mark.parametrize('end', [Point(x=0, y=100), Point(x=-1, y=100), Point(x=10, y=np.nan), Point(x=np.inf, y=100)])
def test_invalid_mesh_nodes(end: Point, *, local: bool) -> None:
    """Reject undefined and unordered controls before fitting either kind of mesh.

    :param end: Invalid right endpoint.
    :type end: Point
    :param local: Use the local gutter interpolator.
    :type local: bool
    """
    mesh = Mesh(rows=((Point(x=0, y=100), end), (Point(x=0, y=200), Point(x=10, y=200))))
    with pytest.raises(ConflictError, match='finite and increase'):
        FlatteningField.from_mesh(mesh, 11, local=local)


def test_diagonal_contact_is_optional() -> None:
    """A corner between two rows must not force the lines to merge in four-connectivity."""
    scan = np.full((600, 400), 255, dtype=np.uint8)
    scan[260:266, 40:360] = 0
    scan[270:276, 40:360] = 0
    scan[266:268, 90] = 0
    scan[268:270, 91] = 0
    search = TextLineSearch(scan)
    assert len(search.find()) == 1
    assert len(search.find(separate_diagonals=True)) == 2
