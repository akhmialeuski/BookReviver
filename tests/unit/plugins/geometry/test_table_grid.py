"""Verify the topology and rectangularity constraints of ruled-table correction."""

import numpy as np

from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.mesh_warp import FlatteningField
from bookreviver.plugins.geometry.table_grid import TableGrid, check_grid


def test_table_correction_requires_the_same_cells_and_strict_improvement() -> None:
    """Accept a straightened grid but reject a tie, a lost cell and an unrelated mapping."""
    height, width = 120, 180
    flat = np.full((height, width), 255, dtype=np.uint8)
    flat[20:101, 20:161:70] = 0
    flat[20:101:40, 20:161] = 0
    grid = TableGrid.measure(flat, 0)
    assert grid is not None
    assert len(grid.cells) == 4
    assert grid.error == 0
    shifts = np.arange(width) // 12
    bent = np.take_along_axis(flat, (np.arange(height)[:, None] - shifts) % height, axis=0)
    offsets = np.zeros((2, width, 2))
    offsets[:, :, 1] = shifts
    field = FlatteningField(np.array([0.0, height - 1.0]), offsets)
    assert check_grid(bent, flat, field, 0, {}) is None
    assert check_grid(flat, flat, field, 0, {}) is ReviewReason.HIGH_RESIDUAL
    broken = flat.copy()
    broken[20, 50] = 255
    assert check_grid(bent, broken, field, 0, {}) is ReviewReason.LOW_CONFIDENCE
    displaced = offsets.copy()
    displaced[:, :, 0] = width
    shifted = FlatteningField(np.array([0.0, height - 1.0]), displaced)
    assert check_grid(bent, flat, shifted, 0, {}) is ReviewReason.LOW_CONFIDENCE


def test_an_unruled_page_is_not_a_table() -> None:
    """A solid page does not give a cell grid."""
    assert TableGrid.measure(np.full((100, 100), 255, dtype=np.uint8), 0) is None
