"""Setting the borders of the content of a page, which are recorded and cut by nobody here.

``geometry.crop`` finds where the text and the pictures of a page lie and records that frame. The page itself stays as
it is: the step hands on the image of its input, the same size and the same pixels, with the identity as its transform,
so a border that is moved on the canvas moves a box over a picture that does not change. The cutting is done later by
``geometry.normalize``, which cuts the block out and puts it on the page of the book, as ScanTailor cuts at the output
and not at Select Content. The frame is recorded in the pixels of the page, as ``frame`` and as ``content_frame``, which
the steps after it carry on.

The page is shrunk and made black and white, by the method of Otsu or by a threshold that follows the light of the
neighbourhood. The specks of the ink are cleaned away, and so are the lines that touch the edge of the sheet, which are
the edge of the paper and not its content. Then the ink is smeared with a rectangle whose sides are shares of the page,
so the step behaves the same at any resolution of the scan, and the dense blocks that come of it are joined into the
frame. A block is kept by the ink it holds and by how full it is, and a glyph is never cut.

A side of the sheet that lies on the edge of the scan, which ``geometry.perspective`` records in ``cut_edges``, may hold
text that the scanner cut, so the lines that touch it are kept, and a frame that comes to such a side is marked for
review, because the margin on that side is not known. Even there, ink that is not text is cleaned: a piece that runs
along the side for many lines of text, or is a large dark area, is a border or a shadow of the scan. After the smear, a
narrow tall strip in the outer margin at the left or the right of the page and a small stain in a corner are dropped as
well, while the text lies elsewhere. How tall a line of text is, the page tells by its own glyphs, so the cleaning
follows the size of the print.

A mark that a reader or the years left in a side margin is dropped too: a speck or a cross beside the lines of text,
and a stroke of a pen that runs from the text out into the margin, which ``text_column`` tells by their shape. Such a
mark may be a note written by hand, so a page that loses one is marked for review. A page with no ink to speak of is
left as it is and marked for review. A frame the user gave as a ``rect`` edit replaces the search.

The step also measures the distance between the lines of text of the frame, from the profile of its ink along the rows,
and records it as the line height of the page for ``geometry.normalize`` and for the measuring of the book.
"""

from typing import TYPE_CHECKING, override

import cv2
import numpy as np
from attrs import frozen
from PIL import Image
from pydantic import Field, model_validator

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.sides import SheetEdge
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.step_measures import StepMeasure
from bookreviver.domain.step_settings import Binarization, CropMethod
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.text_column import InkBlocks, Smear, TextColumn
from bookreviver.plugins.kit.base import METHOD_TITLE, ModelProcessor, Params
from bookreviver.plugins.kit.cv_image import (
    COLOR_PLANES,
    MANUAL_CONFIDENCE,
    MIN_TONE_CONTRAST,
    NO_IMAGE,
    WHITE,
    OtsuSplit,
    color_mode_of,
    content_frame_of,
    frame_slices,
    image_data,
    line_pitch,
    odd_size,
    read_samples,
    settle_review,
    source_size_data,
)
from bookreviver.plugins.kit.heron import detect, install_layout_model, projection_bands
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.plugins.kit.cv_image import Indices, Samples
    from bookreviver.plugins.kit.heron import Block
    from bookreviver.ports.processing import StepInput

# The parameter of the versions of this step before it stopped cutting, which a stored recipe may still hold
LEGACY_MARGIN_PARAM: str = 'margin_percent'
# The longer side in pixels the page is shrunk to for the search of the frame, since the blocks of text show at it
SEARCH_LONG_SIDE_PX: int = 1_000
# The least ink a block holds to be kept, as a share of the area of the page, and the least share of the smeared block
# that the ink fills, which drop the specks and the sparse bands the smear makes of them
MIN_BLOCK_INK_SHARE: float = 0.0001
MIN_BLOCK_FILL: float = 0.1
# Side of the neighbourhood of the adaptive threshold as a share of the longer side, and what the threshold lies below
# the mean of the neighbourhood, in samples
ADAPTIVE_BLOCK_SHARE: float = 0.03
MIN_ADAPTIVE_BLOCK: int = 3
ADAPTIVE_OFFSET: int = 10
# How many heights of a glyph a piece of ink that touches a side may run along it, and how many it may measure on both
# its sides, before it is a border or a shadow of the scan and not text. A cut line of text is a few glyphs long and one
# glyph high, so it stays
EDGE_RUN_HEIGHTS: float = 10.0
EDGE_BLOB_HEIGHTS: float = 3.0
# The smallest area, in pixels of the shrunk page, of a piece of ink that counts as a glyph when the height of a line of
# text is measured, which leaves the dust out of the median
GLYPH_MIN_AREA_PX: int = 20
# A block is a strip of a shadow or a border when it lies wholly in the outer share of the width of the page at the left
# or the right side, is narrower than the second share, and is at least this many times as tall as it is wide: a line of
# text is wide, and a number or a glyph of a margin is not taller than it is wide by this much
STRIP_ZONE_SHARE: float = 0.1
STRIP_WIDTH_SHARE: float = 0.08
STRIP_MIN_ASPECT: float = 2.0
# A block that touches two sides of the page is a stain of the corner, not text, when it is smaller than this share of
# the page in both directions
CORNER_BLOCK_SHARE: float = 0.25
# Room the frame keeps round the blocks, in pixels of the shrunk page, since the edge of the ink of the full page falls
# between two pixels of the shrunk one
FRAME_ROOM_PX: int = 2
# How close the frame is to a side of the page to come to it, as a share of the size of the page
EDGE_TOLERANCE_SHARE: float = 0.01


def cut_edges_of(facts: MetadataMap) -> frozenset[SheetEdge]:
    """Read the sides of the sheet that lie on the edge of the scan from the data of the input of a step.

    :param facts: Data of the input version, which ``geometry.perspective`` filled in.
    :type facts: MetadataMap
    :returns: The sides, none when the data names none.
    :rtype: frozenset[SheetEdge]
    """
    stated = facts.get(VersionData.CUT_EDGES)
    if not isinstance(stated, list):
        return frozenset[SheetEdge]()
    return frozenset(SheetEdge(edge) for edge in stated)


class CropParams(Params):
    """How the content is found.

    ``CropMethod.LAYOUT`` detects regions directly on the input scan before the Layout stage.
    A recipe saved while the step still cut the page may hold its ``margin_percent``, which is left out, since the step
    cuts nothing and the margins of the page are set by ``geometry.normalize``.

    :ivar method: Whether to check isolated margin ink against the detected page layout.
    :ivar binarization: How the page is made black and white to find its ink.
    :ivar noise_min_area: Ink smaller than this many pixels of the shrunk page is dust and is cleaned away.
    """

    method: CropMethod = Field(
        default=CropMethod.INK_BLOCKS,
        title=METHOD_TITLE,
        description='Use Docling Heron on this scan to exclude isolated side stains alongside paragraphs.',
    )
    binarization: Binarization = Field(
        default=Binarization.OTSU,
        title='Black and white',
        description='How the page is made black and white to find its ink',
    )
    noise_min_area: int = Field(
        default=4,
        ge=0,
        le=10_000,
        title='Smallest speck',
        description='Ink smaller than this, in pixels of the page shrunk to a thousand, is dust',
    )

    @model_validator(mode='before')
    @classmethod
    def drop_legacy_margin(cls, raw: object) -> object:
        """Leave out the margin that the step took before it stopped cutting the page.

        :param raw: The parameters as a recipe or a form gives them.
        :type raw: object
        :returns: The parameters without the legacy margin, or the value as it came when it is not a mapping.
        :rtype: object
        """
        if isinstance(raw, dict):
            return {name: value for name, value in raw.items() if name != LEGACY_MARGIN_PARAM}
        return raw


@frozen(kw_only=True)
class Frame:
    """The frame of the content of a page.

    :ivar rect: The frame in the pixels of the image it was searched on.
    :ivar excluded: Whether the search left out ink that could be a note written by hand: a mark or a stroke in a
                    margin, or ink no layout region holds.
    :ivar confidence: How sure the search is of the frame, from 0 to 1.
    """

    rect: Rect
    confidence: float
    excluded: bool = False


class FrameSearch:
    """Finds the frame of the content of a page by its ink."""

    def __init__(self, image: Samples, params: CropParams, cut_edges: frozenset[SheetEdge]) -> None:
        """Shrink the page and make it black and white.

        :param image: The samples of the page.
        :type image: Samples
        :param params: The parameters of the step.
        :type params: CropParams
        :param cut_edges: Sides of the sheet that lie on the edge of the scan.
        :type cut_edges: frozenset[SheetEdge]
        """
        height, width = image.shape[:2]
        shrink = min(1.0, SEARCH_LONG_SIDE_PX / max(height, width))
        size = (max(1, round(width * shrink)), max(1, round(height * shrink)))

        self._small = cv2.resize(image, size, interpolation=cv2.INTER_AREA)

        # The ratios that turn a place of the shrunk page into a place of the page
        self._to_page = np.array([width / size[0], height / size[1]])
        self._page_size = np.array([width, height])

        self._params = params
        self._cut_edges = cut_edges

        gray = cv2.cvtColor(self._small, cv2.COLOR_BGR2GRAY) if self._small.ndim == COLOR_PLANES else self._small
        self._gray = np.asarray(gray, dtype=np.uint8)
        self._split = OtsuSplit.of(self._gray)
        self._ink = self._binarize()

        self._smear = Smear.of(self._ink.shape)

    def find(self, regions: tuple[Block, ...] = ()) -> Frame | None:
        """Search the frame.

        :param regions: Optional layout detections on the same image before downsampling.
        :type regions: tuple[Block, ...]
        :returns: The frame in the pixels of the page, or None when the page has no ink that parts from its paper.
        :rtype: Frame | None
        """
        if self._split.contrast < MIN_TONE_CONTRAST:
            return None

        blocks = self._blocks(regions=regions)
        if blocks is None:
            return None

        boxes, confidence, excluded = blocks
        left, top = boxes[:, cv2.CC_STAT_LEFT].min(), boxes[:, cv2.CC_STAT_TOP].min()
        right = (boxes[:, cv2.CC_STAT_LEFT] + boxes[:, cv2.CC_STAT_WIDTH]).max()
        bottom = (boxes[:, cv2.CC_STAT_TOP] + boxes[:, cv2.CC_STAT_HEIGHT]).max()

        first = np.maximum((np.array([left, top]) - FRAME_ROOM_PX) * self._to_page, 0)
        last = np.minimum((np.array([right, bottom]) + FRAME_ROOM_PX) * self._to_page, self._page_size)
        rect = Rect(
            left=float(first[0]), top=float(first[1]), width=float(last[0] - first[0]), height=float(last[1] - first[1])
        )

        return Frame(rect=rect, confidence=confidence, excluded=excluded)

    def _blocks(self, regions: tuple[Block, ...]) -> tuple[Indices, float, bool] | None:
        """Smear the ink into blocks and keep the ones that hold enough of it and are full enough.

        :param regions: Layout detections used to check isolated side marks.
        :type regions: tuple[Block, ...]
        :returns: The statistics of the kept blocks, one row each as OpenCV gives them, and the share of the ink of the
                  page that the kept blocks hold, and whether a mark was left out. None when no block is kept.
        :rtype: tuple[Indices, float, bool] | None
        """
        ink, column, struck = self._without_strokes()

        blocks = self._smear.blocks(ink)
        labels, stats, ink_per_block = blocks.labels, blocks.stats, blocks.ink

        kept = (ink_per_block >= MIN_BLOCK_INK_SHARE * ink.size) & (
            ink_per_block >= MIN_BLOCK_FILL * stats[:, cv2.CC_STAT_AREA]
        )
        kept[0] = False  # Label 0 is the background

        if not kept.any():
            return None

        kept, marked = self._without_marks(kept=kept, blocks=blocks, column=column, regions=regions)

        # A mark left out might be a note written by hand, so every one of them asks for review
        excluded = struck or marked
        if regions:
            supported = self._supported(stats=stats, regions=regions)
            if (kept & supported).any():
                # An unlabeled component might be handwritten marginalia. Ask for review
                # on every exclusion, irrespective of its area or confidence score.
                excluded |= bool((kept & ~supported).any())
                kept &= supported

            bands = self._separate_margins(ink=np.where(kept[labels], ink, 0), regions=regions)
            if bands is not None:
                return bands, float(bands[:, cv2.CC_STAT_AREA].sum()) / np.count_nonzero(ink), True

        return stats[kept], float(ink_per_block[kept].sum()) / np.count_nonzero(ink), excluded

    def _without_marks(
        self,
        kept: NDArray[np.bool_],
        blocks: InkBlocks,
        column: TextColumn | None,
        regions: tuple[Block, ...],
    ) -> tuple[NDArray[np.bool_], bool]:
        """Drop the strays of the edge of the sheet and the marks in a margin, while the text lies elsewhere.

        :param kept: Which blocks hold enough ink to be kept.
        :type kept: NDArray[np.bool_]
        :param blocks: The smeared blocks of the page.
        :type blocks: InkBlocks
        :param column: The lines of text of the page, or None when its glyphs could not be measured.
        :type column: TextColumn | None
        :param regions: Layout detections, whose region vouches for the ink it covers.
        :type regions: tuple[Block, ...]
        :returns: The blocks still kept, and whether a mark was dropped.
        :rtype: tuple[NDArray[np.bool_], bool]
        """
        without_strays = kept & ~self._strays(blocks.stats)
        if without_strays.any():
            kept = without_strays

        if column is None:
            return kept, False

        # A layout region vouches for the ink it covers, so a mark it holds stays
        marks = column.marks(blocks, kept)
        if regions:
            marks &= ~self._covered(stats=blocks.stats, regions=regions)

        without_marks = kept & ~marks
        if not without_marks.any():
            return kept, False
        return without_marks, bool(marks.any())

    def _separate_margins(self, ink: Samples, regions: tuple[Block, ...]) -> Indices | None:
        """Split accidental bridges made by closing, without cutting through a column of original ink.

        :param ink: Original ink belonging to retained blocks, before morphological closing.
        :type ink: Samples
        :param regions: Layout detections in the input coordinates.
        :type regions: tuple[Block, ...]
        :returns: Ink bounds and counts after removing isolated outer bands, or None to keep the original blocks.
        :rtype: Indices | None
        """
        # Vertical projection (the X cut of XY-cut) gives an exact separator: a column with no ink
        # anywhere on the page. A detached accent and its letter in the same columns stay together.
        columns = np.flatnonzero(ink.any(axis=0))
        cuts = np.flatnonzero(np.diff(columns) > 1) + 1
        if not cuts.size:
            return None
        bounds = []
        for band in np.split(columns, cuts):
            start = int(band[0])
            strip = ink[:, start : int(band[-1]) + 1]
            _, top, width, height = cv2.boundingRect(strip)
            bounds.append((start, top, width, height, np.count_nonzero(strip)))
        stats = np.asarray(bounds, dtype=np.int_)
        # Only trim outer bands. Preserve inter-column material and fall back to the block
        # decision if the detector cannot vouch for any part of the print.
        kept = np.flatnonzero(self._supported(stats=stats, regions=regions))
        if not kept.size or (kept[0] == 0 and kept[-1] == len(stats) - 1):
            return None
        return stats[kept[0] : kept[-1] + 1]

    def _without_strokes(self) -> tuple[Samples, TextColumn | None, bool]:
        """Clean the ink, find the lines of text in it, and take out the strokes of a pen that reach into a margin.

        :returns: The ink as 255 on 0, the lines of text or None when the glyphs of the page could not be measured, and
                  whether a stroke was taken out.
        :rtype: tuple[Samples, TextColumn | None, bool]
        """
        ink, glyph_height = self._cleaned()
        if glyph_height is None:
            return ink, None, False

        column = TextColumn(ink=ink, glyph_height=glyph_height, smear=self._smear)
        strokes = column.strokes()
        if not strokes.any():
            return ink, column, False

        # The marks are measured on the pieces of the ink the blocks are smeared from, so the column is found again on
        # the ink without the strokes. A stroke is taller than a glyph and part of no line, so the lines stay the same
        ink = column.without(strokes)
        return ink, TextColumn(ink=ink, glyph_height=glyph_height, smear=self._smear), True

    def _supported(self, stats: Indices, regions: tuple[Block, ...]) -> NDArray[np.bool_]:
        """Test lateral isolation by intersecting ink boxes with layout regions on the original scan.

        :param stats: Connected components in the reduced image.
        :type stats: Indices
        :param regions: Classified regions in input pixels.
        :type regions: tuple[Block, ...]
        :returns: Components eligible for the content frame.
        :rtype: NDArray[np.bool_]
        """
        # Keep whole ink components, since a detector rectangle may stop inside the last glyph.
        # Only reject side marks alongside body text. Unclassified headers and footers remain eligible.
        top = stats[:, cv2.CC_STAT_TOP] * self._to_page[1]
        bottom = top + stats[:, cv2.CC_STAT_HEIGHT] * self._to_page[1]

        beside = np.zeros(len(stats), dtype=bool)

        # Test containment in the union of vertical projections. Splitting a
        # paragraph into adjoining detections cannot make a side stain eligible.
        # A genuine gap remains open for unclassified print.
        body = [region for region in regions if region.kind in BlockKind.body()]
        for band in projection_bands(body, columns=False, join_touching=True):
            end = max(item.rect.top + item.rect.height for item in band)
            beside |= (top >= band[0].rect.top) & (bottom <= end)

        return ~beside | self._covered(stats=stats, regions=regions)

    def _covered(self, stats: Indices, regions: tuple[Block, ...]) -> NDArray[np.bool_]:
        """Tell which blocks of ink a layout region overlaps.

        :param stats: Connected components in the reduced image.
        :type stats: Indices
        :param regions: Classified regions in input pixels.
        :type regions: tuple[Block, ...]
        :returns: One flag for each block, set for one that overlaps a region.
        :rtype: NDArray[np.bool_]
        """
        left = stats[:, cv2.CC_STAT_LEFT] * self._to_page[0]
        right = left + stats[:, cv2.CC_STAT_WIDTH] * self._to_page[0]
        top = stats[:, cv2.CC_STAT_TOP] * self._to_page[1]
        bottom = top + stats[:, cv2.CC_STAT_HEIGHT] * self._to_page[1]

        covered = np.zeros(len(stats), dtype=np.bool_)
        for region in regions:
            box = region.rect
            # Positive intersection of half-open rectangles requires overlap on
            # both axes. A wide header must not protect a gutter stain below it.
            horizontal = (right > box.left) & (left < box.left + box.width)
            vertical = (bottom > box.top) & (top < box.top + box.height)
            covered |= horizontal & vertical

        return covered

    def _strays(self, stats: Indices) -> NDArray[np.bool_]:
        """Tell which blocks are the shadow, the border or the stain of the edge of the sheet and not text.

        Two kinds of block are told. A strip lies in the outer margin at the left or the right of the page, is narrow,
        and is far taller than it is wide: a line of text is wide, so a tall sliver is no line. A corner block is small
        and touches two sides of the page, where the dark corner of a sheet shows, and no text starts.

        :param stats: The statistics of every smeared block, one row each as OpenCV gives them.
        :type stats: Indices
        :returns: One flag for each row, set for a block that is no text.
        :rtype: NDArray[np.bool_]
        """
        height, width = self._ink.shape
        left, top = stats[:, cv2.CC_STAT_LEFT], stats[:, cv2.CC_STAT_TOP]
        wide, tall = stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]

        zone = STRIP_ZONE_SHARE * width
        in_zone = (left + wide <= zone) | (left >= width - zone)
        strips = in_zone & (wide < STRIP_WIDTH_SHARE * width) & (tall >= STRIP_MIN_ASPECT * wide)

        reach_x, reach_y = EDGE_TOLERANCE_SHARE * width, EDGE_TOLERANCE_SHARE * height
        by_side = (left <= reach_x) | (left + wide >= width - reach_x)
        by_end = (top <= reach_y) | (top + tall >= height - reach_y)
        corners = by_side & by_end & (wide < CORNER_BLOCK_SHARE * width) & (tall < CORNER_BLOCK_SHARE * height)

        return strips | corners

    def _binarize(self) -> Samples:
        """Make the shrunk page black and white.

        :returns: The ink as 255 on 0.
        :rtype: Samples
        """
        if self._params.binarization is Binarization.ADAPTIVE:
            block = max(MIN_ADAPTIVE_BLOCK, odd_size(ADAPTIVE_BLOCK_SHARE * max(self._gray.shape)))
            ink = cv2.adaptiveThreshold(
                self._gray, WHITE, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, block, ADAPTIVE_OFFSET
            )
        else:
            ink = np.where(self._gray > self._split.threshold, 0, WHITE)
        return np.asarray(ink, dtype=np.uint8)

    @staticmethod
    def _glyph_height(stats: Indices, on_edge: NDArray[np.bool_]) -> float | None:
        """Measure how tall a glyph of the page is, as the median height of the pieces of ink clear of every side.

        :param stats: The statistics of every piece of ink, one row each as OpenCV gives them.
        :type stats: Indices
        :param on_edge: Which pieces touch a side of the page.
        :type on_edge: NDArray[np.bool_]
        :returns: The height in pixels of the shrunk page, or None when no piece lies clear of the sides.
        :rtype: float | None
        """
        glyphs = ~on_edge & (stats[:, cv2.CC_STAT_AREA] >= GLYPH_MIN_AREA_PX)
        glyphs[0] = False  # Label 0 is the background
        if not glyphs.any():
            return None
        return float(np.median(stats[glyphs, cv2.CC_STAT_HEIGHT]))

    @staticmethod
    def _borders(
        stats: Indices, touches: dict[SheetEdge, NDArray[np.bool_]], glyph_height: float | None
    ) -> NDArray[np.bool_]:
        """Tell which pieces of ink that touch a side of the page are a border or a shadow of the scan and not text.

        A line of text that the scanner cut is a few glyphs long and one glyph high. A piece that runs along the side
        for many glyph heights, or measures several of them on both its sides, is no line of text. Where the height of a
        glyph is not known nothing is told.

        :param stats: The statistics of every piece of ink, one row each as OpenCV gives them.
        :type stats: Indices
        :param touches: For each side of the page, which pieces touch it.
        :type touches: dict[SheetEdge, NDArray[np.bool_]]
        :param glyph_height: How tall a glyph is in pixels of the shrunk page, or None when it is not known.
        :type glyph_height: float | None
        :returns: One flag for each piece, set for one that is a border or a shadow.
        :rtype: NDArray[np.bool_]
        """
        if glyph_height is None:
            return np.zeros(len(stats), dtype=np.bool_)

        wide, tall = stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]
        on_edge = np.logical_or.reduce(list(touches.values()))
        run, blob = EDGE_RUN_HEIGHTS * glyph_height, EDGE_BLOB_HEIGHTS * glyph_height
        along_side = ((touches[SheetEdge.LEFT] | touches[SheetEdge.RIGHT]) & (tall > run)) | (
            (touches[SheetEdge.TOP] | touches[SheetEdge.BOTTOM]) & (wide > run)
        )

        return on_edge & (along_side | ((wide > blob) & (tall > blob)))

    def _cleaned(self) -> tuple[Samples, float | None]:
        """Clean the ink of specks and of the lines that lie on the edge of the sheet, and measure its glyphs.

        A piece of ink that touches a side of the page is the edge of the paper, unless the scanner cut the paper at
        that side, where it may be text and is kept. Even there it is cleaned when it is no text: when it runs along the
        side for many glyph heights, or measures many of them on both its sides, the page is showing a border or a
        shadow. The height of a glyph is the median of the pieces of ink that lie clear of every side.

        :returns: The ink as 255 on 0, without what was cleaned, and how tall a glyph is in pixels of the shrunk page,
                  or None when no piece of ink lies clear of the sides.
        :rtype: tuple[Samples, float | None]
        """
        height, width = self._ink.shape
        pieces = InkBlocks.of(self._ink)
        labels, stats = pieces.labels, pieces.stats
        left, top = stats[:, cv2.CC_STAT_LEFT], stats[:, cv2.CC_STAT_TOP]

        touches = {
            SheetEdge.TOP: top == 0,
            SheetEdge.LEFT: left == 0,
            SheetEdge.BOTTOM: top + stats[:, cv2.CC_STAT_HEIGHT] == height,
            SheetEdge.RIGHT: left + stats[:, cv2.CC_STAT_WIDTH] == width,
        }

        remove = stats[:, cv2.CC_STAT_AREA] < self._params.noise_min_area
        for edge, touching in touches.items():
            if edge not in self._cut_edges:
                remove |= touching

        glyph_height = self._glyph_height(stats, np.logical_or.reduce(list(touches.values())))
        remove |= self._borders(stats, touches, glyph_height)
        remove[0] = False  # Label 0 is the background

        cleaned = self._ink.copy()
        cleaned[remove[labels]] = 0
        return cleaned, glyph_height


@frozen(kw_only=True)
class InputFrame:
    """The frame of the content of the input of a step that reads the frame, and whether a step before recorded it.

    :ivar rect: The frame in the pixels of the image the step reads.
    :ivar confidence: How sure the step that found the frame is of it, from 0 to 1.
    :ivar recorded: Whether a step before recorded the frame, which also measured the lines in it.
    :ivar excluded: Whether the search of this step left ink out of the frame that could be a note written by hand. A
                    frame a step before recorded carries the reason of its review in the data of the input instead.
    """

    rect: Rect
    confidence: float
    recorded: bool
    excluded: bool = False


def frame_of_input(facts: MetadataMap, image: Samples, scale: float) -> InputFrame | None:
    """Give the frame of the content a step before recorded, else the one the search of this step finds on the image.

    A recipe without Select content then works on the block of text and not on the sheet round it, as with it.

    :param facts: Data of the input version.
    :type facts: MetadataMap
    :param image: The samples of the image the step reads.
    :type image: Samples
    :param scale: Size of the image over the size of the full image.
    :type scale: float
    :returns: The frame, or None when no step recorded one and the page has no ink that parts from its paper.
    :rtype: InputFrame | None
    """
    if (recorded := content_frame_of(facts, scale)) is not None:
        confidence = facts.get(VersionData.CONFIDENCE)
        return InputFrame(
            rect=recorded.scaled(scale),
            confidence=float(confidence) if isinstance(confidence, int | float) else MANUAL_CONFIDENCE,
            recorded=True,
        )

    if (found := FrameSearch(image, CropParams(), cut_edges_of(facts)).find()) is None:
        return None
    return InputFrame(rect=found.rect, confidence=found.confidence, recorded=False, excluded=found.excluded)


class Crop(ModelProcessor, ModelUser):
    """Records the frame of the content of a page and leaves the page as it is."""

    params_model = CropParams
    spec = ProcessorSpec(
        key='geometry.crop',
        version='8',
        title='Select content',
        summary='Finds the borders of the content and leaves the page as it is',
        stage=Stage.GEOMETRY,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        parameters=CropParams.model_json_schema(),
        editor=Rect.editor,
        measure=StepMeasure.FRAME_SIZE,
        after=(
            OrderRule(
                processor_key='geometry.perspective',
                reason=(
                    'Select content reads the sides of the sheet that Perspective records, '
                    'so it usually comes after Perspective.'
                ),
            ),
            OrderRule(
                processor_key='geometry.deskew',
                reason=(
                    'Select content finds the frame of the text on a page that is turned level, '
                    'so it usually comes after Deskew.'
                ),
            ),
            OrderRule(
                processor_key='geometry.dewarp',
                reason='Select content finds the frame of the text on a flat page, so it usually comes after Dewarp.',
            ),
        ),
    )

    @override
    def install_models(self) -> None:
        """Download the Heron model the Layout method of the step reads.

        :raises ConflictError: If the processor was given no settings, or the model cannot be downloaded or verified.
        """
        install_layout_model(self.settings)

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Find the frame of the content and record it, handing on the page as it was.

        :param step_input: The image of the page, the parameters, and the rect edit if there is one.
        :type step_input: StepInput
        :returns: One output holding the image of the input with the frame in its data, or with no frame and a mark for
                  review when the page holds no content.
        :rtype: StepResult
        :raises ConflictError: If there is no image, or it cannot be read.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))

        params = CropParams.model_validate(step_input.params)
        image = read_samples(step_input.image)
        color_mode = color_mode_of(image, step_input.input_data)
        cut_edges = cut_edges_of(step_input.input_data)

        frame = self._frame(step_input=step_input, image=image, params=params, cut_edges=cut_edges)
        data = image_data(image, step_input.input_data, color_mode) | source_size_data(image, step_input.scale)

        if frame is None:
            data |= {VersionData.CONFIDENCE: 0.0, VersionData.SKIPPED: True}
            review = settle_review(data, ReviewReason.NOT_APPLIED, step_input.input_data)
            return StepResult(
                outputs=[StepOutput(image=step_input.image, color_mode=color_mode, data=data, review=review)]
            )

        # The frame is in the pixels of the page, which the step does not change, so it is also the frame of its output
        found = frame.rect.scaled(1 / step_input.scale).to_data()
        data |= {
            VersionData.FRAME: found,
            VersionData.CONTENT_FRAME: found,
            VersionData.CONFIDENCE: frame.confidence,
            VersionData.SKIPPED: False,
        }

        block = image[frame_slices(frame.rect, image.shape)]
        if (pitch := line_pitch(block)) is not None:
            data[VersionData.LINE_HEIGHT_PX] = pitch / step_input.scale

        own = ReviewReason.LOW_CONFIDENCE if frame.excluded else None
        if self._reaches_cut_edge(frame.rect, image, cut_edges):
            own = ReviewReason.CUT_BY_EDGE

        review = settle_review(data, own, step_input.input_data)
        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=color_mode, data=data, review=review)])

    def _frame(
        self, step_input: StepInput, image: Samples, params: CropParams, cut_edges: frozenset[SheetEdge]
    ) -> Frame | None:
        """Take the frame the user gave, or else search it.

        :param step_input: The rect edit of the page if there is one, and the scale of the image.
        :type step_input: StepInput
        :param image: Input samples.
        :type image: Samples
        :param params: Validated search parameters.
        :type params: CropParams
        :param cut_edges: Sides already cut by the scanner.
        :type cut_edges: frozenset[SheetEdge]
        :returns: The frame in the pixels of the image, or None when the page holds no content.
        :rtype: Frame | None
        """
        edit = step_input.edit
        if edit is not None and isinstance(edit.geometry, Rect):
            return Frame(rect=edit.geometry.scaled(step_input.scale), confidence=MANUAL_CONFIDENCE)
        regions: tuple[Block, ...] = ()
        if params.method is CropMethod.LAYOUT:
            rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB) if image.ndim == COLOR_PLANES else image
            regions = tuple(detect(page=Image.fromarray(rgb), settings=self.settings))
        return FrameSearch(image=image, params=params, cut_edges=cut_edges).find(regions=regions)

    @staticmethod
    def _reaches_cut_edge(rect: Rect, image: Samples, cut_edges: frozenset[SheetEdge]) -> bool:
        """Tell whether the frame comes to a side of the sheet where the scanner cut the paper.

        :param rect: The frame in the pixels of the page.
        :type rect: Rect
        :param image: The samples of the page.
        :type image: Samples
        :param cut_edges: Sides of the sheet that lie on the edge of the scan.
        :type cut_edges: frozenset[SheetEdge]
        :returns: Whether the margin of the page on a side that was cut is not known.
        :rtype: bool
        """
        height, width = image.shape[:2]
        slack_x = EDGE_TOLERANCE_SHARE * width
        slack_y = EDGE_TOLERANCE_SHARE * height
        reaches = {
            SheetEdge.TOP: rect.top <= slack_y,
            SheetEdge.RIGHT: rect.left + rect.width >= width - slack_x,
            SheetEdge.BOTTOM: rect.top + rect.height >= height - slack_y,
            SheetEdge.LEFT: rect.left <= slack_x,
        }
        return any(reaches[edge] for edge in cut_edges)
