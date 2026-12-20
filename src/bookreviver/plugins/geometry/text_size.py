"""Measure recurring glyphs with Tesseract before placing it on the common sheet."""

from statistics import median
from typing import TYPE_CHECKING, override

import numpy as np
from attrs import define, field
from PIL import Image
from pydantic import Field
from tesserocr import PT

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.text_scale import NO_MEASUREMENT, PERCENT
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.body_height import body_height
from bookreviver.plugins.kit.base import ModelProcessor
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, content_frame_of, settle_review
from bookreviver.plugins.kit.heron import detect, install_layout_model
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
    from tesserocr import PyTessBaseAPI

    from bookreviver.plugins.kit.heron import Block
    from bookreviver.ports.processing import StepInput


MINIMUM_EVIDENCE = 1
# The keys of the statistics of one character under REFERENCE_GLYPHS: how many glyphs were read and their median height
GLYPH_COUNT: str = 'count'
GLYPH_HEIGHT: str = 'height'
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
    """Compare like characters, regardless of leading or the proportion of capitals.

    :ivar letter: The character whose height is measured.
    :ivar additional_letters: Characters printed at the height of the letter in this typeface, measured with it.
    :ivar minimum_count: Fewest matching symbols that may set the size.
    :ivar minimum_lines: Fewest distinct lines of text the matching symbols must stand on.
    :ivar balance_lines: Whether each line of text weighs the same, by the median of the medians of the lines.
    :ivar minimum_confidence: Least confidence of Tesseract, in percent, at which a symbol is measured.
    :ivar body_only: Whether only the paragraphs and list items Docling Heron finds are measured.
    :ivar source_dpi: Resolution of the scan that replaces the one it recorded, or zero to keep that one.
    :ivar trust_letter: Whether the measured letter sets the size even where it disagrees with the resolution.
    """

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


def _body_symbol(regions: list[Block], x: float, y: float) -> bool:
    """Accept only centres classified unambiguously as body type.

    :param regions: Heron detections in scan coordinates.
    :type regions: list[Block]
    :param x: Symbol centre column.
    :type x: float
    :param y: Symbol centre row.
    :type y: float
    :returns: Whether the centre belongs to body regions alone.
    :rtype: bool
    """
    # A nested footnote can survive non-maximum suppression inside a larger
    # paragraph. Subtract the union of non-body regions from the body union
    # so neither the order nor the number of overlapping boxes gives a vote.
    found = False
    for region in regions:
        box = region.rect
        if box.left <= x < box.left + box.width and box.top <= y < box.top + box.height:
            if region.kind not in BlockKind.body():
                return False
            found = True
    return found


def _heights(engine: PyTessBaseAPI, params: TypeParams, regions: list[Block] | None, scale: float) -> GlyphEvidence:
    """Filter recognized symbol boxes by their centres in scan coordinates.

    :param engine: Page OCR engine, restricted to the selected frame.
    :type engine: PyTessBaseAPI
    :param params: Reference characters and recognition limits.
    :type params: TypeParams
    :param regions: Layout regions or None for Tesseract segmentation.
    :type regions: list[Block] | None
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
        if regions is None and symbol.BlockType() != PT.FLOWING_TEXT:
            continue

        left, top, right, bottom = symbol.BoundingBox(SYMBOL_LEVEL)
        # Centre membership counts a glyph once even when neighbouring detections overlap.
        # A clipped ascender alone cannot bring a title or a footnote into the body.
        x, y = (left + right) / 2, (top + bottom) / 2
        if regions is None or _body_symbol(regions, x, y):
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


class TextSize(ModelProcessor, ModelUser):
    """Record a full-resolution measurement without interpolating the image a second time."""

    params_model = TypeParams
    spec = ProcessorSpec(
        key='geometry.text_size',
        version='8',
        title='Text size',
        summary='Measure matching body characters for Margins',
        stage=Stage.GEOMETRY,
        scope=ProcessorScope.PAGE,
        parameters=TypeParams.model_json_schema(),
        requires_after=(OrderRule(processor_key='geometry.crop', reason='Measure only the selected text.'),),
    )

    @override
    def install_models(self) -> None:
        """Download the Tesseract model of every language the step offers and the Heron model of the text blocks.

        :raises ConflictError: If the processor was given no settings, or a model cannot be downloaded or verified.
        """
        install_languages(self.settings)
        install_layout_model(self.settings)

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Measure the selected character in ordinary text blocks, excluding headings and pictures.

        :param step_input: Original scan and content frame.
        :type step_input: StepInput
        :returns: The original raster and measurements for the single final resampling.
        :rtype: StepResult
        :raises ConflictError: If the page is missing.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))

        params = TypeParams.model_validate(step_input.params)

        data = dict(step_input.input_data)
        data.pop(VersionData.BODY_HEIGHT_PX, None)
        data.pop(VersionData.NOTE_MIN_SCALE, None)
        if params.source_dpi:
            data[VersionData.DPI] = params.source_dpi
            data[VersionData.DPI_CORRECTED] = True

        with Image.open(step_input.image) as page, tesseract(self.settings, params.language) as engine:
            mode = color_mode_of(np.asarray(page), data)
            frame = content_frame_of(data, step_input.scale)

            left, top, right, bottom = 0, 0, page.width, page.height
            if frame:
                left, top, right, bottom = frame.scaled(step_input.scale).pixel_bounds(*page.size)

            groups = GlyphEvidence()
            if left < right and top < bottom:
                engine.SetImage(page)
                if frame:
                    engine.SetRectangle(left, top, right - left, bottom - top)
                estimate = params.max_note_reduction > 0 and frame is not None
                regions = detect(page, self.settings) if params.body_only or estimate else []
                if estimate:
                    selected = Rect(left=left, top=top, width=right - left, height=bottom - top)
                    data.update(_note_fields(regions, selected, step_input.scale, params.max_note_reduction))
                groups = _heights(engine, params, regions if params.body_only else None, step_input.scale)
        data[VersionData.REFERENCE_GLYPHS] = {
            key: {GLYPH_COUNT: len(values), GLYPH_HEIGHT: median(values)} for key, values in groups.characters.items()
        }

        lines = len(groups.lines)
        sufficient = groups.count >= params.minimum_count and lines >= params.minimum_lines
        data[VersionData.REFERENCE_HEIGHT] = (
            groups.height(balance_lines=params.balance_lines) if sufficient else NO_MEASUREMENT
        )
        data[VersionData.MATCH_TYPE] = sufficient and params.trust_letter
        data[VersionData.REFERENCE_COUNT] = groups.count
        data[VersionData.REFERENCE_LINES] = lines

        review = settle_review(data, None if sufficient else ReviewReason.LOW_CONFIDENCE, step_input.input_data)

        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data, review=review)])
