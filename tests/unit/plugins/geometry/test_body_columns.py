"""Verify the assignment of body pixels to independently measured columns."""

import numpy as np

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.geometry.column_lines import BodyColumns
from bookreviver.plugins.geometry.mesh_warp import FlatteningField, full_scan_grid
from bookreviver.plugins.kit.heron import Block


def test_unequal_columns_are_independent_under_translation() -> None:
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


def test_no_body_means_no_line_evidence() -> None:
    """A page of pictures cannot be verified using unrelated edges."""
    body = BodyColumns.from_blocks([], (600, 400))
    assert not body.measure(np.zeros((400, 600), dtype=np.uint8), 0, separate_diagonals=False).rows


def test_grid_includes_every_edge_with_one_uniform_scale() -> None:
    """Extend an asymmetric model crop on all sides without changing aspect ratio."""
    x, y = np.meshgrid(np.linspace(30, 175, 7), np.linspace(10, 92, 5))
    predicted = np.stack([x, y], axis=-1)
    result, scale = full_scan_grid(predicted, 201, 101)
    np.testing.assert_allclose(scale, 1 + (30 + 25) / 200)
    assert np.max(result[:, 0, 0]) <= 0
    assert np.min(result[:, -1, 0]) >= 200
    assert np.max(result[0, :, 1]) <= 0
    assert np.min(result[-1, :, 1]) >= 100


def test_identity_needs_no_padding() -> None:
    """Preserve a model grid covering the entire scan exactly."""
    x, y = np.meshgrid(np.linspace(0, 200, 7), np.linspace(0, 100, 5))
    grid = np.stack([x, y], axis=-1)
    result, scale = full_scan_grid(grid, 201, 101)
    assert scale == 1
    np.testing.assert_array_equal(result, grid)


def test_nested_note_is_excluded_before_warp_verification() -> None:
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
