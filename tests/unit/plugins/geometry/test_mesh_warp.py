"""Tests for the field that maps the points of a flattened page back onto its scan, and the grid it is built from."""

import numpy as np
import pytest

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Mesh, Point
from bookreviver.plugins.geometry.mesh_warp import FlatteningField, full_scan_grid


class TestSourcePoints:
    """Tests for FlatteningField.source_points."""

    def test_bilinear_displacement_at_fractional_positions(self) -> None:
        """Check both offset channels against an analytic bilinear map."""
        x = np.array([0.0, 1.25, 4.5, 9.0])
        y = np.array([0.0, 3.0, 7.0, 10.0])
        offsets = np.zeros((2, 10, 2))
        offsets[1, :, 0] = np.arange(10)
        offsets[0, :, 1] = np.arange(10)
        field = FlatteningField(np.array([0.0, 10.0]), offsets)

        u, v = field.source_points(x, y)

        np.testing.assert_allclose(u, x + x * y / 10)
        np.testing.assert_allclose(v, y + x * (1 - y / 10))


class TestFromMesh:
    """Tests for FlatteningField.from_mesh."""

    def test_manual_polynomial_crosses_between_ordered_nodes(self) -> None:
        """Check the sampled cubic between nodes, including overshoot near the left edge."""
        xs = (0, 130, 260, 390)
        top = tuple(Point(x=x, y=200) for x in xs)
        bottom = tuple(Point(x=x, y=y) for x, y in zip(xs, (205, 205, 305, 305), strict=True))

        with pytest.raises(ConflictError, match='stay in order'):
            FlatteningField.from_mesh(Mesh(rows=(top, bottom)), 391)

    @pytest.mark.parametrize('local', [True, False])
    @pytest.mark.parametrize(
        'end', [Point(x=0, y=100), Point(x=-1, y=100), Point(x=10, y=np.nan), Point(x=np.inf, y=100)]
    )
    def test_invalid_mesh_nodes(self, end: Point, *, local: bool) -> None:
        """Reject undefined and unordered controls before fitting either kind of mesh.

        :param end: Invalid right endpoint.
        :type end: Point
        :param local: Use the local gutter interpolator.
        :type local: bool
        """
        mesh = Mesh(rows=((Point(x=0, y=100), end), (Point(x=0, y=200), Point(x=10, y=200))))

        with pytest.raises(ConflictError, match='finite and increase'):
            FlatteningField.from_mesh(mesh, 11, local=local)


class TestFullScanGrid:
    """Tests for full_scan_grid."""

    def test_grid_includes_every_edge_with_one_uniform_scale(self) -> None:
        """Extend an asymmetric model crop on all sides without changing aspect ratio."""
        x, y = np.meshgrid(np.linspace(30, 175, 7), np.linspace(10, 92, 5))
        predicted = np.stack([x, y], axis=-1)

        result, scale = full_scan_grid(predicted, 201, 101)

        np.testing.assert_allclose(scale, 1 + (30 + 25) / 200)
        assert np.max(result[:, 0, 0]) <= 0
        assert np.min(result[:, -1, 0]) >= 200
        assert np.max(result[0, :, 1]) <= 0
        assert np.min(result[-1, :, 1]) >= 100

    def test_identity_needs_no_padding(self) -> None:
        """Preserve a model grid covering the entire scan exactly."""
        x, y = np.meshgrid(np.linspace(0, 200, 7), np.linspace(0, 100, 5))
        grid = np.stack([x, y], axis=-1)

        result, scale = full_scan_grid(grid, 201, 101)

        assert scale == 1
        np.testing.assert_array_equal(result, grid)
