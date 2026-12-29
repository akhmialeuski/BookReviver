"""Tests for the blocks of Layout, which put the lines Tesseract read in the reading order of the book."""

from typing import override

import pytest
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.numbers import NumberReader, ReadNumber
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
    return SeenLine(block=block, box=full.scaled(SCALE), words=[SeenWord(text=text, confidence=1.0)])


# The page number above the heading, and the line Tesseract read round it from the number and the dashes beside it
NUMBER: Rect = Rect(left=480, top=10, width=40, height=20)
DASHED: Rect = Rect(left=430, top=6, width=140, height=26)
# A running head on the line of the number, ending with it, and the part of its block left of the number, which is what
# Layout keeps of the block when it cuts the number out of it, and the parts of a block of the dashes round the number
RUNNING_HEAD: Rect = Rect(left=250, top=6, width=270, height=26)
HEAD_PART: Rect = Rect(left=250, top=6, width=230, height=26)
LEFT_DASH: Rect = Rect(left=430, top=6, width=50, height=26)
RIGHT_DASH: Rect = Rect(left=520, top=6, width=50, height=26)
# The number the number reader reads in the page number, and how sure it is of it
READ: ReadNumber = ReadNumber(text='29', confidence=0.9, rect=NUMBER)


class FixedNumbers(NumberReader):
    """A number reader that reads one number in one frame and none anywhere else, with no Tesseract.

    :ivar frames: Every frame it was asked to read.
    """

    def __init__(self, frame: Rect, number: ReadNumber | None) -> None:
        """Keep the number of the frame.

        :param frame: The frame it reads the number in, in the pixels of the image read.
        :type frame: Rect
        :param number: The number it reads there, or None for a reader that reads none.
        :type number: ReadNumber | None
        """
        super().__init__(Image.new('L', (1, 1)), None)
        self.frames: list[Rect] = []
        self._frame = frame
        self._known = number

    @override
    def read(self, rect: Rect) -> ReadNumber | None:
        """Read the number of the frame it knows.

        :param rect: The frame asked for.
        :type rect: Rect
        :returns: The number when the frame is the one it knows, else None.
        :rtype: ReadNumber | None
        """
        self.frames.append(rect)
        return self._known if rect == self._frame else None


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

        assert page.frames == {0: Rect.enclosing([frame, box]).scaled(SCALE)}


class TestPageNumbersOfPageBlocks:
    """Tests for PageBlocks.numbered and the page numbers of PageBlocks.arranged."""

    def test_a_page_number_is_one_line_of_the_number_read_in_place_of_the_lines_of_tesseract(self) -> None:
        """Verify the number read stands as the one word of a line framed by the block, the dashes read round it gone."""
        facts = stored((BlockKind.PAGE_NUMBER, NUMBER), (BlockKind.TITLE, HEADING))
        numbers = FixedNumbers(NUMBER.scaled(SCALE), READ)
        seen = (line('-29-', 0, DASHED), SEEN[0])

        page = PageBlocks.of(facts, SCALE).numbered(numbers).arranged(seen)

        assert [(seen.block, seen.box, seen.words) for seen in page.lines] == [
            (0, NUMBER.scaled(SCALE), (SeenWord(text=READ.text, confidence=READ.confidence),)),
            (1, SEEN[0].box, SEEN[0].words),
        ]
        assert page.numbers == frozenset({0})
        assert numbers.frames == [NUMBER.scaled(SCALE)]

    def test_a_page_number_the_reader_reads_nothing_in_gives_no_line(self) -> None:
        """Verify the lines of a page number the reader reads no number in are left out, the heading kept."""
        facts = stored((BlockKind.PAGE_NUMBER, NUMBER), (BlockKind.TITLE, HEADING))
        seen = (line('-29-', 0, DASHED), line('2', 0, NUMBER), SEEN[0])

        page = PageBlocks.of(facts, SCALE).numbered(FixedNumbers(NUMBER, None)).arranged(seen)

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [('heading', 0)]
        assert page.numbers == frozenset()

    def test_a_line_that_holds_little_of_a_page_number_stays_where_it_was(self) -> None:
        """Verify a line outside every block that only grazes a page number keeps its place after the blocks."""
        facts = stored((BlockKind.PAGE_NUMBER, NUMBER))
        grazing = line('note', 0, Rect(left=510, top=25, width=200, height=20))

        page = PageBlocks.of(facts, SCALE).numbered(FixedNumbers(NUMBER, None)).arranged([grazing])

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [('note', 0)]

    def test_a_running_head_layout_did_not_frame_keeps_its_words_and_the_number_in_them(self) -> None:
        """Verify a line of more text than the number stays whole after the blocks, and the number is not read twice."""
        facts = stored((BlockKind.PAGE_NUMBER, NUMBER), (BlockKind.TITLE, HEADING))
        head = line('ГЛАВА I. 29', 0, RUNNING_HEAD)

        page = PageBlocks.of(facts, SCALE).numbered(FixedNumbers(NUMBER.scaled(SCALE), READ)).arranged([head, SEEN[0]])

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [('heading', 0), ('ГЛАВА I. 29', 1)]
        assert page.numbers == frozenset()

    def test_a_number_cut_out_of_a_running_head_is_read_once_in_the_line_of_the_head(self) -> None:
        """Verify the line across the head and the number goes to the head, and the number gives no line of its own."""
        facts = stored((BlockKind.PAGE_HEADER, HEAD_PART), (BlockKind.PAGE_NUMBER, NUMBER))
        head = line('ГЛАВА I. 29', 0, RUNNING_HEAD)

        page = PageBlocks.of(facts, SCALE).numbered(FixedNumbers(NUMBER.scaled(SCALE), READ)).arranged([head])

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [('ГЛАВА I. 29', 0)]
        assert (page.frames, page.numbers) == ({0: HEAD_PART.scaled(SCALE)}, frozenset())

    def test_a_number_cut_out_of_its_dashes_is_read_once_as_the_number(self) -> None:
        """Verify the line of the number and its dashes goes to the number, though the parts of the dashes hold more."""
        facts = stored(
            (BlockKind.PAGE_HEADER, LEFT_DASH), (BlockKind.PAGE_NUMBER, NUMBER), (BlockKind.PAGE_HEADER, RIGHT_DASH)
        )

        page = (
            PageBlocks.of(facts, SCALE)
            .numbered(FixedNumbers(NUMBER.scaled(SCALE), READ))
            .arranged([line('-29-', 0, DASHED)])
        )

        assert [(seen.words[0].text, seen.block) for seen in page.lines] == [(READ.text, 0)]
        assert (page.frames, page.numbers) == ({0: NUMBER.scaled(SCALE)}, frozenset({0}))
