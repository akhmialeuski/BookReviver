"""Tests for the block of lines a step of Recognition or Proofreading sends to a model."""

import io

from PIL import Image

from bookreviver.domain.geometry import Rect
from bookreviver.plugins.kit.blocks import BLOCK_FORMAT, cropped_block

PAGE_SIZE: tuple[int, int] = (400, 300)


class TestCroppedBlock:
    """Tests for cropped_block."""

    def test_the_lines_are_cut_with_half_a_line_of_white_round_them(self) -> None:
        """Verify the frame round the lines grows by half the median height of a line on every side."""
        boxes = [Rect(left=100, top=100, width=200, height=20), Rect(left=120, top=130, width=100, height=20)]

        cut = Image.open(io.BytesIO(cropped_block(Image.new('L', PAGE_SIZE), boxes)))

        assert (cut.format, cut.size) == (BLOCK_FORMAT, (220, 70))

    def test_a_block_at_the_edge_is_cut_within_the_page(self) -> None:
        """Verify the white round a block never reaches past the edges of the page."""
        boxes = [Rect(left=0, top=290, width=400, height=10)]

        cut = Image.open(io.BytesIO(cropped_block(Image.new('L', PAGE_SIZE), boxes)))

        assert cut.size == (400, 15)
