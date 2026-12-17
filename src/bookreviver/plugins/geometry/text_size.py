"""Measure one recurring letter with Tesseract before placing it on the common sheet."""

from statistics import median
from typing import TYPE_CHECKING, cast, override

import numpy as np
from PIL import Image
from pydantic import Field
from tesserocr import PT, RIL, iterate_level

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.base import ModelProcessor
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, content_frame_of, settle_review
from bookreviver.plugins.kit.tess import LanguageParams, install_languages, tesseract
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from bookreviver.ports.processing import StepInput


class TypeParams(LanguageParams):
    """Compare like characters, regardless of leading or the proportion of capitals."""

    letter: str = Field(
        default='\N{CYRILLIC SMALL LETTER O}',
        min_length=1,
        max_length=1,
        title='Reference character',
        description='One frequent lowercase character in the language of the book.',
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


class TextSize(ModelProcessor, ModelUser):
    """Record a full-resolution measurement without interpolating the image a second time."""

    params_model = TypeParams
    spec = ProcessorSpec(
        key='geometry.text_size',
        version='1',
        title='Text size',
        summary='Measure a recurring character for Margins',
        stage=Stage.GEOMETRY,
        scope=ProcessorScope.PAGE,
        parameters=TypeParams.model_json_schema(),
        requires_after=(OrderRule(processor_key='geometry.crop', reason='Measure only the selected text.'),),
    )

    @override
    def install_models(self) -> None:
        """Download the Tesseract model of every language the step offers.

        :raises ConflictError: If the processor was given no settings, or a model cannot be downloaded or verified.
        """
        install_languages(self.settings)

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
        heights = []
        with Image.open(step_input.image) as page, tesseract(self.settings, params.language) as engine:
            mode = color_mode_of(np.asarray(page), data)
            engine.SetImage(page)
            if frame := content_frame_of(data, step_input.scale):
                rect = frame.scaled(step_input.scale)
                engine.SetRectangle(round(rect.left), round(rect.top), round(rect.width), round(rect.height))
            if engine.Recognize() and (iterator := engine.GetIterator()):
                for symbol in iterate_level(iterator, cast('RIL', RIL.SYMBOL)):
                    if symbol.BlockType() != PT.FLOWING_TEXT or symbol.GetUTF8Text(RIL.SYMBOL) != params.letter:
                        continue
                    _, top, _, bottom = symbol.BoundingBox(RIL.SYMBOL)
                    heights.append((bottom - top) / step_input.scale)
        # Each occurrence votes once. The median is invariant to isolated OCR box outliers.
        data[VersionData.REFERENCE_HEIGHT] = median(heights) if heights else 0.0
        data[VersionData.MATCH_TYPE] = bool(heights and params.trust_letter)
        data[VersionData.REFERENCE_COUNT] = len(heights)
        review = settle_review(data, None if heights else ReviewReason.LOW_CONFIDENCE, step_input.input_data)
        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data, review=review)])
