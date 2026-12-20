"""Tests for the printed lines of each column of a page, measured before and after a dewarping."""

import numpy as np
import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.column_lines import BodyColumns, ColumnLines
from bookreviver.plugins.geometry.mesh_warp import FlatteningField
from bookreviver.plugins.geometry.text_lines import LineSample
from bookreviver.plugins.kit.heron import Block
from tests.harness.images.synthetic import horizontal_line


class TestColumnLinesMeasure:
    """Tests for ColumnLines.measure and ColumnLines.match."""

    def test_equal_height_columns_are_verified_independently(self) -> None:
        """Align baselines without conflating rows on opposite sides of an odd-width page."""
        height, width = 400, 801
        scan = np.full((height, width), 255, dtype=np.uint8)
        for top in (60, 120, 180):
            scan[top : top + 5, 40:360] = 0
            scan[top : top + 5, 440:760] = 0

        original = ColumnLines.measure(scan, count=2, span=0)
        corrected = ColumnLines.measure(scan, count=2, span=21)
        field = FlatteningField(np.array([0.0, height - 1.0]), np.zeros((2, width, 2)))

        assert [len(lines) for lines in original.columns] == [3, 3]
        assert original.columns[1][0].left > width // 2
        assert len(original.match(corrected, field)) == len(original.rows)

        scan[:, width // 2 :] = 255
        missing = ColumnLines.measure(scan, count=2, span=0)
        assert not missing.rows
        assert not original.match(missing, field)

    def test_insufficient_column_width_is_rejected_before_splitting(self) -> None:
        """A preview with fewer samples than a line needs cannot establish a comparison."""
        scan = np.zeros((30, 40), dtype=np.uint8)
        assert not ColumnLines.measure(scan, count=2, span=0).rows


class TestColumnLinesScore:
    """Tests for ColumnLines.score."""

    def test_equal_count_cannot_substitute_a_different_row(self) -> None:
        """A straight but unrelated row must not replace a curved source row."""
        field = FlatteningField(np.array([0.0, 100.0]), np.zeros((2, 10, 2)))
        original = ColumnLines([[horizontal_line(20), horizontal_line(70)]])
        wrong = ColumnLines([[horizontal_line(20), horizontal_line(30)]])
        assert original.score(wrong, field) is ReviewReason.LOW_CONFIDENCE

    def test_long_column_cannot_hide_distortion_of_short_column(self) -> None:
        """A lower page median cannot compensate for increased curvature in the second column."""
        field = FlatteningField(np.array([0.0, 200.0]), np.zeros((2, 20, 2)))
        first = [horizontal_line(y) for y in (20, 50, 80, 110, 140)]
        second = [horizontal_line(y) for y in (20, 50)]

        left = [LineSample(x=row.x, y=row.y + np.sin(row.x)) for row in first]
        right = [LineSample(x=row.x + 10, y=row.y) for row in second]
        warped = [LineSample(x=row.x, y=row.y + np.sin(row.x)) for row in right]
        source = ColumnLines([left, right])

        assert source.score(ColumnLines([first, right]), field) == 0
        assert source.score(ColumnLines([first, warped]), field) is ReviewReason.NOT_APPLIED

    @pytest.mark.parametrize('ranking', [False, True])
    @pytest.mark.parametrize('gutter_on_left', [False, True])
    def test_losing_only_the_bent_end_cannot_win(self, *, ranking: bool, gutter_on_left: bool) -> None:
        """A truncated baseline must improve on columns shared with the original.

        :param ranking: Compare several methods or check one candidate.
        :type ranking: bool
        :param gutter_on_left: Place the missing part at the left binding.
        :type gutter_on_left: bool
        """
        rows = [horizontal_line(y) for y in (20, 70)]
        x = rows[0].x

        # Keep a strict majority of the row, with curvature only in the lost end.
        straight_end = x.size * 2 // 3
        distance = x[::-1] if gutter_on_left else x
        bend = np.maximum(distance - straight_end, 0) ** 2
        visible = bend == 0

        original = ColumnLines([[LineSample(x=x, y=row.y + bend) for row in rows]])
        shortened = ColumnLines([[LineSample(x=x[visible], y=row.y[visible]) for row in rows]])

        offsets = np.zeros((2, x.size, 2))
        heights = np.array([0.0, 100.0])
        identity = FlatteningField(heights, offsets)
        assert original.score(shortened, identity, require_improvement=not ranking) is ReviewReason.NOT_APPLIED

        offsets[:, :, 1] = bend
        correction = FlatteningField(heights, offsets)
        assert original.score(ColumnLines([rows]), correction, require_improvement=not ranking) == 0


class TestBodyColumnsFromBlocks:
    """Tests for BodyColumns.from_blocks."""

    def test_nested_note_is_excluded_before_warp_verification(self) -> None:
        """The same non-body overlap must be ineligible for type measurement and line verification."""
        size = (300, 400)
        paragraph = Block(BlockKind.TEXT, Rect(left=0, top=0, width=size[0], height=size[1]), None)
        note = Block(BlockKind.FOOTNOTE, Rect(left=0, top=260, width=size[0], height=100), None)

        expected = np.ones(size[::-1], dtype=np.float32)
        _, top, _, bottom = note.rect.pixel_bounds(*size)
        expected[top:bottom] = 0

        for blocks in ([paragraph, note], [note, paragraph]):
            columns = BodyColumns.from_blocks(blocks, size)
            np.testing.assert_array_equal(columns.labels, expected)


class TestBodyColumnsMeasure:
    """Tests for BodyColumns.measure."""

    def test_unequal_columns_are_independent_under_translation(self) -> None:
        """A spanning title must not join columns and a missing column must not disappear from scoring."""
        blocks = [
            Block(BlockKind.TITLE, Rect(left=0, top=0, width=900, height=45), None),
            Block(BlockKind.TEXT, Rect(left=20, top=60, width=230, height=300), None),
            Block(BlockKind.LIST_ITEM, Rect(left=300, top=60, width=500, height=300), None),
            Block(BlockKind.FOOTNOTE, Rect(left=0, top=390, width=900, height=80), None),
        ]
        body = BodyColumns.from_blocks(blocks, (900, 500))
        assert body.count == 2

        image = np.full((500, 900), 255, dtype=np.uint8)
        image[20:30] = 0
        image[400:410] = 0
        for y in (80, 160, 240):
            image[y : y + 10, 20:250] = 0
            image[y : y + 10, 300:800] = 0

        original = body.measure(image, 0, separate_diagonals=True)
        assert [len(c) for c in original.columns] == [3, 3]

        offsets = np.zeros((2, 900, 2))
        offsets[:, :, 0] = -80
        field = FlatteningField(np.array([0.0, 499.0]), offsets)
        moved = np.roll(image, 80, axis=1)
        candidate = body.measure(moved, 0, separate_diagonals=True, field=field)
        assert len(original.match(candidate, field)) == 6

        moved[:, 380:] = 255
        missing = body.measure(moved, 0, separate_diagonals=True, field=field)
        assert not missing.rows

    def test_no_body_means_no_line_evidence(self) -> None:
        """A page of pictures cannot be verified using unrelated edges."""
        body = BodyColumns.from_blocks([], (600, 400))
        assert not body.measure(np.zeros((400, 600), dtype=np.uint8), 0, separate_diagonals=False).rows
