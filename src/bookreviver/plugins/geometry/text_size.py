"""Measuring the type of a page and choosing the factor that brings it to the type of the book.

``geometry.text_size`` stands between Select content and Margins and leaves its image as it is. It measures the type in
the frame Select content found, or without Select content in the frame its search finds, as Margins does: the height
of a reference letter, read by Tesseract in the body text or, without recognition, taken from the ink of the block, and
the distance between the lines. It then chooses one factor: the conversion of the scan to the resolution of the book,
followed by the correction of the type to the target of the book, which the half of the step that reads the book
(``TextSizeBook``) gives a run where the parameters leave it at 0. Margins applies the factor in the resampling that
places the page, so the strokes are interpolated once. A page whose type is kept, such as a plate, is only converted to
the resolution of the book.
"""

from statistics import median
from typing import TYPE_CHECKING, Annotated, override

import numpy as np
from attrs import define, field, frozen
from PIL import Image
from pydantic import Field
from tesserocr import PT

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.text_scale import (
    DEFAULT_MAX_SCALE_CHANGE,
    NO_MEASUREMENT,
    PERCENT,
    TypeMethod,
    TypeSample,
    TypeTarget,
)
from bookreviver.domain.versions import VersionData, physical_dpi
from bookreviver.plugins.geometry.body_height import body_height
from bookreviver.plugins.geometry.crop import frame_of_input
from bookreviver.plugins.geometry.text_size_book import BOOK_FIELDS, TextSizeBook
from bookreviver.plugins.geometry.text_size_file import steps_of_file
from bookreviver.plugins.kit.base import ModelProcessor, labelled
from bookreviver.plugins.kit.cv_image import (
    NO_IMAGE,
    color_mode_of,
    letter_height,
    line_pitch,
    read_samples,
    settle_review,
)
from bookreviver.plugins.kit.heron import body_mask, detect, install_layout_model
from bookreviver.plugins.kit.tess import (
    ANY_CONFIDENCE,
    FULL_CONFIDENCE,
    LINE_LEVEL,
    SYMBOL_LEVEL,
    LanguageParams,
    install_languages,
    recognized_symbols,
    tesseract,
)
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray
    from tesserocr import PyTessBaseAPI

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.recipes import ProfileFileVersion, Step
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.plugins.kit.heron import Block
    from bookreviver.ports.processing import StepInput

# The key of the step, by which the half that reads the book finds the versions the step made
TEXT_SIZE_KEY: str = 'geometry.text_size'
TEXT_SIZE_TITLE: str = 'Text size'

MINIMUM_EVIDENCE = 1
# The keys of the statistics of one character under REFERENCE_GLYPHS: how many glyphs were read and their median height
GLYPH_COUNT: str = 'count'
GLYPH_HEIGHT: str = 'height'
# The bound of a target height in pixels, wide enough for the type of a large page scanned at a high resolution
MAX_LINE_HEIGHT_PX: float = 1_000.0
# What the measure of a page records beside the letter height and the line height, none of which depends on the targets
# of the book, so a run by other targets takes them from the version of the first run
MEASURED_DATA: tuple[VersionData, ...] = (
    VersionData.REFERENCE_GLYPHS,
    VersionData.REFERENCE_HEIGHT,
    VersionData.MATCH_TYPE,
    VersionData.REFERENCE_COUNT,
    VersionData.REFERENCE_LINES,
    VersionData.BODY_HEIGHT_PX,
    VersionData.NOTE_MIN_SCALE,
)
type LineBox = tuple[int, int, int, int]


@define
class GlyphEvidence:
    """Accepted heights indexed by character and by the parent Tesseract text line.

    :ivar characters: Heights of the accepted symbols, by their character.
    :ivar lines: Heights of the accepted symbols, by the box of the line of text they stand on.
    """

    characters: dict[str, list[float]] = field(factory=dict)
    lines: dict[LineBox, list[float]] = field(factory=dict)

    def add(self, character: str, line: LineBox, height: float) -> None:
        """Record one symbol in full scan units.

        :param character: Matched character.
        :type character: str
        :param line: Full bounding box of the parent line, identifying its column as well.
        :type line: LineBox
        :param height: Height in original pixels.
        :type height: float
        """
        self.characters.setdefault(character, []).append(height)
        self.lines.setdefault(line, []).append(height)

    @property
    def count(self) -> int:
        """Number of accepted symbols across all lines."""
        return sum(map(len, self.characters.values()))

    def height(self, *, balance_lines: bool) -> float:
        """Estimate the height for a nonempty sample.

        :param balance_lines: Give each line the same weight regardless of length.
        :type balance_lines: bool
        :returns: Median in full-resolution pixels.
        :rtype: float
        """
        # The median of line medians bounds the influence of a long footnote
        # even when it contains more reference letters than the whole body.
        if balance_lines:
            return median(median(values) for values in self.lines.values())
        return median(value for group in self.characters.values() for value in group)


class TypeParams(LanguageParams):
    """How the type of a page is measured, and the type of the book it is brought to.

    :ivar method: Whether Tesseract reads the reference letter, or the ink of the block gives the letter height.
    :ivar book_dpi: Resolution of all pages after placement.
    :ivar letter_height: Target height of the body type at book DPI.
    :ivar keep_type: Preserve type size during DPI conversion.
    :ivar line_height: Target distance between the lines of text in pixels, 0 to take the one of the book, or to keep
                       the size of the text where the book has none.
    :ivar max_scale_change: How far the type of a page may be from the target, in percent of the target, before the
                            page is left unscaled and marked for review.
    :ivar letter: The character whose height is measured.
    :ivar additional_letters: Characters printed at the height of the letter in this typeface, measured with it.
    :ivar minimum_count: Fewest matching symbols that may set the size.
    :ivar minimum_lines: Fewest distinct lines of text the matching symbols must stand on.
    :ivar balance_lines: Whether each line of text weighs the same, by the median of the medians of the lines.
    :ivar minimum_confidence: Least confidence of Tesseract, in percent, at which a symbol is measured.
    :ivar body_only: Whether only the paragraphs and list items Docling Heron finds are measured.
    :ivar source_dpi: Resolution of the scan that replaces the one it recorded, or zero to keep that one.
    :ivar trust_letter: Whether the measured letter sets the size even where it disagrees with the resolution.
    :ivar max_note_reduction: How far, in percent, a page with detached notes may be reduced so that the book is
                              sized by its main text, zero to size it by the complete selection.
    """

    method: Annotated[TypeMethod, labelled(TypeMethod)] = Field(
        default=TypeMethod.LETTERS,
        title='Measure by',
        description='Reference characters are read with Tesseract. Lines of text take the height of the ink and the '
        'distance between the lines, without recognition.',
    )
    book_dpi: float = Field(
        default=0,
        ge=0,
        allow_inf_nan=False,
        title='Book DPI',
        description='Output resolution before matching type. Zero takes the median known scan DPI.',
    )
    letter_height: float = Field(
        default=0,
        ge=0,
        le=MAX_LINE_HEIGHT_PX,
        title='Body letter height, px',
        description='Zero uses the median measured glyph height at book DPI. Takes priority over line spacing.',
    )
    keep_type: bool = Field(
        default=False,
        title='Keep original type size',
        description='Apply DPI conversion only. Use for chapters with different type or illustrated pages.',
    )
    line_height: float = Field(
        default=0.0,
        ge=0,
        le=MAX_LINE_HEIGHT_PX,
        title='Line height',
        description='Distance between the lines of text, in pixels; 0 takes the median of the pages of the book when '
        'the book is run, and keeps the size of the text when one page is. Measure the book fills it in',
    )
    max_scale_change: float = Field(
        default=DEFAULT_MAX_SCALE_CHANGE,
        ge=0,
        le=PERCENT,
        title='Largest change of size',
        description='Maximum type difference after DPI conversion. Larger differences go to review.',
    )
    letter: str = Field(
        default='\N{CYRILLIC SMALL LETTER O}',
        min_length=1,
        max_length=1,
        title='Reference character',
        description='One frequent lowercase character in the language of the book.',
    )
    additional_letters: str = Field(
        default='',
        title='Additional characters of the same height',
        description='Enter characters whose printed height matches the reference in this typeface. Case matters.',
    )
    minimum_count: int = Field(
        default=MINIMUM_EVIDENCE,
        ge=MINIMUM_EVIDENCE,
        title='Minimum number of matching symbols',
        description='Request review instead of trusting a smaller sample to override the scan DPI.',
    )
    minimum_lines: int = Field(
        default=MINIMUM_EVIDENCE,
        ge=MINIMUM_EVIDENCE,
        title='Minimum matching lines',
        description='Require accepted symbols on this many distinct OCR lines before trusting the height.',
    )
    balance_lines: bool = Field(
        default=False,
        title='Give each line equal weight',
        description='Use the median of line medians when a long caption or footnote could dominate short paragraphs.',
    )
    minimum_confidence: float = Field(
        default=ANY_CONFIDENCE,
        ge=ANY_CONFIDENCE,
        le=FULL_CONFIDENCE,
        allow_inf_nan=False,
        title='Minimum OCR confidence (%)',
        description='Exclude uncertain symbols from the measurements. Zero accepts every recognized reference.',
    )
    body_only: bool = Field(
        default=False,
        title='Measure only the main type',
        description='Use Docling Heron to include paragraphs and list items and exclude notes, captions and headings.',
    )
    max_note_reduction: float = Field(
        default=0,
        ge=0,
        le=PERCENT,
        allow_inf_nan=False,
        title='Maximum reduction for detached notes (%)',
        description='Zero keeps standard sizing. With a selection, Heron separates footnotes and running heads '
        'for automatic book height. Reserve enough height to limit shrinking the complete frame. '
        '100 removes the reserve. Fixed dimensions and a reference page take priority.',
    )
    source_dpi: float = Field(
        default=0,
        ge=0,
        allow_inf_nan=False,
        title='Corrected scan DPI',
        description='Set book calibration even when matching by letter. Zero keeps the scan tag.',
    )
    trust_letter: bool = Field(
        default=False,
        title='Match by letter despite DPI discrepancies',
        description='Allow the measured letter to override the size limit. Use only for the same typeface and size.',
    )


def _heights(engine: PyTessBaseAPI, params: TypeParams, body: NDArray[np.bool_] | None, scale: float) -> GlyphEvidence:
    """Filter recognized symbol boxes by their centres in scan coordinates.

    :param engine: Page OCR engine, restricted to the selected frame.
    :type engine: PyTessBaseAPI
    :param params: Reference characters and recognition limits.
    :type params: TypeParams
    :param body: The running text of the page as Docling Heron finds it, or None for the segmentation of Tesseract.
    :type body: NDArray[np.bool_] | None
    :param scale: Preview scale.
    :type scale: float
    :returns: Full-resolution heights grouped by character and line.
    :rtype: GlyphEvidence
    """
    heights = GlyphEvidence()
    letters = set(params.letter + params.additional_letters)

    for symbol in recognized_symbols(engine=engine):
        letter = symbol.GetUTF8Text(SYMBOL_LEVEL)
        if not letter or letter not in letters:
            continue

        # Use Tesseract's own typographic and confidence evidence. A drop
        # capital or a footnote index is a different size even in body text.
        if symbol.SymbolIsSuperscript() or symbol.SymbolIsSubscript() or symbol.SymbolIsDropcap():
            continue
        if symbol.Confidence(SYMBOL_LEVEL) < params.minimum_confidence:
            continue
        if body is None and symbol.BlockType() != PT.FLOWING_TEXT:
            continue

        left, top, right, bottom = symbol.BoundingBox(SYMBOL_LEVEL)
        # Centre membership counts a glyph once even when neighbouring detections overlap.
        # A clipped ascender alone cannot bring a title or a footnote into the body.
        x, y = (left + right) / 2, (top + bottom) / 2
        if body is None or body[int(y), int(x)]:
            heights.add(letter, symbol.BoundingBox(LINE_LEVEL), (bottom - top) / scale)

    return heights


def _note_fields(regions: list[Block], selected: Rect, scale: float, reduction: float) -> dict[str, float]:
    """Store layout evidence in the same full scan coordinates as the selected box.

    :param regions: Detected layout in the current raster.
    :type regions: list[Block]
    :param selected: Clipped content frame.
    :type selected: Rect
    :param scale: Ratio of current to full resolution.
    :type scale: float
    :param reduction: Permitted loss of height in percent.
    :type reduction: float
    :returns: Sizing constraints only when a detached band exists.
    :rtype: dict[str, float]
    """
    height = body_height(regions, selected)
    if height is None:
        return {}
    return {
        VersionData.BODY_HEIGHT_PX: height / scale,
        VersionData.NOTE_MIN_SCALE: (PERCENT - reduction) / PERCENT,
    }


@frozen(kw_only=True)
class TypeMeasure:
    """What the step measured of the type of a page, in the pixels of the full image.

    :ivar letters: Height of the reference letter, or zero when the page gave none.
    :ivar pitch: Distance between the lines, or None when the page has fewer than three lines or the sample of the
                 letter was rejected.
    :ivar sufficient: Whether Tesseract read enough reference letters, always true for the measure by the ink.
    """

    letters: float
    pitch: float | None
    sufficient: bool = True


class PageType:
    """The type of one page on its way to a factor: the frame it is measured in, what was measured and the scale.

    :ivar data: The data of the version being made, which the measure and the factor are recorded into.
    """

    def __init__(self, processor: TextSize, step_input: StepInput, params: TypeParams) -> None:
        """Read the data of the input, with the resolution corrected by hand when the parameters give one.

        :param processor: The step, whose settings name the directory of the models.
        :type processor: TextSize
        :param step_input: The image, its data and its scale.
        :type step_input: StepInput
        :param params: The parameters of the step.
        :type params: TypeParams
        """
        self._processor = processor
        self._input = step_input
        self._params = params

        data = dict(step_input.input_data)
        data.pop(VersionData.BODY_HEIGHT_PX, None)
        data.pop(VersionData.NOTE_MIN_SCALE, None)
        if params.source_dpi:
            data[VersionData.DPI] = params.source_dpi
            data[VersionData.DPI_CORRECTED] = True
        self.data = data

    def measure(self, page: Image.Image, samples: Samples) -> TypeMeasure:
        """Measure the type in the frame Select content found, else in the one its search finds, else on the whole page.

        The frame Margins places is found the same way, so the type and the box come from one area of the page.

        :param page: The image of the page, which Tesseract and Docling Heron read.
        :type page: Image.Image
        :param samples: The samples of the same image, which the ink of the block is measured on.
        :type samples: Samples
        :returns: The letter height and the distance between the lines.
        :rtype: TypeMeasure
        """
        scale = self._input.scale
        frame = frame_of_input(self.data, samples, scale)
        recorded = frame is not None and frame.recorded
        left, top, right, bottom = 0, 0, page.width, page.height

        if frame:
            left, top, right, bottom = frame.rect.pixel_bounds(*page.size)

        if not (left < right and top < bottom):
            if self._reads_letters:
                self._record(GlyphEvidence())
            return TypeMeasure(letters=0.0, pitch=None, sufficient=not self._reads_letters)

        # The reserve of the notes is measured only in the frame Select content chose
        estimate = self._params.max_note_reduction > 0 and recorded
        detects = (self._params.body_only and self._reads_letters) or estimate
        regions = detect(page, self._processor.settings) if detects else []
        if estimate:
            selected = Rect(left=left, top=top, width=right - left, height=bottom - top)
            self.data.update(_note_fields(regions, selected, scale, self._params.max_note_reduction))

        block = samples[top:bottom, left:right]
        pitch = self._pitch(block, framed=recorded)
        if not self._reads_letters:
            letters = 0.0 if self._params.keep_type else letter_height(block=block, scale=scale, pitch=pitch)
            return TypeMeasure(letters=letters, pitch=pitch)

        sufficient, letters = self._read_letters(page, (left, top, right, bottom) if frame else None, regions)
        # A rejected sample, such as a page of footnotes only, cannot establish the body pitch either
        return TypeMeasure(letters=letters, pitch=pitch if sufficient else None, sufficient=sufficient)

    def _pitch(self, block: Samples, *, framed: bool) -> float | None:
        """Take the distance between the lines Select content measured on its frame, or measure it on the block.

        :param block: The samples of the frame.
        :type block: Samples
        :param framed: Whether the block is the frame Select content found.
        :type framed: bool
        :returns: The distance in the pixels of the full image, or None when the block has fewer than three lines.
        :rtype: float | None
        """
        known = self.data.get(VersionData.LINE_HEIGHT_PX)
        if framed and isinstance(known, int | float) and known > 0:
            return float(known)
        found = line_pitch(block)
        return None if found is None else found / self._input.scale

    @property
    def _reads_letters(self) -> bool:
        """Whether Tesseract reads the reference letter, which a page that keeps its type never needs."""
        return self._params.method is TypeMethod.LETTERS and not self._params.keep_type

    def _read_letters(
        self, page: Image.Image, bounds: tuple[int, int, int, int] | None, regions: list[Block]
    ) -> tuple[bool, float]:
        """Measure the reference letter with Tesseract, and record what it read.

        :param page: The image of the page.
        :type page: Image.Image
        :param bounds: Left, top, right and bottom of the frame Select content found, which the recognition is
                       restricted to, or None to read the whole page.
        :type bounds: tuple[int, int, int, int] | None
        :param regions: The layout Docling Heron found, empty when it was not asked.
        :type regions: list[Block]
        :returns: Whether enough letters were read, and their height, or ``NO_MEASUREMENT`` when too few were.
        :rtype: tuple[bool, float]
        """
        params = self._params
        with tesseract(self._processor.settings, params.language) as engine:
            engine.SetImage(page)
            if bounds is not None:
                left, top, right, bottom = bounds
                engine.SetRectangle(left, top, right - left, bottom - top)
            body = body_mask(regions, page.size) if params.body_only else None
            groups = _heights(engine, params, body, self._input.scale)
        return self._record(groups)

    def _record(self, groups: GlyphEvidence) -> tuple[bool, float]:
        """Record the letters Tesseract read, and decide whether they are enough to measure the type.

        :param groups: The heights of the letters that were read, empty when the frame holds no pixel.
        :type groups: GlyphEvidence
        :returns: Whether enough letters were read, and their height, or ``NO_MEASUREMENT`` when too few were.
        :rtype: tuple[bool, float]
        """
        params, data = self._params, self.data
        data[VersionData.REFERENCE_GLYPHS] = {
            key: {GLYPH_COUNT: len(values), GLYPH_HEIGHT: median(values)} for key, values in groups.characters.items()
        }
        lines = len(groups.lines)
        sufficient = self._enough(groups.count, lines)
        letters = groups.height(balance_lines=params.balance_lines) if sufficient else NO_MEASUREMENT

        data[VersionData.REFERENCE_HEIGHT] = letters
        data[VersionData.MATCH_TYPE] = sufficient and params.trust_letter
        data[VersionData.REFERENCE_COUNT] = groups.count
        data[VersionData.REFERENCE_LINES] = lines
        return sufficient, letters

    def recorded(self, measured: MetadataMap) -> TypeMeasure:
        """Take what the step measured of the page from a version it made of the same input with other targets.

        The measure reads no target of the type, so a run that the book gives other targets only chooses the factor
        again, and neither Tesseract nor Docling Heron reads the page a second time.

        :param measured: The data of the version the step made of the same input with other targets of the book.
        :type measured: MetadataMap
        :returns: The letter height and the distance between the lines that version measured.
        :rtype: TypeMeasure
        """
        self.data.update({key.value: measured[key] for key in MEASURED_DATA if key in measured})
        letters, pitch = measured.get(VersionData.GLYPH_HEIGHT), measured.get(VersionData.LINE_HEIGHT_PX)
        count, lines = measured.get(VersionData.REFERENCE_COUNT), measured.get(VersionData.REFERENCE_LINES)
        enough = isinstance(count, int) and isinstance(lines, int) and self._enough(count, lines)
        return TypeMeasure(
            letters=float(letters) if isinstance(letters, int | float) else 0.0,
            pitch=float(pitch) if isinstance(pitch, int | float) else None,
            sufficient=enough or not self._reads_letters,
        )

    def _enough(self, count: int, lines: int) -> bool:
        """Tell whether Tesseract read enough reference letters on enough lines to measure the type.

        :param count: How many reference letters were read.
        :type count: int
        :param lines: On how many lines they were read.
        :type lines: int
        :returns: Whether both reach the least the parameters ask for.
        :rtype: bool
        """
        return count >= self._params.minimum_count and lines >= self._params.minimum_lines

    def scaled(self, measure: TypeMeasure) -> ReviewReason | None:
        """Choose the factor of the page and record it with what it was chosen from.

        :param measure: What was measured of the type of the page.
        :type measure: TypeMeasure
        :returns: Why the page needs a look, or None.
        :rtype: ReviewReason | None
        """
        params, data = self._params, self.data
        dpi = physical_dpi(data.get(VersionData.DPI)) or 0.0
        corrected = bool(dpi) and data.get(VersionData.DPI_CORRECTED) is True
        match = bool(data.get(VersionData.MATCH_TYPE))

        sample = TypeSample(
            letters=measure.letters,
            line_height=measure.pitch or 0.0,
            dpi=dpi or None,
            keep_type=params.keep_type,
            match=match,
            corrected=corrected,
        )
        fit = sample.fitted(
            TypeTarget(
                dpi=params.book_dpi,
                letters=params.letter_height,
                pitch=params.line_height,
                limit=params.max_scale_change,
            )
        )

        data |= {
            VersionData.TYPE_SCALE: fit.factor,
            VersionData.TYPE_DPI: fit.dpi,
            VersionData.BODY_TYPE: fit.body,
            VersionData.GLYPH_HEIGHT: measure.letters,
            VersionData.SCAN_DPI: dpi,
            VersionData.DPI_CORRECTED: corrected,
            VersionData.MATCH_TYPE: match,
            # The page was measured, whatever the step before it left unchanged
            VersionData.SKIPPED: False,
        }

        if measure.pitch is None:
            data.pop(VersionData.LINE_HEIGHT_PX, None)
        else:
            data[VersionData.LINE_HEIGHT_PX] = measure.pitch

        return fit.review or (None if measure.sufficient else ReviewReason.LOW_CONFIDENCE)


class TextSize(ModelProcessor, ModelUser):
    """Measures the type of a page and chooses the factor Margins scales it by, without resampling the image."""

    params_model = TypeParams
    book_step = TextSizeBook(TEXT_SIZE_KEY)
    spec = ProcessorSpec(
        key=TEXT_SIZE_KEY,
        version='10',
        title=TEXT_SIZE_TITLE,
        summary='Bring the type of every page to the type of the book',
        stage=Stage.GEOMETRY,
        scope=ProcessorScope.PAGE,
        parameters=TypeParams.model_json_schema(),
        book_fields=tuple(name.value for name in BOOK_FIELDS),
        requires_after=(OrderRule(processor_key='geometry.crop', reason='Measure only the selected text.'),),
    )

    @override
    def steps_of_file(self, steps: Sequence[Step], version: ProfileFileVersion, /) -> Sequence[Step]:
        """Move the type of the page from the Margins step of a file of an earlier format into the Text size step.

        :param steps: The steps of the file, in their order.
        :type steps: Sequence[Step]
        :param version: Version of the format the file was written in.
        :type version: ProfileFileVersion
        :returns: The steps as the current format states them.
        :rtype: Sequence[Step]
        """
        return steps_of_file(self.spec.key, steps, version)

    @override
    def install_models(self) -> None:
        """Download the Tesseract model of every language the step offers and the Heron model of the text blocks.

        :raises ConflictError: If the processor was given no settings, or a model cannot be downloaded or verified.
        """
        install_languages(self.settings)
        install_layout_model(self.settings)

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Measure the type of the page and choose the factor that brings it to the type of the book.

        :param step_input: Original scan and content frame.
        :type step_input: StepInput
        :returns: The original raster and the factor for the single final resampling.
        :rtype: StepResult
        :raises ConflictError: If the page is missing.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))

        params = TypeParams.model_validate(step_input.params)
        page_type = PageType(self, step_input, params)

        with Image.open(step_input.image) as page:
            mode = color_mode_of(np.asarray(page), page_type.data)
            if step_input.measured is None:
                measure = page_type.measure(page, read_samples(step_input.image))
            else:
                measure = page_type.recorded(step_input.measured)

        review = page_type.scaled(measure)
        data = page_type.data
        review = settle_review(data, review, step_input.input_data)
        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data, review=review)])
