"""Placing the content box of a page on a page of the book, so every page has one size, text size and layout.

``geometry.normalize`` works on the box of the content of its input, never on the whole input. The box is the one the
user drew as a ``ContentBox`` edit, else the one ``geometry.crop`` recorded when its input carries it, else the one the
search of ``geometry.crop`` (``FrameSearch``) finds on the input here, so a recipe without Select content places the
block of text and not the sheet round it. A blank page is fitted inside the work area and marked
for review. ``geometry.crop`` leaves its page uncut, so the box lies in the pixels of the input, and this step is the
one that cuts it out and puts it on a blank page of the size the parameters give. An input that an older
``geometry.crop`` already cut is read as well, since its frame is brought into the pixels of the cut page. A size of 0
makes the page the box and its margins, which a run of the book replaces with the size by the book before the step runs.

The box is scaled by the factor ``geometry.text_size`` chose for the type of the page, which converts the scan to the
resolution of the book and brings its type to the type of the book, and without Text size the box keeps its size.
The factor and the fit to the reserved area are composed before resampling, so the strokes are interpolated once.
Short pages keep their whitespace, and oversized blocks are reduced uniformly and flagged for review.

The resolution of the book fixes the conversion of millimetres to pixels, so a scan at 300 dpi and one at 600 dpi get
the same margin. A page whose resolution is unknown takes the width of the content box of the book for a block of
``NOMINAL_BLOCK_MM`` millimetres, which keeps the margins in proportion to the text. The two margins at the sides are
told apart by the side of the book the page lies on: the inner margin is the one at the gutter, on the left of a right
page and on the right of a left page, so the margins of the two pages of a spread mirror. A book without spreads asks
for the left and the right margin instead, which are the same on every page. A box narrower or lower than the work area
inside the margins stands at the edge the alignment names, which is how the last page of a chapter keeps its first line
where the first line of every other page is. The rest of the page is filled with the median colour of the paper of the
box, or with white.

The step records what a reader of the page and the measure of the book need: the box it placed and its place on the
page, the factor it scaled the box by, and the box grown by the margins of the page, all in the pixels of the full image
it read. The transform is the scaling and the shift that carry a point of the input to the page.
"""

import math
from typing import TYPE_CHECKING, Self, override

import cv2
import numpy as np
from attrs import frozen
from pydantic import Field, model_validator

from bookreviver.domain import margins
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import ContentBox, EditorKind, Rect, Transform, TransformKind
from bookreviver.domain.images import ColorMode
from bookreviver.domain.margins import AxisPlacement, MarginsBy, MarginScale, MarginsSource, NormalizeParam
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.sides import PageSide
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.step_settings import HorizontalAlign, PaperFill, VerticalAlign
from bookreviver.domain.text_scale import TypeParam
from bookreviver.domain.versions import VersionData, physical_dpi
from bookreviver.plugins.geometry.block_fit import ORDINARY_REACH
from bookreviver.plugins.geometry.crop import CropParams, FrameSearch, cut_edges_of
from bookreviver.plugins.geometry.normalize_book import BOOK_FIELDS, NormalizeBook
from bookreviver.plugins.kit.base import ModelProcessor, Params
from bookreviver.plugins.kit.cv_image import (
    MANUAL_CONFIDENCE,
    NO_IMAGE,
    WHITE,
    color_mode_of,
    content_frame_of,
    image_data,
    paper_colour,
    read_samples,
    settle_review,
    source_size_data,
    to_bilevel,
    write_png,
)
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput

NORMALIZED_IMAGE_NAME: str = 'normalized.png'
# The name of the step and of the setting that says where its margins come from
MARGINS_TITLE: str = 'Margins'
# The key of the step, by which the half that reads the book finds the versions the step made
NORMALIZE_KEY: str = 'geometry.normalize'
PERCENT: float = 100.0
HALF: float = 2.0
# The bounds of the sizes in pixels, wide enough for a scan of a large page at a high resolution
MAX_PAGE_PX: int = 20_000
MAX_MARGIN_MM: float = 50.0
# The targets of the type, which the step held before Text size took them over
LEGACY_TYPE_PARAMS: frozenset[TypeParam] = frozenset(TypeParam) - {TypeParam.METHOD}
NO_ROOM: str = 'The margins leave no room for text on the page: they take {margins} of {page} pixels.'
TOO_SMALL: str = 'A page of {page} pixels is too small: give at least {smallest} pixels, or 0 to size it by the book.'


class NormalizeParams(Params):
    """Where the content box is put on the page of the book, and the size of that page.

    :ivar margins_source: Whether measuring the book writes the four margins, or the user set them and the measure
                          leaves them as they are. The step itself places the box by the margins either way.
    :ivar page_width: Width of the page in pixels, 0 for the width by the book.
    :ivar reference_page: One-based position of a template for book sizing, zero for automatic sizing.
    :ivar representative_block: Size the frame by the ordinary pages around the measured block minimising total
                                width and height deviations.
    :ivar minimum_area: Optimise both automatic dimensions jointly.
    :ivar height_coverage: Percentage of inlier text blocks to fit at their width-adjusted height.
    :ivar page_height: Height of the page in pixels, 0 for the height by the book.
    :ivar margin_top: Margin at the top of the page in millimetres.
    :ivar margin_bottom: Margin at the bottom of the page in millimetres.
    :ivar margin_inner: Margin at the gutter in millimetres, or the left margin when the margins are by left and right.
    :ivar margin_outer: Margin at the outer edge in millimetres, or the right margin when the margins are by left and
                        right.
    :ivar margins_by: Whether the side margins are inner and outer, by the side of the book, or left and right.
    :ivar align_vertical: Where a box lower than the work area stands.
    :ivar align_horizontal: Where a box narrower than the work area stands.
    :ivar fill: What fills the page round the box.
    """

    margins_source: MarginsSource = Field(
        default=MarginsSource.MEASURED,
        title=MARGINS_TITLE,
        description='measured lets Measure the book fill in the four margins, manual keeps the margins you set '
        'and the measure leaves them as they are',
    )
    page_width: int = Field(
        default=0,
        ge=0,
        le=MAX_PAGE_PX,
        title='Page width',
        description='Page width in pixels. Zero inherits a fixed width from another page kind in the run '
        'or fits the book block and side margins after applying any fixed height.',
    )
    reference_page: int = Field(
        default=0,
        ge=0,
        title='Reference page for book sizing',
        description='Zero selects the automatic block. To use one full text page, enter its position from 1 '
        'including excluded pages. Applies to automatic dimensions on a full run and to Measure the book. '
        'The book still supplies the DPI and type size.',
    )
    representative_block: bool = Field(
        default=False,
        title='Use a representative text block',
        description='Find the measured text block with the smallest total width and height difference '
        'from all text pages after scaling, and hold whole every page within '
        f'{ORDINARY_REACH * PERCENT:g}% of it on both axes. Applies across page kinds. '
        'Overrides coverage and minimum area. '
        'An explicit reference, fixed dimensions and the reduction limit for notes still apply. '
        'Short pages keep their white space and oversized pages shrink uniformly for review.',
    )
    minimum_area: bool = Field(
        default=False,
        title='Minimise text block area',
        description='With both dimensions automatic, find the smallest block that fits the requested share '
        'of text pages at their intended scale. Counts all eligible pages without outlier filtering. '
        'A reference page takes priority. Oversized pages shrink uniformly to fit.',
    )
    height_coverage: float = Field(
        default=PERCENT,
        ge=PERCENT / HALF,
        le=PERCENT,
        allow_inf_nan=False,
        title='Text block coverage (%)',
        description='Minimum area fits the same pages on both axes. Otherwise only height is considered. '
        'Larger pages shrink proportionally and go to review.',
    )
    page_height: int = Field(
        default=0,
        ge=0,
        le=MAX_PAGE_PX,
        title='Page height',
        description='Page height in pixels. Zero inherits a fixed height from another page kind in the run '
        'or uses text block coverage and vertical margins after applying any fixed width.',
    )
    margin_top: float = Field(
        default=margins.DEFAULT_MARGINS_MM[NormalizeParam.MARGIN_TOP],
        ge=0,
        le=MAX_MARGIN_MM,
        title='Top margin, mm',
        description='Margin at the top, in millimetres of the paper',
    )
    margin_bottom: float = Field(
        default=margins.DEFAULT_MARGINS_MM[NormalizeParam.MARGIN_BOTTOM],
        ge=0,
        le=MAX_MARGIN_MM,
        title='Bottom margin, mm',
        description='Margin at the bottom, in millimetres of the paper',
    )
    margin_inner: float = Field(
        default=margins.DEFAULT_MARGINS_MM[NormalizeParam.MARGIN_INNER],
        ge=0,
        le=MAX_MARGIN_MM,
        title='Inner margin, mm',
        description='Margin at the gutter, in millimetres of the paper; the left margin when the margins are by left '
        'and right',
    )
    margin_outer: float = Field(
        default=margins.DEFAULT_MARGINS_MM[NormalizeParam.MARGIN_OUTER],
        ge=0,
        le=MAX_MARGIN_MM,
        title='Outer margin, mm',
        description='Margin at the outer edge, in millimetres of the paper; the right margin when the margins are by '
        'left and right',
    )
    margins_by: MarginsBy = Field(
        default=MarginsBy.INNER_OUTER,
        title='Side margins',
        description='inner-outer mirrors the margins on the two pages of a spread, left-right keeps them as they are',
    )
    align_vertical: VerticalAlign = Field(
        default=VerticalAlign.TOP,
        title='Vertical alignment',
        description='Choose a fixed edge or infer top, middle or bottom from the space around the original text.',
    )
    align_horizontal: HorizontalAlign = Field(
        default=HorizontalAlign.CENTER,
        title='Horizontal alignment',
        description='Where a box narrower than the room between the margins stands',
    )
    fill: PaperFill = Field(
        default=PaperFill.PAPER,
        title='Fill',
        description='What fills the page round the box: the colour of the paper, or white',
    )

    @model_validator(mode='before')
    @classmethod
    def drop_legacy_type(cls, raw: object) -> object:
        """Leave out the targets of the type that the step held before Text size took them over.

        The migration of the books moves them out of the recipes, the profiles and the layers of the pages, but the
        history of a page keeps the layers as they were, so undoing a change of an earlier release gives them back.

        :param raw: The parameters as a recipe or a form gives them.
        :type raw: object
        :returns: The parameters without the targets of the type, or the value as it came when it is not a mapping.
        :rtype: object
        """
        if isinstance(raw, dict):
            return {name: value for name, value in raw.items() if name not in LEGACY_TYPE_PARAMS}
        return raw

    @model_validator(mode='after')
    def check_page_size(self) -> Self:
        """Check that a size of the page that is given is not too small.

        A size of 0 is the one by the book, which always has room for the box. Whether the margins leave room on a page
        of the size given depends on the resolution of the page, so the step checks that when it places the box.

        :returns: The parameters.
        :rtype: Self
        :raises ValueError: If a size of the page is below the smallest one.
        """
        for page in (self.page_height, self.page_width):
            if 0 < page < margins.MIN_PAGE_PX:
                raise ValueError(TOO_SMALL.format(page=page, smallest=margins.MIN_PAGE_PX))
        return self


@frozen(kw_only=True)
class Content:
    """The box of the content of a page that the step places, and where it came from.

    :ivar rect: The box in the pixels of the image the step reads.
    :ivar confidence: How sure the step is of the box, from 0 to 1.
    :ivar edited: Whether the user drew the box.
    :ivar from_input: Whether the box is the one an earlier step found, which also measured the lines of the box.
    """

    rect: Rect
    confidence: float
    edited: bool = False
    from_input: bool = False

    def bounds(self, width: int, height: int) -> tuple[int, int, int, int]:
        """Round the box outwards to whole pixels of the image, and keep it on the image.

        :param width: Width of the image in pixels.
        :type width: int
        :param height: Height of the image in pixels.
        :type height: int
        :returns: Left, top, right and bottom, at least a pixel apart, the right and the bottom being outside the box.
        :rtype: tuple[int, int, int, int]
        """
        left, top, right, bottom = self.rect.pixel_bounds(width, height)
        # A placement always needs a nonempty crop, even for an off-sheet frame.
        return min(left, width - 1), min(top, height - 1), max(right, 1), max(bottom, 1)


class PagePlan:
    """Where a box stands on a page of the book, worked out in the pixels of the full page.

    :ivar pixels_per_mm: Pixels of the full page in a millimetre of its margins.
    :ivar margins: Left, top, right and bottom margin of the page in pixels, by the side of the book the page lies on.
    :ivar margin_names: The parameter that holds the margin of each side of the page, by the name of the side.
    :ivar size: Width and height of the page, as the parameters give them or else as the box and its margins make.
    :ivar area: The room the margins leave on the page.
    """

    def __init__(
        self, params: NormalizeParams, side: PageSide | None, block: tuple[float, float], dpi: float | None
    ) -> None:
        """Work out the size of the page of a side of the book and the room its margins leave.

        :param params: The parameters of the step.
        :type params: NormalizeParams
        :param side: Side of the book the page lies on, or None, which is taken for the right page.
        :type side: PageSide | None
        :param block: Width and height of the box as it is placed, which make a size of the page the parameters leave
                      at 0.
        :type block: tuple[float, float]
        :param dpi: Resolution of the page after the box is scaled, or None when the page has none.
        :type dpi: float | None
        :raises ConflictError: If the margins take the whole of a size of the page that the parameters give.
        """
        self._params = params

        # The gutter is on the left of a right page, and the left margin of a book without spreads is the inner one
        self._inner_left = params.margins_by is MarginsBy.LEFT_RIGHT or side is not PageSide.LEFT
        left_mm = params.margin_inner if self._inner_left else params.margin_outer
        right_mm = params.margin_outer if self._inner_left else params.margin_inner

        scale = MarginScale.of_sheet(dpi=dpi, page_width=params.page_width, side_margins_mm=left_mm + right_mm)
        if scale is None:
            scale = MarginScale.from_block(block[0])

        self.pixels_per_mm = scale.pixels_per_mm
        left, top, right, bottom = (
            scale.pixels(mm) for mm in (left_mm, params.margin_top, right_mm, params.margin_bottom)
        )
        self.margins = (left, top, right, bottom)

        left_name, right_name = (
            (NormalizeParam.MARGIN_INNER, NormalizeParam.MARGIN_OUTER)
            if self._inner_left
            else (NormalizeParam.MARGIN_OUTER, NormalizeParam.MARGIN_INNER)
        )

        self.margin_names = {
            'left': left_name.value,
            'top': NormalizeParam.MARGIN_TOP.value,
            'right': right_name.value,
            'bottom': NormalizeParam.MARGIN_BOTTOM.value,
        }
        width = params.page_width or max(margins.MIN_PAGE_PX, math.ceil(left + block[0] + right))
        height = params.page_height or max(margins.MIN_PAGE_PX, math.ceil(top + block[1] + bottom))
        for taken, page in ((left + right, width), (top + bottom, height)):
            if taken >= page:
                raise ConflictError(NO_ROOM.format(margins=math.ceil(taken), page=page))

        if max(width, height) > MAX_PAGE_PX:
            err_msg = f'Page size exceeds {MAX_PAGE_PX} pixels. Check the input and target DPI.'
            raise ConflictError(err_msg)

        self.size = (width, height)
        self.area = Rect(left=left, top=top, width=width - (left + right), height=height - (top + bottom))

    def place(
        self, width: float, height: float, source_gaps: tuple[float, float]
    ) -> tuple[AxisPlacement, AxisPlacement]:
        """Put a box on the page by the alignment of the parameters.

        :param width: Width of the box in pixels of the full page.
        :type width: float
        :param height: Height of the box in pixels of the full page.
        :type height: float
        :param source_gaps: Space above and below the source block in output pixels.
        :type source_gaps: tuple[float, float]
        :returns: Horizontal and vertical placements with their reference edges.
        :rtype: tuple[AxisPlacement, AxisPlacement]
        """
        area = self.area
        free_x, free_y = area.width - width, area.height - height

        at_left = {
            HorizontalAlign.INNER: self._inner_left,
            HorizontalAlign.OUTER: not self._inner_left,
            HorizontalAlign.LEFT: True,
            HorizontalAlign.RIGHT: False,
        }.get(self._params.align_horizontal)

        # Resolve a centred half-pixel tie from the gutter on both sides.
        from_left = self._inner_left if at_left is None else at_left
        gap = self.margins[0] if from_left else self.margins[2]
        if at_left is None:
            gap += free_x / HALF
        horizontal = AxisPlacement(extent=width, gap=gap, reverse=not from_left)

        vertical = self._params.align_vertical
        if vertical is VerticalAlign.SCAN:
            vertical = VerticalAlign.from_gaps(
                above=max(0.0, source_gaps[0] - self.margins[1]),
                below=max(0.0, source_gaps[1] - self.margins[3]),
            )

        bottom = vertical is VerticalAlign.BOTTOM
        gap = self.margins[3] if bottom else self.margins[1]
        if vertical is VerticalAlign.CENTER:
            gap += free_y / HALF

        return horizontal, AxisPlacement(extent=height, gap=gap, reverse=bottom)


class Placing:
    """One content box on its way to the page: its pixels, its scale and its place, worked out once.

    :ivar bounds: Left, top, right and bottom of the box in the pixels of the image read.
    :ivar target: The place of the box on the page, in the pixels of the full page.
    :ivar factor: The factor the box is scaled by: the one Text size chose, less what fitting it into the page takes.
    :ivar review: Why the page needs a look, or None.
    """

    def __init__(self, step_input: StepInput, params: NormalizeParams, image: Samples, content: Content | None) -> None:
        """Cut the box out of the image, take the factor of its type, and work out the page and the place of the box.

        :param step_input: The data of the input version, with the factor of the type, the side of the page and the
                           scale of the image.
        :type step_input: StepInput
        :param params: The parameters of the step.
        :type params: NormalizeParams
        :param image: The samples of the input.
        :type image: Samples
        :param content: The content box, or None for a page with no ink, which is placed whole.
        :type content: Content | None
        """
        self._params = params
        self._content = content
        self._image = image
        self._scale = step_input.scale

        height, width = image.shape[:2]
        self.bounds = (0, 0, width, height) if content is None else content.bounds(width, height)
        left, top, right, bottom = self.bounds
        self._block = image[top:bottom, left:right]

        facts = step_input.input_data
        chosen = facts.get(VersionData.TYPE_SCALE)
        # Text size chooses the factor of the type, and without it the box keeps its size and its resolution
        self._type_scale = float(chosen) if isinstance(chosen, int | float) and chosen > 0 else 1.0
        self._body_type = facts.get(VersionData.BODY_TYPE) is True
        self.factor = self._type_scale
        self.review: ReviewReason | None = ReviewReason.NOT_APPLIED if content is None else None

        known = facts.get(VersionData.LINE_HEIGHT_PX)
        self._pitch = float(known) if isinstance(known, int | float) and known > 0 else None

        block = ((right - left) / self._scale * self.factor, (bottom - top) / self._scale * self.factor)
        # The margins are laid out at this resolution, and fitting the block below shrinks only the block, so the page
        # keeps it as its own: a resolution taken after the fit would turn the margins into more millimetres than given.
        resolution = VersionData.TYPE_DPI if VersionData.TYPE_SCALE in facts else VersionData.DPI
        self._output_dpi = physical_dpi(facts.get(resolution)) or 0.0
        self._plan = PagePlan(params, step_input.side, block, self._output_dpi or None)
        self.target, self._box = self._placement(block)

    def _placement(self, block: tuple[float, float]) -> tuple[Rect, tuple[int, int, int, int]]:
        """Convert the same anchored axes to a design rectangle and an integer raster.

        :param block: Requested width and height at book resolution.
        :type block: tuple[float, float]
        :returns: Full-resolution box and its painted pixel coordinates.
        :rtype: tuple[Rect, tuple[int, int, int, int]]
        """
        horizontal, vertical = self._fit(block=block)
        width, height = self._plan.size
        target = Rect(
            left=horizontal.offset(width), top=vertical.offset(height), width=horizontal.extent, height=vertical.extent
        )
        x, w = horizontal.raster(max(1, round(width * self._scale)), self._scale)
        y, h = vertical.raster(max(1, round(height * self._scale)), self._scale)
        return target, (x, y, w, h)

    def _scan_frame(self) -> Rect:
        """Record just the source pixels painted on the sheet.

        :returns: Exact raster extent in full-resolution coordinates.
        :rtype: Rect
        """
        # Fractional design positions can differ from the painted edges by
        # half a pixel. Use the same integer placement as paint().
        x, y, width, height = self._box
        return Rect(left=x, top=y, width=width, height=height).scaled(1 / self._scale)

    def _fit(self, block: tuple[float, float]) -> tuple[AxisPlacement, AxisPlacement]:
        """Contain the whole selected rectangle without stretching a short page or clipping an oversized one.

        :param block: Desired block size at the output resolution.
        :type block: tuple[float, float]
        :returns: Anchored axes of the actual ink block inside the common work area.
        :rtype: tuple[AxisPlacement, AxisPlacement]
        """
        area = self._plan.area

        # The minimum ratio is the largest isotropic scale satisfying both frame constraints.
        ratio = min(1.0, area.width / block[0], area.height / block[1])
        if ratio < 1 and not math.isclose(ratio, 1):
            self.factor *= ratio
            self.review = self.review or ReviewReason.TEXT_SIZE

        _, top, _, bottom = self.bounds
        conversion = self.factor / self._scale
        return self._plan.place(
            width=block[0] * ratio,
            height=block[1] * ratio,
            source_gaps=(top * conversion, (self._image.shape[0] - bottom) * conversion),
        )

    def paint(self, color_mode: ColorMode) -> Samples:
        """Scale the box to its place and paint it on a page of the colour of the fill.

        :param color_mode: Colour mode of the box, which a bilevel box keeps after it is scaled.
        :type color_mode: ColorMode
        :returns: The samples of the page.
        :rtype: Samples
        """
        image = self._block
        height, width = image.shape[:2]
        left, top, new_width, new_height = self._box

        if (new_width, new_height) != (width, height):
            shrinking = new_width * new_height < width * height
            image = np.asarray(
                cv2.resize(
                    image, (new_width, new_height), interpolation=cv2.INTER_AREA if shrinking else cv2.INTER_CUBIC
                ),
                dtype=np.uint8,
            )
            if color_mode is ColorMode.BILEVEL:
                image = to_bilevel(image)

        page_width, page_height = (max(1, round(side * self._scale)) for side in self._plan.size)
        page = np.empty((page_height, page_width, *image.shape[2:]), dtype=np.uint8)
        page[:] = WHITE if self._params.fill is PaperFill.WHITE else paper_colour(image)
        page[top : top + new_height, left : left + new_width] = image

        return page

    def transform(self) -> Transform:
        """Describe the placing as a transform: the scaling of the box and the shift to its place.

        :returns: The place transform that carries a point of the input to the page.
        :rtype: Transform
        """
        left, top, right, bottom = self.bounds
        a, d = self._box[2] / (right - left), self._box[3] / (bottom - top)
        return Transform(
            kind=TransformKind.PLACE,
            matrix=(a, 0.0, self._box[0] - left * a, 0.0, d, self._box[1] - top * d, 0.0, 0.0, 1.0),
        )

    def data(self, page: Samples, color_mode: ColorMode, facts: MetadataMap) -> dict[str, object]:
        """Record what the page, the reader of it and the measure of the book need to know of the placing.

        :param page: The samples of the page.
        :type page: Samples
        :param color_mode: Colour mode of the page.
        :type color_mode: ColorMode
        :param facts: Data of the input version.
        :type facts: MetadataMap
        :returns: The size of the page, the box and its place, the scale, the box grown by the margins, the page round
                  the box, and the line height of the page, in the pixels of the full image.
        :rtype: dict[str, object]
        """
        content = self._content
        data = image_data(page, facts, color_mode) | source_size_data(self._image, self._scale)

        data |= {
            VersionData.SCAN_FRAME: self._scan_frame().to_data(),
            VersionData.FRAME: self.target.to_data(),
            # FRAME tracks the placed block. Cleanup must see the entire reserved area, even on a short page.
            VersionData.CONTENT_FRAME: self._plan.area.to_data(),
            VersionData.TYPE_SCALE: self._type_scale,
            VersionData.BODY_TYPE: self._body_type,
            VersionData.CONFIDENCE: 0.0 if content is None else content.confidence,
            VersionData.SKIPPED: False,
        }

        if content is not None:
            left, top, right, bottom = self.bounds
            found = Rect(left=left, top=top, width=right - left, height=bottom - top).scaled(1 / self._scale)

            # A manual placement replaces the frame on which Heron measured the body.
            measured = facts.get(VersionData.BODY_HEIGHT_PX)
            if content.from_input and isinstance(measured, int | float) and 0 < measured < found.height:
                data[VersionData.BODY_HEIGHT_PX] = measured
                data[VersionData.NOTE_MIN_SCALE] = facts.get(VersionData.NOTE_MIN_SCALE, 0.0)

            margin_left, margin_top, margin_right, margin_bottom = self._plan.margins

            data |= {
                VersionData.CONTENT_BOX: found.to_data(),
                VersionData.BLOCK_SCALE: self.factor,
                VersionData.MARGIN_PARAMS: self._plan.margin_names,
                # A distance on the image read is this many pixels to a millimetre of margin, which the editor needs
                VersionData.MARGIN_PIXELS_PER_MM: self._plan.pixels_per_mm / self.factor,
                # The margins are on the page, so they are brought back to the image the box was found on
                VersionData.MARGIN_BOX: Rect(
                    left=found.left - margin_left / self.factor,
                    top=found.top - margin_top / self.factor,
                    width=found.width + (margin_left + margin_right) / self.factor,
                    height=found.height + (margin_top + margin_bottom) / self.factor,
                ).to_data(),
                # The page as it came out, with the box where it was placed, so the editor draws the page of the result
                VersionData.SHEET_BOX: Rect(
                    left=found.left - self.target.left / self.factor,
                    top=found.top - self.target.top / self.factor,
                    width=self._plan.size[0] / self.factor,
                    height=self._plan.size[1] / self.factor,
                ).to_data(),
            }

        if self._pitch is not None:
            data[VersionData.LINE_HEIGHT_PX] = self._pitch * self.factor

        if self._output_dpi:
            data[VersionData.DPI] = self._output_dpi
        else:
            data.pop(VersionData.DPI, None)

        return data


class Normalize(ModelProcessor):
    """Puts the content box of a page, scaled by the factor of its type, on a page of the book with its margins."""

    params_model = NormalizeParams
    book_step = NormalizeBook(NORMALIZE_KEY)
    spec = ProcessorSpec(
        key=NORMALIZE_KEY,
        version='21',
        title=MARGINS_TITLE,
        summary='One page size and margins for the book',
        stage=Stage.GEOMETRY,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        parameters=NormalizeParams.model_json_schema(),
        editor=EditorKind.CONTENT_BOX,
        by_page_side=True,
        book_fields=tuple(name.value for name in BOOK_FIELDS),
        after=(
            OrderRule(
                processor_key='geometry.text_size',
                reason='Margins applies the factor Text size chooses for the type, so it comes after Text size.',
            ),
            OrderRule(
                processor_key='geometry.perspective',
                reason=(
                    'Margins places the content box Select content finds, '
                    'which is found on an upright sheet, '
                    'so it usually comes after Perspective.'
                ),
            ),
            OrderRule(
                processor_key='geometry.deskew',
                reason='Margins puts the content box on the page level, so it usually comes after Deskew.',
            ),
            OrderRule(
                processor_key='geometry.dewarp',
                reason=(
                    'Margins places the content box Select content finds, '
                    'which is found on a flat page, '
                    'so it usually comes after Dewarp.'
                ),
            ),
        ),
        requires_after=(
            OrderRule(
                processor_key='geometry.crop',
                reason=(
                    'Margins places on the page the content box that Select content finds, '
                    'so it cannot come before Select content.'
                ),
            ),
        ),
        required_in_recipe=(
            'Margins sets one page size for the whole book, so every Geometry recipe keeps it switched on.'
        ),
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Find the content box of the input, scale it and put it on a page.

        :param step_input: The image, the parameters, the side of the page, and the content box edit if any.
        :type step_input: StepInput
        :returns: One output holding the page.
        :rtype: StepResult
        :raises ConflictError: If there is no image, or it cannot be read.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))
        image = read_samples(step_input.image)
        color_mode = color_mode_of(image, step_input.input_data)

        params = NormalizeParams.model_validate(step_input.params)

        placing = Placing(step_input, params, image, self._content(step_input, image))
        page = placing.paint(color_mode)
        data = placing.data(page, color_mode, step_input.input_data)

        write_png(page, step_input.workdir / NORMALIZED_IMAGE_NAME, facts=data)

        return StepResult(
            outputs=[
                StepOutput(
                    image=step_input.workdir / NORMALIZED_IMAGE_NAME,
                    color_mode=color_mode,
                    transform=placing.transform(),
                    data=data,
                    review=settle_review(data, placing.review, step_input.input_data),
                )
            ]
        )

    @staticmethod
    def _content(step_input: StepInput, image: Samples) -> Content | None:
        """Find the content box: the user's, else the one an earlier step found, else the one searched here.

        :param step_input: The edit, the data of the input version and the scale of the image.
        :type step_input: StepInput
        :param image: The samples of the input.
        :type image: Samples
        :returns: The box in the pixels of the image, or None when the page has no ink that parts from its paper.
        :rtype: Content | None
        """
        scale = step_input.scale
        edit = step_input.edit

        if edit is not None and isinstance(edit.geometry, ContentBox):
            return Content(rect=edit.geometry.scaled(scale), confidence=MANUAL_CONFIDENCE, edited=True)

        facts = step_input.input_data
        if (frame := content_frame_of(facts, scale)) is not None:
            confidence = facts.get(VersionData.CONFIDENCE)
            return Content(
                rect=frame.scaled(scale),
                confidence=float(confidence) if isinstance(confidence, int | float) else MANUAL_CONFIDENCE,
                from_input=True,
            )

        if (found := FrameSearch(image, CropParams(), cut_edges_of(facts)).find()) is None:
            return None
        return Content(rect=found.rect, confidence=found.confidence)
