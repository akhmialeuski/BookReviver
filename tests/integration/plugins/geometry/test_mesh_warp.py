"""Tests for the mesh file that records the field that straightens a bent page."""

import json
from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError
from bookreviver.plugins.geometry.mesh_warp import FlatteningField
from tests.harness.images.meshes import (
    BOTTOM_PX,
    GRID_COLUMNS,
    GRID_ROWS,
    HEIGHT_PX,
    TOLERANCE_PX,
    TOP_PX,
    WIDTH_PX,
    bowed,
)

if TYPE_CHECKING:
    from pathlib import Path

MESH_NAME: str = 'mesh.json'
ENCODING: str = 'utf-8'


class TestMeshFile:
    """Tests for the mesh file of a field."""

    def test_the_file_holds_the_grid_of_the_places_each_node_is_taken_from(self, tmp_path: Path) -> None:
        """Verify the file has the size of the page and a grid of 45 rows and 31 columns of places on the bent page.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        target = tmp_path / MESH_NAME
        FlatteningField.from_mesh(bowed(TOP_PX, BOTTOM_PX), WIDTH_PX).write(HEIGHT_PX, target)
        document = json.loads(target.read_text(encoding=ENCODING))
        grid = np.array(document['grid'])
        expect((document['width'], document['height']) == (WIDTH_PX, HEIGHT_PX))
        expect(grid.shape == (GRID_ROWS, GRID_COLUMNS, 2))
        # The left edge of the flat page is taken from the left edge of the bent one, and the right from the right
        expect(bool(np.allclose(grid[:, 0, 0], 0, atol=TOLERANCE_PX)))
        expect(bool(np.allclose(grid[:, -1, 0], WIDTH_PX - 1, atol=TOLERANCE_PX)))
        assert_expectations()

    def test_a_file_that_cannot_be_written_is_a_conflict(self, tmp_path: Path) -> None:
        """Verify a path in a directory that does not exist fails with a message, not with an OS error.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        field = FlatteningField.from_mesh(bowed(TOP_PX, BOTTOM_PX), WIDTH_PX)
        with pytest.raises(ConflictError, match='cannot be written'):
            field.write(HEIGHT_PX, tmp_path / 'missing' / MESH_NAME)
