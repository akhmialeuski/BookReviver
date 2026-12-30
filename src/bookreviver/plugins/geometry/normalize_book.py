"""The half of the Margins step that reads the book: the size of its page, from the content boxes of its pages.

``geometry.normalize`` records for every page the content box it placed and the factor ``geometry.text_size`` chose for
the type of the page. The pages of one book share one page, and no step sees more than one page. ``BookBlocks`` reads
what the step recorded on the current version of every page, and ``BookSize`` works the page out of it, in one place
for the two ways it is used. ``NormalizeBook`` is what the engine asks, after the half of Text size settled the type of
the book, so the boxes it reads are already scaled to it. The ``measure-book`` job writes the page into the parameters
of the Margins step of every Geometry recipe, since the pages of all kinds have one size, where the user sees it in the
form and may change it. Each recipe uses its own margins, and the page written into all of them is the largest width
and the largest height of those, so the sheet is one for the book while the margins of each kind stay its own. A run of
the stage, and the preview of the step, lay it over the parameters that are 0, which is the size by the book, without
writing it anywhere, so a book needs no press of the button to have one page size.

The common block is the text block of the book: the largest scaled box of the pages of text that is not an outlier by
Tukey's fence, so every page of text has the same work area and the same page round it. A page of text is one whose
type Text size brought to the type of the book. A page of text past the fence, a page whose type is kept or too far
from the target, a title or a plate is fitted into that block by the step, smaller and marked for review when it does
not fit. Only a book with no page of text holds every box. Reprocessing a subset keeps the existing sheet.
While the margins are measured they are shares of the block, written in millimetres; once the user sets one by hand the
margins are left as they are, and the page is the largest block with the margins the step has. The page size is written
either way. Changing the parameters of a recipe marks the pages it processed stale by the rules every change of a
recipe follows, and runs nothing.
"""

import math
import statistics
from collections import Counter
from typing import TYPE_CHECKING, ClassVar, Self, override

import numpy as np
from attrs import evolve, frozen

from bookreviver.core.plugins import BookStep
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.margins import DEFAULT_MARGINS_MM, MIN_PAGE_PX, MarginScale, MarginsSource, NormalizeParam
from bookreviver.domain.processors import BookMeasures
from bookreviver.domain.text_scale import TypeParam
from bookreviver.domain.versions import VersionData, VersionState, physical_dpi
from bookreviver.plugins.geometry.block_fit import SheetConstraint, representative_frame, smallest_block

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from bookreviver.core.content import BookContent
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.plugins.geometry.block_fit import Dimensions

NOTHING_TO_MEASURE: str = (
    'Margins has not placed any page of the book yet, so there is nothing to measure. Run the Geometry stage first.'
)
PERCENT: float = 100.0
# Tukey's fence: an extent farther above the upper quartile than this many interquartile ranges is an outlier
OUTLIER_FENCE: float = 1.5
QUARTILES: int = 4
FIRST_PAGE_POSITION = 1
# The fewest extents statistics.quantiles accepts
FEWEST_FOR_QUARTILES: int = 2
# The fields of the normalize step that are 0 until the book gives them a value
BOOK_FIELDS: tuple[NormalizeParam, ...] = (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT)


def wants_the_book(params: MetadataMap) -> bool:
    """Tell whether a side of the page of the normalize step is 0, which the book fills in when the step runs.

    The parameters may be read as a recipe stores them: a field they lack takes the default of the processor, which is
    0 for every field the book fills in, as it is for a missing one.

    :param params: The parameters of the step.
    :type params: MetadataMap
    :returns: Whether the width or the height of the page is left to the book.
    :rtype: bool
    """
    return not (params.get(NormalizeParam.PAGE_WIDTH) and params.get(NormalizeParam.PAGE_HEIGHT))


@frozen(kw_only=True)
class BlockMeasure:
    """What the normalize step recorded of the content box of one page.

    :ivar width: Width of the content box in pixels of the full image the step read.
    :ivar height: Height of the content box in the same pixels.
    :ivar scale: The factor Text size chose for the type of the page, which brings the box to the pixels of the book.
    :ivar text: Whether the type of the page is the body type of the book, which makes the page a page of text.
    :ivar dpi: Resolution of the page of the book, or None when the page has none.
    :ivar body_height: Height of the main text without detached notes and running heads, in the pixels of the box,
                       or None to size the book by the complete box.
    :ivar note_min_scale: Smallest share of the complete box the sheet keeps for this page, zero for no reserve.
    """

    width: float
    height: float
    scale: float = 1.0
    text: bool = False
    dpi: float | None = None
    body_height: float | None = None
    note_min_scale: float = 0.0

    def for_height(self, fitted: Dimensions) -> Dimensions:
        """Scale the layout height by the same similarity as the complete page.

        :param fitted: Full block after physical and width constraints.
        :type fitted: Dimensions
        :returns: Unchanged width and the height used only for sizing.
        :rtype: Dimensions
        """
        if self.body_height is None:
            return fitted
        width, height = fitted
        return width, height * (self.body_height / self.height)

    @classmethod
    def of(cls, version: PageVersion) -> Self | None:
        """Read the content box and the factor of its type a version of the normalize step recorded.

        :param version: The version the step made.
        :type version: PageVersion
        :returns: The measure, or None for a page the step placed whole for want of content, or passed unchanged.
        :rtype: Self | None
        """
        data = version.data
        box = data.get(VersionData.CONTENT_BOX)
        if data.get(VersionData.SKIPPED) is True or not isinstance(box, dict):
            return None

        rect = Rect.from_data(box)
        body = data.get(VersionData.BODY_HEIGHT_PX)

        # Margins chose the factor of the type itself before Text size did, and a version an earlier release made
        # records no factor of Text size, so it is read by what it holds
        earlier = is_earlier_placement(version)
        return cls(
            width=rect.width,
            height=rect.height,
            scale=placed_scale(data) if earlier else type_scale(data),
            text=brought_to_type(version) if earlier else data.get(VersionData.BODY_TYPE) is True,
            dpi=page_dpi(data),
            body_height=body if isinstance(body, int | float) and 0 < body < rect.height else None,
            note_min_scale=float(data.get(VersionData.NOTE_MIN_SCALE, 0.0)),
        )


def is_earlier_placement(version: PageVersion) -> bool:
    """Tell whether a version of the normalize step was made by an earlier release, when Margins chose the type itself.

    The step records the factor Text size chose on every version it makes, so a version without it is older.

    :param version: The version the step made.
    :type version: PageVersion
    :returns: Whether the version records no factor of Text size.
    :rtype: bool
    """
    return VersionData.TYPE_SCALE not in version.data


def placed_scale(data: MetadataMap) -> float:
    """Read the factor a version of an earlier release scaled its box by, which it chose for the type itself.

    :param data: Data of a version of the normalize step that an earlier release made.
    :type data: MetadataMap
    :returns: The factor, or 1 when the box kept its size.
    :rtype: float
    """
    factor = data.get(VersionData.BLOCK_SCALE)
    return float(factor) if isinstance(factor, int | float) and factor > 0 else 1.0


def brought_to_type(version: PageVersion) -> bool:
    """Tell whether a version of an earlier release brought its page to the type of the book, as a page of text.

    The step then measured the letter or the line of the page, did not keep its type and did not mark it for review.

    :param version: A version of the normalize step that an earlier release made.
    :type version: PageVersion
    :returns: Whether the page is a page of text.
    :rtype: bool
    """
    data = version.data
    typed = bool(data.get(VersionData.GLYPH_HEIGHT) or data.get(VersionData.LINE_HEIGHT_PX))
    return typed and not version.params.get(TypeParam.KEEP_TYPE) and VersionData.REVIEW not in data


def type_scale(data: MetadataMap) -> float:
    """Read the factor Text size chose for the type of a page, which the step carried on.

    :param data: Data of a version of the normalize step.
    :type data: MetadataMap
    :returns: The factor, or 1 when the recipe has no Text size and the box kept its size.
    :rtype: float
    """
    factor = data.get(VersionData.TYPE_SCALE)
    return float(factor) if isinstance(factor, int | float) and factor > 0 else 1.0


def page_dpi(data: MetadataMap) -> float | None:
    """Read the resolution of the page of the book: the one Text size chose, else the one the page has.

    Text size records the resolution its factor brings the page to, which the step reads from its input and leaves out
    of its result, so the data of a version of the step holds it only when a measure of the book lays over it what
    Text size gives the page by the targets it writes.

    :param data: Data of the input of the step, or of a version of the step.
    :type data: MetadataMap
    :returns: The resolution, or None when the page has none.
    :rtype: float | None
    """
    return physical_dpi(data.get(VersionData.TYPE_DPI if VersionData.TYPE_DPI in data else VersionData.DPI))


@frozen(kw_only=True)
class PageSetting:
    """The page size a page of the book was placed by.

    :ivar width: Width of the page in pixels.
    :ivar height: Height of the page in pixels.
    """

    width: int
    height: int

    @classmethod
    def of(cls, version: PageVersion) -> Self | None:
        """Read the page a version of the normalize step was placed on, from the parameters it ran with.

        :param version: The version the step made.
        :type version: PageVersion
        :returns: The setting, or None unless both page dimensions were set.
        :rtype: Self | None
        """
        width, height = (version.params.get(name) for name in (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT))
        if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
            return None
        return cls(width=width, height=height)

    @classmethod
    def retained(cls, versions: Sequence[PageVersion]) -> Self | None:
        """Select the sheet most pages outside a run were placed on.

        :param versions: Pages outside the current run, in book order.
        :type versions: Sequence[PageVersion]
        :returns: The most common sheet, or None when no page was placed on one yet.
        :rtype: Self | None
        """
        sheets = Counter(setting for version in versions if (setting := cls.of(version)) is not None)
        return sheets.most_common(1)[0][0] if sheets else None


@frozen(kw_only=True)
class BookBlock:
    """The box that holds the content box of every page of a book, once each is brought to the type of the book.

    :ivar width: Width of the box in pixels of the page of the book.
    :ivar height: Height of the box in the same pixels.
    :ivar scale: The pixels of the page of the book in a millimetre of its paper.
    """

    width: float
    height: float
    scale: MarginScale


class BookSize:
    """Works the size of the page out of the content boxes of a book."""

    MARGIN_SHARES: ClassVar[Mapping[NormalizeParam, float]] = {
        NormalizeParam.MARGIN_TOP: 8.0,
        NormalizeParam.MARGIN_BOTTOM: 10.0,
        NormalizeParam.MARGIN_INNER: 10.0,
        NormalizeParam.MARGIN_OUTER: 8.0,
    }

    def __init__(self, measures: Sequence[BlockMeasure], *, reference: BlockMeasure | None = None) -> None:
        """Take the boxes of the book, each scaled by the factor of its type.

        :param measures: The measured extents.
        :type measures: Sequence[BlockMeasure]
        :param reference: Optional reference block for automatic sizing or explicit measurement.
        :type reference: BlockMeasure | None
        """
        # An explicit template always describes its complete selected frame.
        self._extent_sources = measures if reference is None else (evolve(reference, body_height=None),)
        dpis = [measure.dpi for measure in measures if measure.dpi]
        self._dpi = statistics.median(dpis) if dpis else 0.0

    def measured(self, current: MetadataMap) -> MetadataMap:
        """Work out the parameters the measure of the book writes.

        :param current: The parameters the step has now, whose margins are kept when the user set them.
        :type current: MetadataMap
        :returns: The size of the page, and the margins, in millimetres, when the measure sets them.
        :rtype: MetadataMap
        """
        # A reference constrains the two extents jointly.
        block = self._block(selection=current)
        along = {NormalizeParam.MARGIN_TOP: block.height, NormalizeParam.MARGIN_BOTTOM: block.height}

        # The margins are shares of the block, in the millimetres of the paper, to a tenth of a millimetre
        margins: dict[str, float] = {
            name: round(block.scale.millimetres(along.get(name, block.width) * share / PERCENT), 1)
            for name, share in self.MARGIN_SHARES.items()
        }

        # The margins the user set stay, and the page is the largest block with them
        if current.get(NormalizeParam.MARGINS_SOURCE) == MarginsSource.MANUAL:
            margins = {name: float(current[name]) for name in margins}
            written: dict[str, float] = {}
        else:
            written = margins
        return {**self._page(block, margins, dpi=self._dpi), **written}

    def by_the_book(self, current: MetadataMap) -> MetadataMap:
        """Work out the sides of the page that are 0, which is to say by the book, for a run that lays them over it.

        The margins and every field the user gave stay as they are.

        :param current: The parameters the step has, with the defaults of the processor filled in.
        :type current: MetadataMap
        :returns: The width and the height of the page, each only where the step has 0.
        :rtype: MetadataMap
        """
        margins: dict[str, float] = {
            name: float(current.get(name, default)) for name, default in DEFAULT_MARGINS_MM.items()
        }
        page = self._page(
            self._block(selection=current, constraint=SheetConstraint.of(current, margins, self._dpi)),
            margins,
            dpi=self._dpi,
            fixed_width=int(current.get(NormalizeParam.PAGE_WIDTH, 0)),
        )
        return {name: value for name, value in page.items() if not current.get(name)}

    @staticmethod
    def _page(block: BookBlock, margins: Mapping[str, float], *, dpi: float, fixed_width: int = 0) -> dict[str, int]:
        """Give the size of the page that holds a box with margins round it.

        :param block: The box of the book.
        :type block: BookBlock
        :param margins: The four margins in millimetres, by the name of the parameter that holds each.
        :type margins: Mapping[str, float]
        :param dpi: Calibrated book resolution, zero if unavailable.
        :type dpi: float
        :param fixed_width: Explicit sheet width, zero for automatic sizing.
        :type fixed_width: int
        :returns: The width and the height of the page in pixels, by the name of the parameter that holds each.
        :rtype: dict[str, int]
        """
        side_mm = margins[NormalizeParam.MARGIN_INNER] + margins[NormalizeParam.MARGIN_OUTER]
        # Pad the canvas only. Enlarging the measured block here would change type scale.
        width = fixed_width or max(MIN_PAGE_PX, math.ceil(block.width + block.scale.pixels(side_mm)))
        # With no calibration PagePlan infers millimetres from the final
        # integer width. Use that exact scale for the vertical fit too.
        scale = block.scale if dpi else MarginScale.from_page(width, side_mm)
        vertical = scale.pixels(margins[NormalizeParam.MARGIN_TOP] + margins[NormalizeParam.MARGIN_BOTTOM])
        return {
            NormalizeParam.PAGE_WIDTH: width,
            NormalizeParam.PAGE_HEIGHT: max(MIN_PAGE_PX, math.ceil(block.height + vertical)),
        }

    @staticmethod
    def _text_extent(extents: Sequence[float], coverage: float = PERCENT) -> float:
        """Choose the smallest observed extent covering the requested share of ordinary text pages.

        :param extents: Widths or heights of the scaled boxes of the pages of text, at least one.
        :type extents: Sequence[float]
        :param coverage: Required percentage of inliers.
        :type coverage: float
        :returns: The extent of the text block of the book.
        :rtype: float
        """
        if len(extents) < FEWEST_FOR_QUARTILES:
            return max(extents)
        lower, _, upper = statistics.quantiles(extents, n=QUARTILES, method='inclusive')
        distance = OUTLIER_FENCE * (upper - lower)
        # The lower Tukey fence excludes short chapter endings. The empirical inverse CDF
        # picks a real page height and guarantees coverage even for small samples and ties.
        ordinary = [extent for extent in extents if lower - distance <= extent <= upper + distance]
        return float(np.percentile(ordinary, coverage, method='inverted_cdf'))

    def _scaled_boxes(
        self, constraint: SheetConstraint | None
    ) -> tuple[list[Dimensions], list[Dimensions], list[tuple[Dimensions, float]]]:
        """Project complete and ordinary text extents into book pixels.

        :param constraint: Fixed axis when estimating the other dimension.
        :type constraint: SheetConstraint | None
        :returns: Fallback boxes, eligible text boxes, and each box with detached notes with the share of its height
                  the sheet keeps for it.
        :rtype: tuple[list[Dimensions], list[Dimensions], list[tuple[Dimensions, float]]]
        """
        boxes: list[Dimensions] = []
        pages: list[tuple[Dimensions, float, float]] = []

        for measure in self._extent_sources:
            box = (measure.width * measure.scale, measure.height * measure.scale)
            if constraint is not None:
                box = constraint.fit(box)
            boxes.append(box)

            if measure.text:
                pages.append((box, measure.for_height(box)[1], measure.note_min_scale))

        # A fixed height also requires the complete aspect ratio to derive width.
        if not pages or (constraint and constraint.height):
            return boxes, [box for box, _, _ in pages], []

        # A band more than half the pages set aside, such as a running head, belongs to the ordinary page, and the
        # lower median keeps a value one page has. A page that sets aside more is sized by its main text with that band,
        # and its complete height gives the reserve, which also holds a rare note the empirical quantile leaves out.
        usual = statistics.median_low([tall - body for (_, tall), body, _ in pages])
        text: list[Dimensions] = []
        notes: list[tuple[Dimensions, float]] = []

        for (wide, tall), body, share in pages:
            if tall - body > usual:
                notes.append(((wide, tall), share))
                text.append((wide, body + usual))
            else:
                text.append((wide, tall))

        return boxes, text, notes

    def _text_block(
        self, text: Sequence[Dimensions], selection: MetadataMap, constraint: SheetConstraint | None
    ) -> Dimensions:
        """Select the common frame from scaled text pages.

        :param text: Eligible blocks, projected onto any fixed sheet axis.
        :type text: Sequence[Dimensions]
        :param selection: Frame policy shared across recipes.
        :type selection: MetadataMap
        :param constraint: Optional fixed axis.
        :type constraint: SheetConstraint | None
        :returns: Target width and height before applying the note reserve.
        :rtype: Dimensions
        """
        coverage = float(selection.get(NormalizeParam.HEIGHT_COVERAGE, PERCENT))

        if selection.get(NormalizeParam.REPRESENTATIVE_BLOCK):
            width, height = representative_frame(boxes=text)
        elif constraint is not None:
            # The fixed axis has already imposed its uniform reduction. Estimate
            # only the remaining axis from the projected boxes, without fitting twice.
            width = self._text_extent(extents=[wide for wide, _ in text])
            height = self._text_extent(extents=[tall for _, tall in text], coverage=coverage)
        elif selection.get(NormalizeParam.MINIMUM_AREA):
            width, height = smallest_block(text, coverage)
        else:
            width = self._text_extent(extents=[wide for wide, _ in text])
            heights = [tall * min(1.0, width / wide) for wide, tall in text]
            height = self._text_extent(extents=heights, coverage=coverage)

        return width, height

    def _block(self, *, selection: MetadataMap, constraint: SheetConstraint | None = None) -> BookBlock:
        """Find the text block of the book at the type of the book, which every page is fitted into.

        A page of text is one whose type Text size brought to the type of the book. Without such a page the block holds
        every box.

        :param selection: Settings for choosing a common frame.
        :type selection: MetadataMap
        :param constraint: Known sheet dimension and its margins.
        :type constraint: SheetConstraint | None
        :returns: Dimensions and the scale of the common margins.
        :rtype: BookBlock
        """
        boxes, text, notes = self._scaled_boxes(constraint)

        if text:
            width, height = self._text_block(text=text, selection=selection, constraint=constraint)
        else:
            width = max((box[0] for box in boxes), default=0.0)
            height = max((box[1] for box in boxes), default=0.0)

        # A page wider than the block is reduced to its width first, as the heights above are. A fixed side has
        # already fitted every box, so its notes are not fitted twice.
        fitted = width if constraint is None else math.inf
        reserve = max((tall * min(1.0, fitted / wide) * share for (wide, tall), share in notes), default=0.0)

        scale = MarginScale.from_dpi(self._dpi) if self._dpi else MarginScale.from_block(width)
        return BookBlock(width=width, height=max(height, reserve), scale=scale)


class BookBlocks:
    """Reads the content boxes the normalize step recorded on the current versions of the pages of a book.

    It reads through the content of the transaction its caller runs in, so it is made inside the work of
    ``Book.read`` or ``Book.change``.
    """

    def __init__(self, content: BookContent, key: str) -> None:
        """Read the versions of the normalize step through the content of a book.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param key: Key of the processor of the normalize step, which names the versions it made.
        :type key: str
        """
        self._content = content
        self._key = key

    @staticmethod
    def measures(versions: Sequence[PageVersion]) -> list[BlockMeasure]:
        """Measure printed blocks first, using whole scans only when every page lacks a block.

        :param versions: Current pages, including fresh replacements.
        :type versions: Sequence[PageVersion]
        :returns: Blocks for computing the common sheet at book resolution.
        :rtype: list[BlockMeasure]
        """
        blocks = [block for version in versions if (block := BlockMeasure.of(version=version)) is not None]
        if blocks:
            return blocks

        # A blank has no glyph scale. Use its original extent because using the output
        # would add another set of margins every time the book is measured.
        for version in versions:
            data = version.data
            width = data.get(VersionData.SOURCE_WIDTH_PX)
            height = data.get(VersionData.SOURCE_HEIGHT_PX)

            if data.get(VersionData.SKIPPED) or not (isinstance(width, int) and isinstance(height, int)):
                continue
            if width > 0 and height > 0:
                blocks.append(BlockMeasure(width=width, height=height, scale=type_scale(data), dpi=page_dpi(data)))

        return blocks

    def _reference(self, params: MetadataMap, versions: Sequence[PageVersion]) -> BlockMeasure | None:
        """Resolve one template in the same transaction as the other measurements.

        :param params: Settings shared across recipes.
        :type params: MetadataMap
        :param versions: New measurements and retained versions for the remaining pages.
        :type versions: Sequence[PageVersion]
        :returns: The chosen block, or None for automatic estimation.
        :rtype: BlockMeasure | None
        :raises ConflictError: If a selected page is unavailable or has no printable content.
        """
        position = int(params.get(NormalizeParam.REFERENCE_PAGE, 0))
        if not position:
            return None

        # Use the same order as the page strip. Missing, skipped and blank pages
        # still occupy positions and must never shift the selection to a neighbour.
        pages = self._content.pages.all()
        if not FIRST_PAGE_POSITION <= position <= len(pages):
            message = f'Reference page {position} is outside this book of {len(pages)} pages.'
            raise ConflictError(message)

        page = pages[position - FIRST_PAGE_POSITION]
        version = next((item for item in versions if item.page_id == page.id), None)
        reference = BlockMeasure.of(version=version) if version is not None else None

        if reference is None:
            message = f'Reference page {position} has no measured content block. Check Geometry or select another page.'
            raise ConflictError(message)

        return reference

    def read(self, stage: Stage, shared: MetadataMap, given: Mapping[PageId, MetadataMap]) -> BookSize:
        """Collect current dimensions for the explicit measurement job.

        :param stage: Stage to read.
        :type stage: Stage
        :param shared: Settings common to all recipes.
        :type shared: MetadataMap
        :param given: What the measure of Text size gives each page, read over the data of the version of the page, so
                      the boxes are scaled by the type the measure writes.
        :type given: Mapping[PageId, MetadataMap]
        :returns: All measured blocks with an optional template.
        :rtype: BookSize
        :raises ConflictError: When no usable page exists.
        """
        versions = [
            evolve(version, data={**version.data, **given[version.page_id]}) if version.page_id in given else version
            for version in self._versions(stage=stage, leaving_out=())
        ]
        measures = self.measures(versions=versions)
        if not measures:
            raise ConflictError(NOTHING_TO_MEASURE)
        return BookSize(measures=measures, reference=self._reference(shared, versions))

    def for_run(
        self,
        stage: Stage,
        steps: Sequence[MetadataMap],
        fresh: Mapping[PageId, PageVersion],
        participating: Collection[PageId],
    ) -> list[MetadataMap]:
        """Measure the book once for every page kind and keep the format of untouched pages.

        :param stage: Current stage.
        :type stage: Stage
        :param steps: Participating automatic recipes with shared constraints resolved.
        :type steps: Sequence[MetadataMap]
        :param fresh: First-pass versions, including blanks.
        :type fresh: Mapping[PageId, PageVersion]
        :param participating: All scheduled pages, including those with fully fixed settings.
        :type participating: Collection[PageId]
        :returns: Overrides in the same order as the recipes.
        :rtype: list[MetadataMap]
        """
        # A fixed plate skipped measurement but is being rendered now. Its old
        # settings must never pin the sheet of a new full-book run.
        others = self._versions(stage, participating)

        # A run of some pages keeps the sheet of the other pages of the book, even if a new box needs to shrink to fit
        if fresh and (previous := PageSetting.retained(others)):
            held = {NormalizeParam.PAGE_WIDTH.value: previous.width, NormalizeParam.PAGE_HEIGHT.value: previous.height}
            return [{name: value for name, value in held.items() if not params.get(name)} for params in steps]

        versions = [*others, *fresh.values()]
        measures = self.measures(versions=versions)
        if not measures:
            return [{} for _ in steps]

        # Only an automatic extent needs a template. A fully specified format
        # can be rendered even if its original template page was removed.
        automatic = next((params for params in steps if wants_the_book(params)), None)
        reference = self._reference(automatic, versions) if automatic is not None else None

        sizes = BookSize(measures, reference=reference)
        return [sizes.by_the_book(params) if wants_the_book(params) else {} for params in steps]

    def _versions(self, stage: Stage, leaving_out: Collection[PageId]) -> list[PageVersion]:
        """Find the ready version the normalize step made on the way to the current version of every page but some.

        :param stage: The stage of the step.
        :type stage: Stage
        :param leaving_out: Pages that are not read.
        :type leaving_out: Collection[PageId]
        :returns: The ready versions, one for each page that has one.
        :rtype: list[PageVersion]
        """
        made = self._content.pages.made_by(stage, self._key, leaving_out=leaving_out)
        return [version for version in made if version.state is VersionState.READY]


@frozen
class NormalizeBook(BookStep):
    """The half of the normalize step that reads the book: the page size its pages share.

    :ivar key: Key of the processor of the step, which names the versions it made.
    """

    key: str
    shared_extents: ClassVar[tuple[str, ...]] = (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT)

    @override
    def common_inputs(self, steps: Sequence[MetadataMap]) -> MetadataMap:
        """Choose the frame policy the page kinds share before the sheet is sized.

        :param steps: Active settings of the book's page kinds.
        :type steps: Sequence[MetadataMap]
        :returns: The representative block, the coverage and the reference page any participating recipe sets.
        :rtype: MetadataMap
        :raises ConflictError: If the recipes set different coverages or reference pages.
        """
        shared: dict[str, object] = {}
        if any(step.get(NormalizeParam.REPRESENTATIVE_BLOCK) for step in steps):
            shared[NormalizeParam.REPRESENTATIVE_BLOCK] = True
        else:
            shared.update(self._coverage(steps))

        field = NormalizeParam.REFERENCE_PAGE
        positions = {int(step[field]) for step in steps if step.get(field)}
        if len(positions) > 1:
            message = f'Conflicting reference page positions across page kinds: {sorted(positions)}.'
            raise ConflictError(message)
        if positions:
            shared[field] = positions.pop()

        return shared

    def _coverage(self, steps: Sequence[MetadataMap]) -> MetadataMap:
        """Combine coverage settings only when they control selection.

        :param steps: Participating recipes.
        :type steps: Sequence[MetadataMap]
        :returns: Shared height coverage and area optimisation.
        :rtype: MetadataMap
        :raises ConflictError: If distinct coverage targets were requested.
        """
        shared: dict[str, float] = {}
        # A recipe left at maximum coverage must not undo a compact format selected for the book.
        field = NormalizeParam.HEIGHT_COVERAGE
        choices = {float(step[field]) for step in steps if field in step and step[field] != PERCENT}
        if len(choices) > 1:
            message = f'Conflicting {field} values for {self.key} across page kinds: {sorted(choices)}.'
            raise ConflictError(message)
        if choices:
            shared[field] = choices.pop()

        if any(step.get(NormalizeParam.MINIMUM_AREA) for step in steps):
            shared[NormalizeParam.MINIMUM_AREA] = True

        return shared

    @override
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Tell whether a side of the page is 0, which the book fills in when the step runs.

        :param params: Parameters of the step, as a recipe stores them or with the defaults filled in.
        :type params: MetadataMap
        :returns: Whether a field is left to the book.
        :rtype: bool
        """
        return wants_the_book(params)

    @override
    def from_book(
        self, content: BookContent, stage: Stage, params: MetadataMap, fresh: Mapping[PageId, PageVersion]
    ) -> MetadataMap:
        """Work out the sides of the page that are 0, from the content boxes of the pages of the book.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the step.
        :type stage: Stage
        :param params: Parameters of the step with the defaults filled in.
        :type params: MetadataMap
        :param fresh: The versions of the step a run has just made, by page.
        :type fresh: Mapping[PageId, PageVersion]
        :returns: The fields to lay over the parameters, none when nothing is 0 or no source dimensions are available.
        :rtype: MetadataMap
        """
        if not wants_the_book(params):
            return {}
        return BookBlocks(content, self.key).for_run(stage, [params], fresh, fresh.keys())[0]

    @override
    def for_run(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        fresh: Mapping[PageId, PageVersion],
        participating: Collection[PageId],
    ) -> Sequence[MetadataMap]:
        """Resolve all page kinds against one set of source measurements.

        :param content: Book snapshot shared by all participating page kinds.
        :type content: BookContent
        :param stage: Stage being rendered.
        :type stage: Stage
        :param steps: Automatic recipes with shared constraints resolved.
        :type steps: Sequence[MetadataMap]
        :param fresh: Successful measurements from this run.
        :type fresh: Mapping[PageId, PageVersion]
        :param participating: Pages scheduled for this processor, including fully configured recipes.
        :type participating: Collection[PageId]
        :returns: Overrides in recipe order.
        :rtype: Sequence[MetadataMap]
        """
        return BookBlocks(content, self.key).for_run(stage, steps, fresh, participating)

    @override
    def measured(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        given: Mapping[PageId, MetadataMap],
    ) -> BookMeasures:
        """Measure the pages of the book for the normalize step of each recipe of the stage.

        The margins of each recipe are measured by its own parameters, since the margins of a kind of page are its own,
        but the sheet is one for the book: the page size written into every recipe is the largest width and the largest
        height measured by any of them.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the steps.
        :type stage: Stage
        :param steps: Parameters of the normalize step in each recipe of the stage that has one.
        :type steps: Sequence[MetadataMap]
        :param given: What the measure of Text size gives each page: the factor of its type, the resolution and whether
                      it is a page of text by the targets that measure writes.
        :type given: Mapping[PageId, MetadataMap]
        :returns: The fields to write over the parameters of each of the steps, in the same order, and nothing for the
                  pages, since no later step reads the box.
        :rtype: BookMeasures
        :raises ConflictError: If the step has placed no page of the book yet.
        """
        shared = self.common_inputs(steps=steps)
        sizes = BookBlocks(content=content, key=self.key).read(stage=stage, shared=shared, given=given)
        own = [sizes.measured(current={**params, **shared}) for params in steps]
        page: dict[str, int] = {
            name: max(int(fields[name]) for fields in own)
            for name in (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT)
        }
        return BookMeasures(steps=[{**fields, **page} for fields in own])

    @override
    def page_size(self, params: MetadataMap) -> tuple[int, int] | None:
        """Tell the size of the page the step places every page on, once the parameters hold one.

        :param params: Parameters of the step as a recipe stores them.
        :type params: MetadataMap
        :returns: The width and the height in pixels, or None while either is 0 or missing.
        :rtype: tuple[int, int] | None
        """
        width, height = (params.get(name) for name in (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT))
        if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
            return width, height
        return None
