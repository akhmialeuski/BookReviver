"""Verify the topology and rectangularity constraints of ruled-table correction."""

from typing import TYPE_CHECKING

import numpy as np
from delayed_assert import assert_expectations, expect

from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.mesh_warp import FlatteningField
from bookreviver.plugins.geometry.table_grid import GridCheck, TableGrid, check_grid
from bookreviver.plugins.kit.cv_image import BLACK, WHITE

if TYPE_CHECKING:
    from bookreviver.plugins.kit.cv_image import Floats, Samples

HEIGHT_PX: int = 120
WIDTH_PX: int = 180
# The columns over which the bent table drops by one more row
BEND_RUN_PX: int = 12
# The ruled table of two rows and two columns drawn on the flat page
CELLS: int = 4


def flat_table() -> Samples:
    """Draw a ruled table of two rows and two columns on a white page.

    :returns: The page.
    :rtype: Samples
    """
    flat = np.full((HEIGHT_PX, WIDTH_PX), WHITE, dtype=np.uint8)
    flat[20:101, 20:161:70] = BLACK
    flat[20:101:40, 20:161] = BLACK
    return flat


def bend(flat: Samples) -> tuple[Samples, Floats]:
    """Bend the page down to the right, and give the offsets that flatten it again.

    :param flat: The flat page.
    :type flat: Samples
    :returns: The bent page and the offsets of the field that maps the flat page onto it.
    :rtype: tuple[Samples, Floats]
    """
    shifts = np.arange(WIDTH_PX) // BEND_RUN_PX
    bent = np.take_along_axis(flat, (np.arange(HEIGHT_PX)[:, None] - shifts) % HEIGHT_PX, axis=0)
    offsets = np.zeros((2, WIDTH_PX, 2))
    offsets[:, :, 1] = shifts
    return bent, offsets


def field_of(offsets: Floats) -> FlatteningField:
    """Give the field of offsets set at the top and the bottom row of the page.

    :param offsets: The offsets of the two rows.
    :type offsets: Floats
    :returns: The field.
    :rtype: FlatteningField
    """
    return FlatteningField(np.array([0.0, HEIGHT_PX - 1.0]), offsets)


class TestTableGrid:
    """Tests for TableGrid.measure."""

    def test_a_ruled_table_has_its_cells_and_no_error(self) -> None:
        """Verify the four cells of a straight table are found as perfect rectangles."""
        grid = TableGrid.measure(flat_table(), 0)

        assert grid is not None
        expect(len(grid.cells) == CELLS)
        expect(grid.error == 0)
        assert_expectations()

    def test_an_unruled_page_is_not_a_table(self) -> None:
        """Verify a solid page does not give a cell grid."""
        assert TableGrid.measure(np.full((100, 100), WHITE, dtype=np.uint8), 0) is None


class TestCheckGrid:
    """Tests for check_grid."""

    def test_a_straightened_table_is_kept_with_both_grids(self) -> None:
        """Verify a correction whose cells match and became rectangular is accepted, with the two grids it compared."""
        flat = flat_table()
        bent, offsets = bend(flat)

        check = check_grid(bent, flat, field_of(offsets), 0)

        assert check.reason is None
        assert check.matched is not None
        assert [len(grid.cells) for grid in check.matched] == [CELLS, CELLS]

    def test_a_table_that_did_not_improve_is_refused(self) -> None:
        """Verify a tie of the errors is no improvement, so the page is left as it was."""
        flat = flat_table()
        _, offsets = bend(flat)

        assert check_grid(flat, flat, field_of(offsets), 0).reason is ReviewReason.NOT_APPLIED

    def test_a_lost_cell_and_an_unrelated_mapping_are_refused_without_grids(self) -> None:
        """Verify a correction that broke a ruling or moved the cells elsewhere matches no grid."""
        flat = flat_table()
        bent, offsets = bend(flat)
        broken = flat.copy()
        broken[20, 50] = WHITE
        displaced = offsets.copy()
        displaced[:, :, 0] = WIDTH_PX

        expect(check_grid(bent, broken, field_of(offsets), 0) == GridCheck(ReviewReason.LOW_CONFIDENCE))
        expect(check_grid(bent, flat, field_of(displaced), 0) == GridCheck(ReviewReason.LOW_CONFIDENCE))
        assert_expectations()
