"""Tests for the field that maps the points of a flattened page back onto its scan."""

import numpy as np

from bookreviver.plugins.geometry.mesh_warp import FlatteningField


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
