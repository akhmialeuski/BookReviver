"""Docling Heron segmentation in reading order, with editable picture boundaries."""

from typing import TYPE_CHECKING, override

import numpy as np
from PIL import Image
from pydantic import Field

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Rect, Regions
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
    :ivar overlap: Share of the union two detections may have in common before the weaker is dropped, and share of a
                   detection's own area a pinned block may hold before the detection yields to it.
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
        title='Maximum shared area',
        description=(
            'Suppress weaker duplicates when most of the union overlaps. '
            'Drop a detection when a pinned block holds more than this share of it.'
        ),
    )
    protect_blocks: bool = Field(
        default=True,
        title='Protect detected pictures',
        description='Keep original pixels inside model detections during paper correction.',
    )
    trace_pictures: bool = Field(
        default=False,
        title='Trace continuous tones inside pictures',
        description='Trace artwork contours and leave enclosed paper available for text processing.',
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
    x, y, right, bottom = region.rect.scaled(scale).pixel_bounds(page.width, page.height)

    if x >= right or y >= bottom:
        message = 'A layout block falls outside the page. Review the reading order.'
        raise ConflictError(message)

    return Block(region.kind, Rect(left=x, top=y, width=right - x, height=bottom - y), None)


def _intersection(candidate: Rect, fixed: Rect) -> float:
    """Measure the area two half-open rectangles have in common.

    :param candidate: Automatic frame in the current raster.
    :type candidate: Rect
    :param fixed: Pinned frame or original detection in the same raster.
    :type fixed: Rect
    :returns: The shared area in square pixels, zero for frames that do not meet.
    :rtype: float
    """
    right = min(candidate.left + candidate.width, fixed.left + fixed.width)
    bottom = min(candidate.top + candidate.height, fixed.top + fixed.height)

    return max(0, right - max(candidate.left, fixed.left)) * max(0, bottom - max(candidate.top, fixed.top))


def _duplicate(candidate: Rect, *, fixed: Rect, overlap: float) -> bool:
    """Compare half-open rectangles at the detector's configured IoU threshold.

    :param candidate: Automatic frame in the current raster.
    :type candidate: Rect
    :param fixed: Original detection of a pinned block in the same raster.
    :type fixed: Rect
    :param overlap: Maximum IoU allowed between distinct detections.
    :type overlap: float
    :returns: Whether the candidate is the detection the person corrected.
    :rtype: bool
    """
    if candidate == fixed:
        return True

    intersection = _intersection(candidate, fixed)
    union = candidate.width * candidate.height + fixed.width * fixed.height - intersection

    return intersection > overlap * union


def _covered(candidate: Rect, *, fixed: Rect, overlap: float) -> bool:
    """Tell whether a corrected frame holds most of a detection, as when the person drags a pin over a neighbour.

    :param candidate: Automatic frame in the current raster.
    :type candidate: Rect
    :param fixed: Corrected frame of a pinned block in the same raster.
    :type fixed: Rect
    :param overlap: Share of the candidate's own area the corrected frame may hold before the candidate yields.
    :type overlap: float
    :returns: Whether the corrected frame replaces this candidate.
    :rtype: bool
    """
    if candidate == fixed:
        return True

    return _intersection(candidate, fixed) > overlap * candidate.width * candidate.height


def _combine(
    automatic: list[Block], fixed: list[Block], *, manual: Regions, scale: float, overlap: float
) -> tuple[list[Block], list[dict[str, object]]]:
    """Merge authoritative frames with refreshed detections before recursive XY-cut.

    :param automatic: Fresh model output.
    :type automatic: list[Block]
    :param fixed: Raster-aligned hand frames.
    :type fixed: list[Block]
    :param manual: Full resolution corrections.
    :type manual: Regions
    :param scale: Ratio of preview to full size.
    :type scale: float
    :param overlap: Model IoU threshold.
    :type overlap: float
    :returns: Reading order for tracing and full precision records for storage.
    :rtype: tuple[list[Block], list[dict[str, object]]]
    """
    regions = manual.blocks or ()

    # Manual frames never suppress each other. A detection mostly inside a corrected frame yields to it, so a pin
    # enlarged over a neighbour absorbs it, and the original bounds stop a moved picture leaving a second mask behind.
    corrected = [b.rect for b in fixed]
    found = [r.source.scaled(scale) for r in regions if r.source]
    remaining = [
        b
        for b in automatic
        if not any(_covered(b.rect, fixed=box, overlap=overlap) for box in corrected)
        and not any(_duplicate(b.rect, fixed=box, overlap=overlap) for box in found)
    ]
    ordered = reading_order([*fixed, *remaining])

    # Two hand frames may alias the same preview pixel. Identity keeps the
    # original fractional coordinates distinct even when their bounds agree.
    originals = {id(b): r for b, r in zip(fixed, regions, strict=True)}
    records: list[dict[str, object]] = [
        originals[id(b)].to_data() if id(b) in originals else b.to_data(1 / scale) for b in ordered
    ]

    return ordered, records


class Layout(ModelProcessor, ModelUser):
    """Store the reading order separately from the ordered protection polygons."""

    params_model = LayoutParams
    spec = ProcessorSpec(
        key='layout.blocks',
        version='7',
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
            detections = [_manual(b, page, step_input.scale) for b in manual.blocks or ()]

            if manual.blocks is None or manual.refresh_blocks:
                automatic = detect(page, self.settings, params.confidence, params.overlap)
                detections, data[VersionData.BLOCKS] = _combine(
                    automatic, detections, manual=manual, scale=step_input.scale, overlap=params.overlap
                )
            else:
                # A user-specified order is authoritative. Preserve fractional coordinates across previews.
                data[VersionData.BLOCKS] = [b.to_data() for b in manual.blocks]

            found: list[Zone] = []
            if params.protect_blocks:
                zones = picture_zones(page, detections, trace=params.trace_pictures)
                found.extend(zone.scaled(scale) for zone in zones)

        previous = data.get(VersionData.PICTURE_REGIONS)
        if isinstance(previous, dict):
            found.extend(Regions.from_data(previous).zones)

        data[VersionData.ZONES] = [zone.to_data() for zone in found]
        data[VersionData.PICTURE_REGIONS] = Regions(zones=tuple(found) + manual.zones).to_data()

        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data)])
