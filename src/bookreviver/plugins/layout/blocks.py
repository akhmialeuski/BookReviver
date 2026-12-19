"""Docling Heron segmentation in reading order, with editable picture boundaries."""

from typing import TYPE_CHECKING, override

import numpy as np
from PIL import Image
from pydantic import Field

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.base import ModelProcessor, Params
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, source_size_data
from bookreviver.plugins.kit.heron import CONFIDENCE, detect, install_layout_model, picture_zones, reading_order
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from bookreviver.domain.geometry import Zone
    from bookreviver.ports.processing import StepInput


class LayoutParams(Params):
    """Docling model thresholds and protection.

    :ivar confidence: Confidence below which a block the model finds is dropped.
    :ivar overlap: Share of the union two blocks may have in common before the weaker is dropped.
    :ivar protect_blocks: Whether the pixels of a picture keep their original values when the paper is corrected.
    :ivar trace_pictures: Whether a picture follows the contours of its tones instead of its rectangle.
    """

    confidence: float = Field(
        default=CONFIDENCE,
        gt=0,
        le=1,
        title='Minimum model confidence',
        description='Docling Heron downloads once and runs locally.',
    )
    overlap: float = Field(
        default=0.5,
        ge=0,
        le=1,
        title='Maximum shared area (IoU)',
        description='Suppress weaker duplicates when most of the union overlaps.',
    )
    protect_blocks: bool = Field(
        default=True,
        title='Protect detected pictures',
        description='Keep original pixels inside model detections during paper correction.',
    )
    trace_pictures: bool = Field(
        default=False,
        title='Trace continuous tones inside pictures',
        description='Follow contours instead of preserving full illustration rectangles.',
    )


class Layout(ModelProcessor, ModelUser):
    """Store the reading order separately from the ordered protection polygons."""

    params_model = LayoutParams
    spec = ProcessorSpec(
        key='layout.blocks',
        version='1',
        title='Page regions',
        summary='Find text, tables, rulings and pictures in reading order',
        stage=Stage.LAYOUT,
        scope=ProcessorScope.PAGE,
        parameters=LayoutParams.model_json_schema(),
        editor=EditorKind.REGIONS,
    )

    @override
    def install_models(self) -> None:
        """Download the Heron model of the blocks.

        :raises ConflictError: If the processor was given no settings, or the model cannot be downloaded or verified.
        """
        install_layout_model(self.settings)

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Analyse a page without recompressing its raster.

        :param step_input: Scan and optional user corrections.
        :type step_input: StepInput
        :returns: Reading order and editable protection polygons.
        :rtype: StepResult
        :raises ConflictError: If there is no page image.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))

        params = LayoutParams.model_validate(step_input.params)
        data = dict(step_input.input_data)
        scale = 1 / step_input.scale

        with Image.open(step_input.image) as page:
            samples = np.asarray(page)
            mode = color_mode_of(samples, data)
            data.update(source_size_data(samples, step_input.scale))

            detections = reading_order(detect(page, self.settings, params.confidence, params.overlap))
            blocks = [{'kind': b.kind, 'score': b.score, 'rect': b.rect.scaled(scale).to_data()} for b in detections]

            found: list[Zone] = []

            if params.protect_blocks:
                for block in detections:
                    if block.kind is BlockKind.PICTURE:
                        found.extend(
                            zone.scaled(scale) for zone in picture_zones(page, block, trace=params.trace_pictures)
                        )

        previous = data.get(VersionData.PICTURE_REGIONS)
        if isinstance(previous, dict):
            found.extend(Regions.from_data(previous).zones)

        edit = step_input.edit
        corrections = edit.geometry.zones if edit and isinstance(edit.geometry, Regions) else ()

        data[VersionData.BLOCKS] = blocks
        data[VersionData.ZONES] = [zone.to_data() for zone in found]
        data[VersionData.PICTURE_REGIONS] = Regions(zones=tuple(found) + corrections).to_data()

        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data)])
