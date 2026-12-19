"""Measure one recurring letter with Tesseract before placing it on the common sheet."""

from statistics import median
from typing import TYPE_CHECKING, override

import numpy as np
from PIL import Image
from pydantic import Field
from tesserocr import PT

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.base import ModelProcessor
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, content_frame_of, settle_review
from bookreviver.plugins.kit.heron import detect, install_layout_model
from bookreviver.plugins.kit.tess import SYMBOL_LEVEL, LanguageParams, install_languages, recognized_symbols, tesseract
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from tesserocr import PyTessBaseAPI

    from bookreviver.domain.geometry import Rect
    from bookreviver.ports.processing import StepInput


class TypeParams(LanguageParams):
    """Compare like characters, regardless of leading or the proportion of capitals.

    :ivar letter: The character whose height is measured.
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
    body_only: bool = Field(
        default=False,
        title='Measure only the main type',
        description='Use Docling Heron to include paragraphs and list items and exclude notes, captions and headings.',
    )
    source_dpi: float = Field(
        default=0,
        ge=0,
        title='Corrected scan DPI',
        description='Override a wrong or missing scanner tag. Zero keeps the recorded value.',
    )
    trust_letter: bool = Field(
        default=False,
        title='Match by letter despite DPI discrepancies',
        description='Allow the measured letter to override the size limit. Use only for the same typeface and size.',
    )


def _heights(engine: PyTessBaseAPI, letter: str, body: list[Rect] | None, scale: float) -> list[float]:
    """Filter recognized symbol boxes by their centres in scan coordinates.

    :param engine: Page OCR engine, restricted to the selected frame.
    :type engine: PyTessBaseAPI
    :param letter: Character shared by the measured pages.
    :type letter: str
    :param body: Eligible text regions or None for Tesseract segmentation.
    :type body: list[Rect] | None
    :param scale: Preview scale.
    :type scale: float
    :returns: Heights in full-resolution pixels.
    :rtype: list[float]
    """
    heights: list[float] = []

    for symbol in recognized_symbols(engine=engine):
        if symbol.GetUTF8Text(SYMBOL_LEVEL) != letter:
            continue
        if body is None and symbol.BlockType() != PT.FLOWING_TEXT:
            continue

        left, top, right, bottom = symbol.BoundingBox(SYMBOL_LEVEL)

        # Centre membership counts a glyph once even when neighbouring detections overlap.
        # A clipped ascender alone cannot bring a title or a footnote into the body.
        x, y = (left + right) / 2, (top + bottom) / 2

        if body is None or any(r.left <= x < r.left + r.width and r.top <= y < r.top + r.height for r in body):
            heights.append((bottom - top) / scale)

    return heights


class TextSize(ModelProcessor, ModelUser):
    """Record a full-resolution measurement without interpolating the image a second time."""

    params_model = TypeParams
    spec = ProcessorSpec(
        key='geometry.text_size',
        version='2',
        title='Text size',
        summary='Measure a recurring character for Margins',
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
        if params.source_dpi:
            data[VersionData.DPI] = params.source_dpi

        with Image.open(step_input.image) as page, tesseract(self.settings, params.language) as engine:
            mode = color_mode_of(np.asarray(page), data)
            engine.SetImage(page)
            if frame := content_frame_of(data, step_input.scale):
                rect = frame.scaled(step_input.scale)
                engine.SetRectangle(round(rect.left), round(rect.top), round(rect.width), round(rect.height))

            body = None
            if params.body_only:
                body = [b.rect for b in detect(page, self.settings) if b.kind in BlockKind.body()]

            heights = _heights(engine, params.letter, body, step_input.scale)

        # Each occurrence votes once. The median is invariant to isolated OCR box outliers.
        data[VersionData.REFERENCE_HEIGHT] = median(heights) if heights else 0.0
        data[VersionData.MATCH_TYPE] = bool(heights and params.trust_letter)
        data[VersionData.REFERENCE_COUNT] = len(heights)

        review = settle_review(data, None if heights else ReviewReason.LOW_CONFIDENCE, step_input.input_data)
        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data, review=review)])
