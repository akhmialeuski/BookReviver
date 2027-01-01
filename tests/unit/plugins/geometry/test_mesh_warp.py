"""Tests for the field that flattens a bent page in memory: the points it maps, its grid and the page it remaps."""

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Mesh, Point
from bookreviver.domain.images import ColorMode
from bookreviver.plugins.geometry.mesh_warp import FlatteningField, full_scan_grid
from tests.harness.images.meshes import (
    BOTTOM_PX,
    BOW_PX,
    GRID_COLUMNS,
    GRID_ROWS,
    HEIGHT_PX,
    NODES,
    TOLERANCE_PX,
    TOP_PX,
    WIDTH_PX,
    bowed,
    shift_at,
)

# The seed of the grain the remapping is tested on, and the stripes of a page drawn black and white
TONE_SEED: int = 8
STRIPE_PX: int = 20
# How many copies of a page make a page taller than a strip, and how many of the last rows are not compared
COPIES: int = 4
EDGE_ROWS_PX: int = 20
# How far the bend measured may be from its truth, in pixels for each thousand of the width, and the truth: the best
# straight line through a parabola lies two thirds of its height above its ends, so the ends depart by that much
BEND_TOLERANCE: float = 0.5
PARABOLA_BEND: float = BOW_PX * 2 / 3 / WIDTH_PX * 1_000
# The lean of two straight curves, as pixels of height for each pixel of width
LEAN: float = 0.02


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


class TestFlatteningFieldFromMesh:
    """Tests for the field made of the curves of a mesh."""

    def test_every_row_of_the_flat_page_is_taken_from_the_height_the_bend_gives_it(self) -> None:
        """Verify the grid of the field has each node taken from the row of the flat page moved by the shift of its column.

        The curves have one shape, so the page between them and beyond them moves as the curves do, which is the height
        of the row plus how far the curve is below its ends at the column, less the bow it has at the middle.
        """
        field = FlatteningField.from_mesh(bowed(TOP_PX, BOTTOM_PX), WIDTH_PX)
        grid = field.grid(HEIGHT_PX)

        rows = np.linspace(0, HEIGHT_PX - 1, GRID_ROWS)
        columns = np.round(np.linspace(0, WIDTH_PX - 1, GRID_COLUMNS))
        truth = rows[:, None] + np.array([shift_at(x) - BOW_PX for x in columns])[None, :]

        expect(bool(np.allclose(grid[:, :, 1], truth, atol=TOLERANCE_PX * 10)))
        expect(bool(np.allclose(grid[:, :, 0], columns[None, :], atol=TOLERANCE_PX)))
        assert_expectations()

    def test_the_bend_is_how_far_a_curve_departs_from_its_straight_line(self) -> None:
        """Verify the bend of curves that bow by 12 pixels over 600 is the departure of a parabola from its best line."""
        bend = FlatteningField.from_mesh(bowed(TOP_PX, BOTTOM_PX), WIDTH_PX).bend()
        assert abs(bend - PARABOLA_BEND) < BEND_TOLERANCE

    def test_curves_that_are_only_slanted_are_not_bent(self) -> None:
        """Verify two straight curves that lean have no bend, since a lean is a turn and not a bend."""
        xs = np.linspace(0, WIDTH_PX - 1, NODES)
        leaning = Mesh(
            rows=tuple(tuple(Point(x=float(x), y=float(row + x * LEAN)) for x in xs) for row in (TOP_PX, BOTTOM_PX))
        )
        assert FlatteningField.from_mesh(leaning, WIDTH_PX).bend() < BEND_TOLERANCE

    def test_curves_that_lie_on_one_line_cannot_be_straightened_between(self) -> None:
        """Reject two curves that are at the same height at the middle of the page, which have nothing between them."""
        with pytest.raises(ConflictError, match='one line'):
            FlatteningField.from_mesh(bowed(TOP_PX, TOP_PX), WIDTH_PX)

    def test_the_curves_may_be_given_in_any_order(self) -> None:
        """Verify a bottom curve given first makes the same field as the top one first."""
        mesh = bowed(TOP_PX, BOTTOM_PX)
        first = FlatteningField.from_mesh(mesh, WIDTH_PX).grid(HEIGHT_PX)
        swapped = FlatteningField.from_mesh(Mesh(rows=mesh.rows[::-1]), WIDTH_PX).grid(HEIGHT_PX)
        assert bool(np.allclose(first, swapped))


class TestFlatteningFieldFromGrid:
    """Tests for the field made of the grid of a network."""

    @staticmethod
    def identity() -> np.ndarray:
        """Make the grid that takes every node of the flat page from the same place of the bent one.

        :returns: The grid of the places as x and y in pixels.
        :rtype: np.ndarray
        """
        xs, ys = np.meshgrid(np.linspace(0, WIDTH_PX - 1, GRID_COLUMNS), np.linspace(0, HEIGHT_PX - 1, GRID_ROWS))
        return np.stack([xs, ys], axis=-1)

    def test_a_grid_that_takes_every_pixel_from_itself_changes_nothing(self) -> None:
        """Verify the identity grid has no bend and gives the page back as it was."""
        field = FlatteningField.from_grid(self.identity(), WIDTH_PX, HEIGHT_PX)
        page = np.random.default_rng(TONE_SEED).integers(0, 255, (HEIGHT_PX, WIDTH_PX), dtype=np.uint8)
        flat = field.remap(page, ColorMode.GRAY)
        expect(field.bend() < TOLERANCE_PX)
        expect(bool(np.all(np.abs(flat.astype(int) - page.astype(int)) <= 1)))
        assert_expectations()

    def test_a_grid_that_moves_the_middle_down_gives_a_bend(self) -> None:
        """Verify a grid whose middle columns are taken from lower in the page has the bend of that move."""
        grid = self.identity()
        grid[:, :, 1] += np.array([shift_at(x) for x in grid[0, :, 0]])[None, :]
        field = FlatteningField.from_grid(grid, WIDTH_PX, HEIGHT_PX)
        assert abs(field.bend() - PARABOLA_BEND) < BEND_TOLERANCE


class TestFlatteningFieldRemap:
    """Tests for the remapping of an image by a field."""

    @staticmethod
    def field() -> FlatteningField:
        """Make the field of two bowed curves.

        :returns: The field.
        :rtype: FlatteningField
        """
        return FlatteningField.from_mesh(bowed(TOP_PX, BOTTOM_PX), WIDTH_PX)

    def test_a_bilevel_page_stays_black_and_white(self) -> None:
        """Verify the grays the resampling makes at the edges of the ink are made black or white again."""
        columns = np.where(np.arange(WIDTH_PX) // STRIPE_PX % 2 == 0, 0, 255).astype(np.uint8)
        page = np.tile(columns, (HEIGHT_PX, 1))
        flat = self.field().remap(page, ColorMode.BILEVEL)
        expect({int(value) for value in np.unique(flat)} <= {0, 255})
        expect(flat.shape == page.shape)
        assert_expectations()

    def test_a_colour_page_keeps_its_planes(self) -> None:
        """Verify the three planes of a colour page are remapped together, and keep their number and their size."""
        page = np.random.default_rng(TONE_SEED).integers(0, 255, (HEIGHT_PX, WIDTH_PX, 3), dtype=np.uint8)
        assert self.field().remap(page, ColorMode.COLOR).shape == page.shape

    def test_a_page_taller_than_a_strip_is_remapped_whole(self) -> None:
        """Verify the strips the page is remapped in join without a seam, so a tall page keeps the rows of a short one."""
        page = np.random.default_rng(TONE_SEED).integers(0, 255, (HEIGHT_PX, WIDTH_PX), dtype=np.uint8)
        tall = np.vstack([page] * COPIES)
        field = self.field()
        flat_tall = field.remap(tall, ColorMode.GRAY)

        # The rows of the first copy that the bend does not carry into another copy are the rows the short page gives
        expect(flat_tall.shape == tall.shape)
        expect(
            bool(
                np.all(
                    flat_tall[: HEIGHT_PX - EDGE_ROWS_PX]
                    == field.remap(page, ColorMode.GRAY)[: HEIGHT_PX - EDGE_ROWS_PX]
                )
            )
        )
        assert_expectations()
