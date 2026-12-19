"""Docling Heron segmentation in reading order, with editable picture boundaries."""

import math
from typing import TYPE_CHECKING, override

import numpy as np
from PIL import Image
from pydantic import Field

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.base import ModelProcessor, Params
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, source_size_data
from bookreviver.plugins.kit.heron import CONFIDENCE, Block, detect, install_layout_model, picture_zones, reading_order
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from bookreviver.domain.geometry import LayoutRegion, Zone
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


def _manual(region: LayoutRegion, page: Image.Image, scale: float) -> Block:
    """Clip a hand-drawn full-resolution frame to the raster used for this run.

    :param region: Manual classification.
    :type region: LayoutRegion
    :param page: Raster used for picture tracing.
    :type page: Image.Image
    :param scale: Preview scale.
    :type scale: float
    :returns: Pixel-aligned bounds for the protection mask.
    :rtype: Block
    :raises ConflictError: When a frame misses the page.
    """
    rect = region.rect.scaled(scale)
    # The image is a grid of pixel cells. Floor and ceil include every cell intersecting the frame.
    x, y = max(0, math.floor(rect.left)), max(0, math.floor(rect.top))
    right = min(page.width, math.ceil(rect.left + rect.width))
    bottom = min(page.height, math.ceil(rect.top + rect.height))
    if x >= right or y >= bottom:
        message = 'A layout block falls outside the page. Review the reading order.'
        raise ConflictError(message)
    return Block(region.kind, Rect(left=x, top=y, width=right - x, height=bottom - y), None)


class Layout(ModelProcessor, ModelUser):
    """Store the reading order separately from the ordered protection polygons."""

    params_model = LayoutParams
    spec = ProcessorSpec(
        key='layout.blocks',
        version='3',
        title='Page regions',
        summary='Find text, tables, rulings and pictures in reading order',
        stage=Stage.LAYOUT,
        scope=ProcessorScope.PAGE,
        parameters=LayoutParams.model_json_schema(),
        editor=EditorKind.REGIONS,
        reading_order=True,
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
        edit = step_input.edit
        manual = edit.geometry if edit and isinstance(edit.geometry, Regions) else Regions()
        with Image.open(step_input.image) as page:
            samples = np.asarray(page)
            mode = color_mode_of(samples, data)
            data.update(source_size_data(samples, step_input.scale))
            if manual.blocks is None:
                detections = reading_order(detect(page, self.settings, params.confidence, params.overlap))
                data[VersionData.BLOCKS] = [
                    {'kind': b.kind, 'score': b.score, 'rect': b.rect.scaled(scale).to_data()} for b in detections
                ]
            else:
                # A user-specified order is authoritative. Preserve fractional coordinates across previews.
                detections = [_manual(b, page, step_input.scale) for b in manual.blocks]
                data[VersionData.BLOCKS] = [b.to_data() for b in manual.blocks]
            found: list[Zone] = []

            if params.protect_blocks:
                for block in detections:
                    if block.kind in BlockKind.artwork():
                        found.extend(
                            zone.scaled(scale) for zone in picture_zones(page, block, trace=params.trace_pictures)
                        )

        previous = data.get(VersionData.PICTURE_REGIONS)
        if isinstance(previous, dict):
            found.extend(Regions.from_data(previous).zones)
        data[VersionData.ZONES] = [zone.to_data() for zone in found]
        data[VersionData.PICTURE_REGIONS] = Regions(zones=tuple(found) + manual.zones).to_data()
        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data)])
