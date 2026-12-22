"""The half of the normalize step that reads the book: the size of its text and of its page, from the content boxes.

``geometry.normalize`` records for every page the content box it found on its input and the distance between the
lines of the box. The pages of one book are made alike by the same step, which needs a target for that distance and a
size for the page, and no step sees more than one page. ``BookBlocks`` reads what the step recorded on the current
version of every page, and ``BookSize`` works the target and the page out of it, in one place for the two ways it is
used. ``NormalizeBook`` is what the engine asks. The ``measure-book`` job writes them into the parameters of the
normalize step of every Geometry recipe, since the pages of all kinds have one size, where the user sees them in the
form and may change them. Each recipe uses its own margins. Each page uses
the type correction allowed by its own recipe, and the page written into all of them is the largest width and
the largest height of those, so the sheet is one for the book while the margins of each kind stay its own. A run of the
stage, and the preview of the step, lay them over the parameters that are 0, which is the size by the book, without
writing them anywhere, so a book needs no press of the button to have one page size.

Compare glyph heights and line pitches at the same DPI. Use the median of the per-page measurements so a dense
page has no more influence than a short page. The common block is the text block of the book: the largest scaled box of
the pages of text that is not an outlier by Tukey's fence, so every page of text has the same work area and the same
page round it. A page of text past the fence, a page whose type is kept or too far from the target, a title or a plate
is fitted into that block by the step, smaller and marked for review when it does not fit. Only a book with no page of
text holds every box. Reprocessing a subset keeps the existing sheet.
While the margins are measured they are shares of the block, written in millimetres; once the user sets one by hand the
margins are left as they are, and the page is the largest block with the margins the step has. The line height and the
page size are written either way. Changing the parameters of a recipe marks the pages it processed stale by the rules
every change of a recipe follows, and runs nothing.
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
from bookreviver.domain.text_scale import DEFAULT_MAX_SCALE_CHANGE, TypeTarget
from bookreviver.domain.versions import VersionData, VersionState, physical_dpi
from bookreviver.plugins.geometry.block_fit import SheetConstraint, representative_block, smallest_block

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
BOOK_FIELDS: tuple[NormalizeParam, ...] = (
    NormalizeParam.PAGE_WIDTH,
    NormalizeParam.PAGE_HEIGHT,
    NormalizeParam.LINE_HEIGHT,
    NormalizeParam.BOOK_DPI,
    NormalizeParam.LETTER_HEIGHT,
)


def wants_the_book(params: MetadataMap) -> bool:
    """Tell whether a field of the normalize step is 0, which the book fills in when the step runs.

    The parameters may be read as a recipe stores them: a field they lack takes the default of the processor, which is
    0 for every field the book fills in, as it is for a missing one. The page size and one height of the type settle
    the book. A resolution of 0 after the measure means that no page had one, which the type target takes as no
    conversion, so it leaves nothing to the book: a book of photographs would otherwise be measured on every run.

    :param params: The parameters of the step.
    :type params: MetadataMap
    :returns: Whether the page size or the height of the type is left to the book.
    :rtype: bool
    """
    dimensions = params.get(NormalizeParam.PAGE_WIDTH) and params.get(NormalizeParam.PAGE_HEIGHT)
    type_target = params.get(NormalizeParam.LETTER_HEIGHT) or params.get(NormalizeParam.LINE_HEIGHT)
    return not (dimensions and type_target)


@frozen(kw_only=True)
class BlockMeasure:
    """What the normalize step recorded of the content box of one page.

    :ivar width: Width of the content box in pixels of the full image the step read.
    :ivar height: Height of the content box in the same pixels.
    :ivar line_height: Distance between the lines of the box in those pixels, or None when the step found none.
    :ivar dpi: Resolution of the pixels of the full image, or None when the page has none.
    :ivar letters: Height of the reference letter in those pixels, or zero when the step measured none.
    :ivar keep_type: Whether the page keeps the physical size of its type.
    :ivar match: Whether the letter is trusted over the resolution the scan recorded.
    :ivar corrected: Whether the resolution of the page was corrected by hand.
    :ivar limit: The largest change of size the step of the page allowed, in percent, or None to take the one of the
                 step being measured.
    :ivar requested: Type targets from a fresh first pass, before automatic fields are filled.
    :ivar body_height: Height of the main text without detached notes and running heads, in the pixels of the box,
                       or None to size the book by the complete box.
    :ivar note_min_scale: Smallest share of the complete box the sheet keeps for this page, zero for no reserve.
    """

    width: float
    height: float
    line_height: float | None
    dpi: float | None = None
    letters: float = 0.0
    keep_type: bool = False
    match: bool = False
    corrected: bool = False
    limit: float | None = None
    requested: MetadataMap | None = None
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

    @property
    def calibrated_dpi(self) -> float | None:
        """Separate the source of the physical scale from the glyph matching policy.

        :returns: A manual correction or a scanner tag that has not been rejected.
        :rtype: float | None
        """
        return self.dpi if self.corrected or not self.match else None

    @classmethod
    def of(cls, version: PageVersion, *, fresh: bool = False) -> Self | None:
        """Read the content box and the line height a version of the normalize step recorded.

        :param version: The version the step made.
        :type version: PageVersion
        :param fresh: Whether the targets belong to the current measuring pass.
        :type fresh: bool
        :returns: The measure, or None for a page the step placed whole for want of content, or passed unchanged.
        :rtype: Self | None
        """
        box = version.data.get(VersionData.CONTENT_BOX)
        if version.data.get(VersionData.SKIPPED) is True or not isinstance(box, dict):
            return None

        rect = Rect.from_data(box)
        recorded = version.data.get(VersionData.LINE_HEIGHT_PX)
        factor = version.data.get(VersionData.BLOCK_SCALE)
        recorded_dpi = physical_dpi(version.data.get(VersionData.DPI))
        line_height = dpi = None

        # The step records the distance and the resolution after it scaled the box, so they are brought back to the
        # pixels of the page itself
        if isinstance(factor, int | float) and factor > 0:
            if isinstance(recorded, int | float) and recorded > 0:
                line_height = float(recorded) / float(factor)
            if recorded_dpi is not None:
                dpi = float(recorded_dpi) / float(factor)

        # Older versions only recorded the scaled resolution. With a book DPI the two scales are independent.
        if VersionData.SCAN_DPI in version.data:
            dpi = physical_dpi(version.data[VersionData.SCAN_DPI])

        body = version.data.get(VersionData.BODY_HEIGHT_PX)
        limit = version.params.get(NormalizeParam.MAX_SCALE_CHANGE)

        return cls(
            note_min_scale=float(version.data.get(VersionData.NOTE_MIN_SCALE, 0.0)),
            body_height=body if isinstance(body, int | float) and 0 < body < rect.height else None,
            width=rect.width,
            height=rect.height,
            line_height=line_height,
            dpi=dpi,
            letters=float(version.data.get(VersionData.GLYPH_HEIGHT, 0)),
            keep_type=bool(version.params.get(NormalizeParam.KEEP_TYPE)),
            match=bool(version.data.get(VersionData.MATCH_TYPE)),
            corrected=version.data.get(VersionData.DPI_CORRECTED) is True,
            limit=float(limit) if isinstance(limit, int | float) else None,
            requested=version.params if fresh else None,
        )


@frozen(kw_only=True)
class PageSetting:
    """The line height and the page size a page of the book was placed by.

    :ivar line_height: Distance between the lines the page was brought to, in pixels.
    :ivar width: Width of the page in pixels.
    :ivar height: Height of the page in pixels.
    :ivar dpi: Resolution the page was brought to, or zero when it was not brought to one.
    :ivar letters: Height of the reference letter the page was brought to, in pixels, or zero.
    """

    line_height: float
    width: int
    height: int
    dpi: float = 0.0
    letters: float = 0.0

    @classmethod
    def of(cls, version: PageVersion) -> Self | None:
        """Read what a version of the normalize step was placed by, from the parameters it ran with.

        :param version: The version the step made.
        :type version: PageVersion
        :returns: The setting, or None unless both page dimensions were set. Blank sheets can have no type measurements.
        :rtype: Self | None
        """
        line_height, width, height = (
            version.params.get(name)
            for name in (NormalizeParam.LINE_HEIGHT, NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT)
        )

        dpi = float(version.params.get(NormalizeParam.BOOK_DPI, 0))
        letters = float(version.params.get(NormalizeParam.LETTER_HEIGHT, 0))

        if not (
            isinstance(line_height, int | float)
            and isinstance(width, int)
            and isinstance(height, int)
            and width > 0
            and height > 0
        ):
            return None

        return cls(line_height=float(line_height), width=width, height=height, dpi=dpi, letters=letters)

    @classmethod
    def retained(cls, versions: Sequence[PageVersion]) -> Self | None:
        """Select the retained sheet independently of per-recipe typography.

        :param versions: Pages outside the current run, in book order.
        :type versions: Sequence[PageVersion]
        :returns: Modal sheet and the type of its ordinary text pages, if present.
        :rtype: Self | None
        """
        sheets: Counter[tuple[int, int, float]] = Counter()
        body: dict[tuple[int, int, float], Counter[Self]] = {}

        for version in versions:
            setting = cls.of(version)
            if setting is None:
                continue
            # Different chapter fonts must not split votes for one sheet.
            sheet = setting.width, setting.height, setting.dpi
            sheets[sheet] += 1
            if not version.params.get(NormalizeParam.KEEP_TYPE) and (setting.letters or setting.line_height):
                body.setdefault(sheet, Counter())[setting] += 1

        if not sheets:
            return None

        chosen = sheets.most_common(1)[0][0]
        if chosen in body:
            return body[chosen].most_common(1)[0][0]

        width, height, dpi = chosen
        return cls(width=width, height=height, dpi=dpi, line_height=0.0)


@frozen(kw_only=True)
class BookBlock:
    """The box that holds the content box of every page of a book, once each is brought to one line height.

    :ivar width: Width of the box in pixels of the page of the book.
    :ivar height: Height of the box in the same pixels.
    :ivar scale: The pixels of the page of the book in a millimetre of its paper.
    """

    width: float
    height: float
    scale: MarginScale


class BookSize:
    """Works the target line height and the size of the page out of the content boxes of a book."""

    MARGIN_SHARES: ClassVar[Mapping[NormalizeParam, float]] = {
        NormalizeParam.MARGIN_TOP: 8.0,
        NormalizeParam.MARGIN_BOTTOM: 10.0,
        NormalizeParam.MARGIN_INNER: 10.0,
        NormalizeParam.MARGIN_OUTER: 8.0,
    }

    def __init__(self, measures: Sequence[BlockMeasure], *, reference: BlockMeasure | None = None) -> None:
        """Take the line height of the book and bring every box to it.

        :param measures: The measured extents, empty when keeping an existing sheet.
        :type measures: Sequence[BlockMeasure]
        :param reference: Optional reference block for automatic sizing or explicit measurement.
        :type reference: BlockMeasure | None
        """
        self._measures = measures
        # An explicit template always describes its complete selected frame.
        self._extent_sources = measures if reference is None else (evolve(reference, body_height=None),)
        dpis = [dpi for measure in measures if (dpi := measure.calibrated_dpi)]
        self._dpi = statistics.median(dpis) if dpis else 0.0

    def _median(self, dpi: float, *, pitch: bool, letters: float = 0.0) -> float:
        """Compare lengths in one unit, preferring physically calibrated pages.

        :param dpi: Common book resolution.
        :type dpi: float
        :param pitch: Measure line spacing instead of letter height.
        :type pitch: bool
        :param letters: Available reference height in book pixels.
        :type letters: float
        :returns: Median of the best available comparable measurements.
        :rtype: float
        """
        calibrated: list[float] = []
        matched: list[float] = []
        raw: list[float] = []

        for block in self._measures:
            value = block.line_height if pitch else block.letters
            if block.keep_type or not value:
                continue

            if dpi and (source := block.calibrated_dpi):
                calibrated.append(value * dpi / source)
            elif pitch and letters and block.letters and block.match:
                # Similarity preserves the ratio of pitch to glyph height. A
                # discarded DPI tag must not re-enter through the line spacing.
                matched.append(value * letters / block.letters)
            else:
                raw.append(value)

        values = calibrated or matched or raw
        return statistics.median(values) if values else 0.0

    def _target(self, current: MetadataMap, held: PageSetting | None = None) -> TypeTarget:
        """Compare physical type sizes before computing either median, giving every text page one vote.

        :param current: Targets set by hand.
        :type current: MetadataMap
        :param held: Existing book format during a partial run.
        :type held: PageSetting | None
        :returns: The common scale for measuring and placing the blocks.
        :rtype: TypeTarget
        """
        dpi = float(current.get(NormalizeParam.BOOK_DPI, 0)) or (held.dpi if held else self._dpi)

        # A retained plate can establish the sheet and DPI but its recipe
        # cannot supply letter heights or leading for the selected text pages.
        if held and (held.letters or held.line_height):
            letters, pitch = held.letters, held.line_height
        else:
            letters = self._median(dpi, pitch=False)
            pitch = self._median(dpi, pitch=True, letters=letters)

        return TypeTarget(
            dpi=dpi,
            pitch=round(pitch, 1),
            letters=round(letters, 1),
            limit=float(current.get(NormalizeParam.MAX_SCALE_CHANGE, DEFAULT_MAX_SCALE_CHANGE)),
        )

    @staticmethod
    def _settings(target: TypeTarget) -> dict[str, float]:
        """Omit unknown quantities, preserving the automatic settings of old scans.

        :param target: Common book targets.
        :type target: TypeTarget
        :returns: Nonzero values to store in the recipe.
        :rtype: dict[str, float]
        """
        fields = {
            NormalizeParam.LINE_HEIGHT: target.pitch,
            NormalizeParam.BOOK_DPI: target.dpi,
            NormalizeParam.LETTER_HEIGHT: target.letters,
        }
        return {key: value for key, value in fields.items() if value}

    def measured(self, current: MetadataMap) -> MetadataMap:
        """Work out the parameters the measure of the book writes.

        :param current: The parameters the step has now, whose margins are kept when the user set them.
        :type current: MetadataMap
        :returns: The line height when any page has one, the size of the page, and the margins, in millimetres, when the
                  measure sets them.
        :rtype: MetadataMap
        """
        target = self._target(current=current)
        # A reference constrains the two extents jointly. Estimating DPI or type from it
        # alone would also copy an unusual font or scanner tag to every page.
        block = self._block(target=target, selection=current)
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
        return {**self._page(block, margins, dpi=target.dpi), **written, **self._settings(target=target)}

    @staticmethod
    def _requested(auto: TypeTarget, params: MetadataMap) -> TypeTarget:
        """Apply explicit type targets only to the page whose recipe specifies them.

        :param auto: Shared physical reference and automatic medians.
        :type auto: TypeTarget
        :param params: Settings of the page being placed.
        :type params: MetadataMap
        :returns: The targets that will drive rendering, with explicit pitch suppressing automatic glyph matching.
        :rtype: TypeTarget
        """
        pitch = float(params.get(NormalizeParam.LINE_HEIGHT, 0))
        letters = float(params.get(NormalizeParam.LETTER_HEIGHT, 0))
        return evolve(auto, pitch=pitch or auto.pitch, letters=letters or (0 if pitch else auto.letters))

    def by_the_book(self, current: MetadataMap, held: PageSetting | None = None) -> MetadataMap:
        """Work out the fields of the step that are 0, which is to say by the book, for a run that lays them over it.

        The margins and every field the user gave stay as they are. The line height the user gave is the one the boxes
        are brought to, so the page holds the boxes as they will be placed. A run of some pages of a book whose other
        pages are placed already keeps their sheet even if a new box needs to shrink to fit it.

        :param current: The parameters the step has, with the defaults of the processor filled in.
        :type current: MetadataMap
        :param held: The line height and the page size the other pages of the book have, or None for a run of the whole
                     book, which works them out from the boxes.
        :type held: PageSetting | None
        :returns: The line height, the width and the height of the page, each only where the step has 0.
        :rtype: MetadataMap
        """
        auto = self._target(current=current, held=held)
        target = self._requested(auto=auto, params=current)
        margins: dict[str, float] = {
            name: float(current.get(name, default)) for name, default in DEFAULT_MARGINS_MM.items()
        }

        # A partial run must not silently change the page format of only the pages it touches.
        page: dict[str, int] = (
            self._page(
                self._block(
                    target=auto,
                    current=current,
                    selection=current,
                    constraint=SheetConstraint.of(current, margins, target.dpi),
                ),
                margins,
                dpi=target.dpi,
                fixed_width=int(current.get(NormalizeParam.PAGE_WIDTH, 0)),
            )
            if held is None
            else {NormalizeParam.PAGE_WIDTH: held.width, NormalizeParam.PAGE_HEIGHT: held.height}
        )

        sizes: dict[str, object] = {**page, **self._settings(target=target)}
        return {name: value for name, value in sizes.items() if not current.get(name)}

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
        self, target: TypeTarget, current: MetadataMap | None, constraint: SheetConstraint | None
    ) -> tuple[list[Dimensions], list[Dimensions], list[tuple[Dimensions, float]]]:
        """Project complete and ordinary text extents into book pixels.

        :param target: Shared type and resolution.
        :type target: TypeTarget
        :param current: Recipe for older measurements.
        :type current: MetadataMap | None
        :param constraint: Fixed axis when estimating the other dimension.
        :type constraint: SheetConstraint | None
        :returns: Fallback boxes, eligible text boxes, and each box with detached notes with the share of its height
                  the sheet keeps for it.
        :rtype: tuple[list[Dimensions], list[Dimensions], list[tuple[Dimensions, float]]]
        """
        boxes: list[Dimensions] = []
        pages: list[tuple[Dimensions, float, float]] = []

        for measure in self._extent_sources:
            # A page of another recipe is placed by the limit of its own step, so it is counted at that size
            own = target if measure.limit is None else evolve(target, limit=measure.limit)

            # Each fresh page carries the unfilled parameters of its own step. A stored
            # result may already contain automatic values, so never promote those to overrides.
            if current is not None:
                own = self._requested(auto=own, params=measure.requested if measure.requested is not None else current)

            factor, review = own.factor(
                source=measure.calibrated_dpi or 0,
                letters=measure.letters,
                pitch=measure.line_height or 0,
                keep=measure.keep_type,
                match=measure.match,
            )

            box = (measure.width * factor, measure.height * factor)
            if constraint is not None:
                box = constraint.fit(box)
            boxes.append(box)

            if review is None and not measure.keep_type and (measure.letters or measure.line_height):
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
            width, height = representative_block(boxes=text)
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

    def _block(
        self,
        target: TypeTarget,
        *,
        selection: MetadataMap,
        constraint: SheetConstraint | None = None,
        current: MetadataMap | None = None,
    ) -> BookBlock:
        """Find the text block of the book at the intended type size, which every page is fitted into.

        A page of text is one whose type the step scales to the target without asking for a review. Without such a
        page the block holds every box.

        :param target: Output resolution and type measurements.
        :type target: TypeTarget
        :param selection: Settings for choosing a common frame.
        :type selection: MetadataMap
        :param constraint: Known sheet dimension and its margins.
        :type constraint: SheetConstraint | None
        :param current: Recipe for legacy measurements, omitted when remeasuring all targets.
        :type current: MetadataMap | None
        :returns: Dimensions and the scale of the common margins.
        :rtype: BookBlock
        """
        boxes, text, notes = self._scaled_boxes(target, current, constraint)

        if text:
            width, height = self._text_block(text=text, selection=selection, constraint=constraint)
        else:
            width = max((box[0] for box in boxes), default=0.0)
            height = max((box[1] for box in boxes), default=0.0)

        # A page wider than the block is reduced to its width first, as the heights above are. A fixed side has
        # already fitted every box, so its notes are not fitted twice.
        fitted = width if constraint is None else math.inf
        reserve = max((tall * min(1.0, fitted / wide) * share for (wide, tall), share in notes), default=0.0)

        scale = MarginScale.from_dpi(target.dpi) if target.dpi else MarginScale.from_block(width)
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
    def measures(versions: Sequence[PageVersion], *, fresh: Collection[PageId] = ()) -> list[BlockMeasure]:
        """Measure printed blocks first, using whole scans only when every page lacks a block.

        :param versions: Current pages, including fresh replacements.
        :type versions: Sequence[PageVersion]
        :param fresh: Pages measured in this run.
        :type fresh: Collection[PageId]
        :returns: Blocks for computing the common sheet at book resolution.
        :rtype: list[BlockMeasure]
        """
        blocks = [
            block
            for version in versions
            if (block := BlockMeasure.of(version=version, fresh=version.page_id in fresh)) is not None
        ]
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
                blocks.append(
                    BlockMeasure(
                        width=width,
                        height=height,
                        line_height=None,
                        keep_type=True,
                        dpi=physical_dpi(data.get(VersionData.SCAN_DPI)),
                        match=bool(data.get(VersionData.MATCH_TYPE)),
                        corrected=data.get(VersionData.DPI_CORRECTED) is True,
                    )
                )

        return blocks

    def _reference(
        self, params: MetadataMap, versions: Sequence[PageVersion], *, fresh: Collection[PageId] = ()
    ) -> BlockMeasure | None:
        """Resolve one template in the same transaction as the other measurements.

        :param params: Settings shared across recipes.
        :type params: MetadataMap
        :param versions: New measurements and retained versions for the remaining pages.
        :type versions: Sequence[PageVersion]
        :param fresh: Pages with first-pass type settings.
        :type fresh: Collection[PageId]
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
        reference = BlockMeasure.of(version=version, fresh=page.id in fresh) if version is not None else None

        if reference is None:
            message = f'Reference page {position} has no measured content block. Check Geometry or select another page.'
            raise ConflictError(message)

        return reference

    def read(self, stage: Stage, shared: MetadataMap) -> BookSize:
        """Collect current dimensions for the explicit measurement job.

        :param stage: Stage to read.
        :type stage: Stage
        :param shared: Settings common to all recipes.
        :type shared: MetadataMap
        :returns: All measured blocks with an optional template.
        :rtype: BookSize
        :raises ConflictError: When no usable page exists.
        """
        versions = self._versions(stage=stage, leaving_out=())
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
        # settings must never pin the type size of a new full-book run.
        others = self._versions(stage, participating)

        if fresh and (previous := PageSetting.retained(others)):
            selected = (
                self.measures(list(fresh.values()), fresh=fresh)
                if not (previous.letters or previous.line_height)
                else []
            )
            sizes = BookSize(selected)
            return [sizes.by_the_book(params, previous) for params in steps]

        versions = [*others, *fresh.values()]
        measures = self.measures(versions=versions, fresh=fresh)
        if not measures:
            return [{} for _ in steps]

        # Only an automatic extent needs a template. A fully specified format
        # can be rendered even if its original template page was removed.
        automatic = next(
            (
                params
                for params in steps
                if not (params.get(NormalizeParam.PAGE_WIDTH) and params.get(NormalizeParam.PAGE_HEIGHT))
            ),
            None,
        )
        reference = self._reference(automatic, versions, fresh=fresh) if automatic is not None else None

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
    """The half of the normalize step that reads the book: the page size and the line height its pages share.

    :ivar key: Key of the processor of the step, which names the versions it made.
    """

    key: str
    shared_extents: ClassVar[tuple[str, ...]] = (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT)

    @override
    def common_inputs(self, steps: Sequence[MetadataMap]) -> MetadataMap:
        """Choose the physical unit before computing pixel sizes across page kinds.

        :param steps: Active settings of the book's page kinds.
        :type steps: Sequence[MetadataMap]
        :returns: Explicit book DPI if any participating recipe sets it.
        :rtype: MetadataMap
        :raises ConflictError: If the physical references disagree.
        """
        # A target DPI is an equality constraint. Taking a median here would
        # silently change an explicit print size. Only scan DPI is estimated.
        values = {dpi for step in steps if (dpi := physical_dpi(step.get(NormalizeParam.BOOK_DPI)))}
        if len(values) > 1:
            message = (
                f'Conflicting {NormalizeParam.BOOK_DPI} values for {self.key} across page kinds: {sorted(values)}.'
            )
            raise ConflictError(message)
        shared: dict[str, float] = {NormalizeParam.BOOK_DPI: values.pop()} if values else {}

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
        """Tell whether the page size or the line height is 0, which the book fills in when the step runs.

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
        """Work out the page size and the line height that are 0, from the content boxes of the pages of the book.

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
    def measured(self, content: BookContent, stage: Stage, steps: Sequence[MetadataMap]) -> Sequence[MetadataMap]:
        """Measure the pages of the book for the normalize step of each recipe of the stage.

        The margins and the line height of each recipe are measured by its own parameters, since the margins of a kind
        of page are its own, but the sheet is one for the book: the page size written into every recipe is the largest
        width and the largest height measured by any of them.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the steps.
        :type stage: Stage
        :param steps: Parameters of the normalize step in each recipe of the stage that has one.
        :type steps: Sequence[MetadataMap]
        :returns: The fields to write over the parameters of each of the steps, in the same order.
        :rtype: Sequence[MetadataMap]
        :raises ConflictError: If the step has placed no page of the book yet.
        """
        shared = self.common_inputs(steps=steps)
        sizes = BookBlocks(content=content, key=self.key).read(stage=stage, shared=shared)
        own = [sizes.measured(current={**params, **shared}) for params in steps]
        page: dict[str, int] = {
            name: max(int(fields[name]) for fields in own)
            for name in (NormalizeParam.PAGE_WIDTH, NormalizeParam.PAGE_HEIGHT)
        }
        return [{**fields, **page} for fields in own]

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
