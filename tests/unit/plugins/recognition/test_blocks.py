"""Tests for the blocks of Layout, which put the lines Tesseract read in the reading order of the book."""

import pytest

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.recognition.blocks import PageBlocks
from bookreviver.plugins.recognition.seen import SeenLine, SeenWord

# The size of the image read over the size of the full image, which the blocks are stored in
SCALE: float = 0.5
# Two columns of a page, a picture between the heading and the columns, and the heading above them, in the full pixels
# of the page and in the order Layout reads them
HEADING: Rect = Rect(left=100, top=40, width=800, height=60)
PICTURE: Rect = Rect(left=100, top=120, width=800, height=200)
LEFT: Rect = Rect(left=100, top=340, width=380, height=600)
RIGHT: Rect = Rect(left=520, top=340, width=380, height=600)


def stored(*blocks: tuple[BlockKind, Rect]) -> dict[str, object]:
    """Build the data of an input that carries blocks of Layout.

    :param blocks: The kind and the frame of each block, in reading order and in the full pixels of the page.
    :type blocks: tuple[BlockKind, Rect]
    :returns: The data.
    :rtype: dict[str, object]
    """
    return {
        VersionData.BLOCKS.value: [
            {LayoutRegion.KIND_KEY: kind.value, LayoutRegion.RECT_KEY: rect.to_data()} for kind, rect in blocks
        ]
    }


def line(text: str, block: int, full: Rect) -> SeenLine:
    """Build a line Tesseract read, in the pixels of the image it read.

    :param text: The one word of the line.
    :type text: str
    :param block: Number of the block of Tesseract.
    :type block: int
    :param full: Frame of the line in the full pixels of the page.
    :type full: Rect
    :returns: The line.
    :rtype: SeenLine
    """
    box = full.scaled(SCALE)
    return SeenLine(block=block, box=box, words=[SeenWord(text=text, confidence=1.0, box=box)])


def joined(block: int, *words: tuple[str, Rect]) -> SeenLine:
    """Build a line Tesseract read across blocks, in the pixels of the image it read.

    :param block: Number of the block of Tesseract.
    :type block: int
    :param words: The text and the frame of each word, left to right, in the full pixels of the page.
    :type words: tuple[str, Rect]
    :returns: The line, framed round all its words.
    :rtype: SeenLine
    """
    seen = [SeenWord(text=text, confidence=1.0, box=full.scaled(SCALE)) for text, full in words]
    return SeenLine(block=block, box=Rect.enclosing([word.box for word in seen]), words=seen)


# Tesseract read the two columns as one block, line by line across both, read text inside the picture, and found a
# note in the margin that no block of Layout holds
SEEN: tuple[SeenLine, ...] = (
    line('heading', 0, Rect(left=120, top=50, width=500, height=40)),
    line('drawing', 1, Rect(left=200, top=200, width=300, height=30)),
    line('left-1', 2, Rect(left=110, top=350, width=360, height=30)),
    line('right-1', 2, Rect(left=530, top=350, width=360, height=30)),
    line('left-2', 2, Rect(left=110, top=400, width=360, height=30)),
    line('right-2', 2, Rect(left=530, top=400, width=360, height=30)),
    line('note', 3, Rect(left=920, top=500, width=60, height=30)),
)


class TestPageBlocks:
    """Tests for PageBlocks.of and PageBlocks.arranged."""

    def test_the_lines_are_read_block_by_block_in_the_order_of_layout(self) -> None:
        """Verify the columns Tesseract read across are read one after the other, with the note no block holds last."""
        facts = stored(
            (BlockKind.TITLE, HEADING), (BlockKind.PICTURE, PICTURE), (BlockKind.TEXT, LEFT), (BlockKind.TEXT, RIGHT)
        )

        page = PageBlocks.of(facts, SCALE).arranged(SEEN)

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [
            ('heading', 0),
            ('left-1', 1),
            ('left-2', 1),
            ('right-1', 2),
            ('right-2', 2),
            ('note', 3),
        ]
        assert page.frames == {0: HEADING.scaled(SCALE), 1: LEFT.scaled(SCALE), 2: RIGHT.scaled(SCALE)}

    def test_a_page_whose_input_carries_no_blocks_keeps_the_reading_of_tesseract(self) -> None:
        """Verify the lines and the blocks of Tesseract stand as read when Layout gave the input nothing."""
        page = PageBlocks.of({}, SCALE).arranged(SEEN)

        assert (page.lines, page.frames) == (SEEN, {})

    def test_a_block_of_a_kind_no_release_knows_is_left_out(self) -> None:
        """Verify a block of an unknown kind, one without a frame and one that is no mapping at all are passed over."""
        facts = stored((BlockKind.TEXT, LEFT))
        blocks = facts[VersionData.BLOCKS.value]
        assert isinstance(blocks, list)
        blocks.extend(
            [
                {LayoutRegion.KIND_KEY: 'scroll', LayoutRegion.RECT_KEY: RIGHT.to_data()},
                {LayoutRegion.KIND_KEY: BlockKind.TEXT.value},
                'text',
            ]
        )

        page = PageBlocks.of(facts, SCALE).arranged(SEEN)

        assert page.frames == {0: LEFT.scaled(SCALE)}

    def test_a_caption_inside_a_picture_and_a_line_joined_across_the_columns_are_kept(self) -> None:
        """Verify the smaller of two blocks that hold a line takes it, and a line across two columns goes to the larger part."""
        caption = Rect(left=300, top=260, width=400, height=50)
        facts = stored(
            (BlockKind.PICTURE, PICTURE), (BlockKind.CAPTION, caption), (BlockKind.TEXT, LEFT), (BlockKind.TEXT, RIGHT)
        )
        seen = (
            line('caption', 1, Rect(left=320, top=270, width=360, height=30)),
            line('joined', 2, Rect(left=110, top=350, width=600, height=30)),
        )

        page = PageBlocks.of(facts, SCALE).arranged(seen)

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [('caption', 0), ('joined', 1)]
        assert page.frames == {0: caption.scaled(SCALE), 1: LEFT.scaled(SCALE)}

    def test_a_caption_line_a_pixel_past_its_frame_stays_in_the_caption(self) -> None:
        """Verify a caption that holds nearly as much of its line as the picture round it takes the line."""
        caption = Rect(left=300, top=260, width=400, height=50)
        facts = stored((BlockKind.PICTURE, PICTURE), (BlockKind.CAPTION, caption))
        seen = (line('caption', 0, Rect(left=299, top=270, width=400, height=30)),)

        page = PageBlocks.of(facts, SCALE).arranged(seen)

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [('caption', 0)]

    @pytest.mark.parametrize(
        ('column', 'box'),
        [
            pytest.param(
                Rect(left=650, top=100, width=340, height=400),
                Rect(left=400, top=200, width=340, height=30),
                id='a-third-in-the-picture',
            ),
            pytest.param(
                Rect(left=520, top=100, width=340, height=400),
                Rect(left=130, top=200, width=730, height=30),
                id='joined-across-the-picture-and-the-column',
            ),
        ],
    )
    def test_a_line_that_only_reaches_into_a_picture_goes_to_the_column_beside_it(
        self, column: Rect, box: Rect
    ) -> None:
        """Verify a picture that holds only part of a line leaves it to the printed block, so its words are read.

        :param column: The column of text beside the picture.
        :type column: Rect
        :param box: The line, partly in the picture and partly in the column.
        :type box: Rect
        """
        picture = Rect(left=100, top=100, width=400, height=400)
        facts = stored((BlockKind.PICTURE, picture), (BlockKind.TEXT, column))

        page = PageBlocks.of(facts, SCALE).arranged((line('words', 0, box),))

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [('words', 0)]

    def test_the_lines_layout_missed_above_and_below_a_block_are_two_blocks(self) -> None:
        """Verify a block of Tesseract that Layout framed in the middle gives two crops, neither of which holds it."""
        middle = Rect(left=100, top=300, width=800, height=100)
        seen = tuple(
            line(text, 0, Rect(left=110, top=top, width=780, height=30))
            for text, top in (('above-1', 100), ('above-2', 150), ('framed-1', 320), ('framed-2', 350), ('below', 500))
        )

        page = PageBlocks.of(stored((BlockKind.TEXT, middle)), SCALE).arranged(seen)

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [
            ('framed-1', 0),
            ('framed-2', 0),
            ('above-1', 1),
            ('above-2', 1),
            ('below', 2),
        ]

    def test_a_line_mostly_outside_two_overlapping_blocks_is_loose(self) -> None:
        """Verify the ground two blocks share is counted once, so a line they cover less than half of goes after them."""
        text = Rect(left=100, top=100, width=400, height=400)
        footnote = Rect(left=300, top=100, width=200, height=400)
        facts = stored((BlockKind.TEXT, text), (BlockKind.FOOTNOTE, footnote))

        page = PageBlocks.of(facts, SCALE).arranged(
            (line('outside', 0, Rect(left=350, top=200, width=500, height=30)),)
        )

        assert (page.lines[0].block, page.frames) == (0, {})

    def test_a_frame_too_narrow_for_its_line_is_widened_to_it(self) -> None:
        """Verify a vision model is shown the whole of a line that reaches past the frame of its block."""
        frame = Rect(left=100, top=90, width=480, height=60)
        box = Rect(left=100, top=100, width=800, height=40)

        page = PageBlocks.of(stored((BlockKind.TEXT, frame)), SCALE).arranged((line('long', 0, box),))

        assert page.frames == {0: Rect(left=100, top=90, width=800, height=60).scaled(SCALE)}

    def test_a_frame_that_overlaps_its_neighbour_by_a_pixel_is_widened_to_its_line(self) -> None:
        """Verify a neighbour the frame meets by a strip thinner than half a line leaves the frame free to widen."""
        frame = Rect(left=100, top=90, width=480, height=60)
        neighbour = Rect(left=100, top=149, width=800, height=200)
        box = Rect(left=100, top=100, width=800, height=40)

        page = PageBlocks.of(stored((BlockKind.TEXT, frame), (BlockKind.TEXT, neighbour)), SCALE).arranged(
            (line('long', 0, box),)
        )

        assert page.frames == {0: Rect(left=100, top=90, width=800, height=60).scaled(SCALE)}

    def test_the_lines_tesseract_joined_across_two_columns_are_cut_into_their_columns(self) -> None:
        """Verify each column keeps its part of every joined line, so no column is left without lines."""
        facts = stored((BlockKind.TEXT, LEFT), (BlockKind.TEXT, RIGHT))
        seen = tuple(
            joined(
                0,
                (f'left-{row}', Rect(left=110, top=top, width=170, height=30)),
                (f'left-{row}b', Rect(left=290, top=top, width=170, height=30)),
                (f'right-{row}', Rect(left=530, top=top, width=360, height=30)),
            )
            for row, top in ((1, 350), (2, 400))
        )

        page = PageBlocks.of(facts, SCALE).arranged(seen)

        assert [(seen.text, seen.block) for seen in page.lines] == [
            ('left-1 left-1b', 0),
            ('left-2 left-2b', 0),
            ('right-1', 1),
            ('right-2', 1),
        ]
        assert page.frames == {0: LEFT.scaled(SCALE), 1: RIGHT.scaled(SCALE)}
