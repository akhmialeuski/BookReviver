"""Restore a uniform paper tone by morphological flat-field correction."""

from typing import TYPE_CHECKING, Annotated, Final, override

import cv2
import numpy as np
from pydantic import Field

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Regions
from bookreviver.domain.images import ColorMode
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_settings import PaperParam, PaperSurface
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper_book import DEFAULT_SURFACE, PaperBook
from bookreviver.plugins.kit.base import HexColour, ModelProcessor, OptionalHexColour, Params, labelled
from bookreviver.plugins.kit.cv_image import (
    COLOR_PLANES,
    NO_IMAGE,
    WHITE,
    content_frame_of,
    image_data,
    odd_size,
    read_samples,
    source_size_data,
    write_png,
)
from bookreviver.plugins.kit.pictures import PictureZones
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from bookreviver.domain.geometry import Rect
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput

# The warm white a page is given in sample mode until the user picks the colour of the paper of the book
WARM_WHITE_PAPER_RGB: Final[str] = '#fffaf0'
PAPER_KEY: Final[str] = 'background.paper'


class PaperParams(Params):
    """Physical extent of the largest dark mark and the target paper.

    :ivar surface: What the paper becomes: one colour of the book, white, a sample, the median of the page or its
                   texture.
    :ivar book_colour: The one colour of the book, or empty to measure it across the book.
    :ivar colour: The colour the paper becomes when the surface is a sample.
    :ivar span: Side in pixels of the scan of the window whose closing wipes the strokes out of the paper estimate.
    :ivar clear_margins: Whether the space outside the frame of the text is painted with the paper.
    """

    surface: Annotated[PaperSurface, labelled(PaperSurface)] = Field(
        default=DEFAULT_SURFACE,
        title='Paper',
        description='Choose a common book colour, white, a sample, the page median or fine texture.',
    )
    book_colour: OptionalHexColour = Field(
        default='',
        title='Book paper',
        description='Leave empty to measure the common RGB colour across the book.',
    )
    colour: HexColour = Field(
        default=WARM_WHITE_PAPER_RGB,
        title='Paper colour',
        description='Target paper in sample mode.',
    )
    span: int = Field(
        default=31,
        ge=1,
        title='Largest dark stroke, px',
        description='Closing window in original pixels. Set wider than printed strokes and narrower than the shadow.',
    )
    clear_margins: bool = Field(
        default=False,
        title='Clear margins',
        description='Replace the space outside the text frame with the chosen paper. Picture zones stay protected.',
    )


def _excluded(protected: Samples, frame: Rect | None, scale: float) -> Samples:
    """Exclude artificial margins from the estimate of the original paper colour.

    :param protected: Illustration exclusions.
    :type protected: Samples
    :param frame: Reserved text area in full-resolution pixels.
    :type frame: Rect | None
    :param scale: Preview scale.
    :type scale: float
    :returns: Sampling exclusions independent of the final artwork mask.
    :rtype: Samples
    """
    if frame is None:
        return protected

    area = frame.scaled(scale)
    excluded = np.ones_like(protected)
    rows = slice(max(0, round(area.top)), max(0, round(area.top + area.height)))
    columns = slice(max(0, round(area.left)), max(0, round(area.left + area.width)))
    excluded[rows, columns] = protected[rows, columns]

    return excluded


def restore(image: Samples, protected: Samples, params: PaperParams, scale: float) -> tuple[Samples, Samples, str]:
    """Estimate unprinted paper and separate illumination from reflectance.

    :param image: BGR input scan.
    :type image: Samples
    :param protected: Mask of artwork.
    :type protected: Samples
    :param params: Paper and closing settings.
    :type params: PaperParams
    :param scale: Preview scale.
    :type scale: float
    :returns: Restored page, BGR paper value and RGB sample.
    :rtype: tuple[Samples,Samples,str]
    """
    span = odd_size(params.span * scale)
    # A rectangular morphological closing bridges dark strokes without blurring their edges.
    # Dividing by the closing removes multiplicative light falloff, including a gutter shadow.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (span, span))
    background = cv2.morphologyEx(image, cv2.MORPH_CLOSE, kernel)

    tone = np.full(COLOR_PLANES, WHITE, dtype=np.uint8)
    sample = ''

    if params.surface in PaperSurface.measured() and not protected.all():
        tone = np.median(background[protected == 0], axis=0).astype(np.uint8)
        sample = '#' + tone[::-1].tobytes().hex()

    if params.surface is PaperSurface.BOOK and params.book_colour:
        tone = np.frombuffer(bytes.fromhex(params.book_colour[1:]), dtype=np.uint8)[::-1]
    if params.surface is PaperSurface.SAMPLE:
        tone = np.frombuffer(bytes.fromhex(params.colour[1:]), dtype=np.uint8)[::-1]
    if params.surface is PaperSurface.TEXTURE:
        # Low-pass only the illumination estimate to keep the paper's high frequencies.
        background = cv2.blur(background, (span, span))

    result = np.empty_like(image)
    for channel, value in enumerate(tone):
        result[..., channel] = cv2.divide(
            image[..., channel], np.maximum(background[..., channel], 1), scale=float(value)
        )

    return result, tone, sample


class Paper(ModelProcessor):
    """Preserve ordered artwork exclusions through the paper correction."""

    book_step = PaperBook(PAPER_KEY)
    params_model = PaperParams
    spec = ProcessorSpec(
        key=PAPER_KEY,
        version='2',
        book_fields=(PaperParam.BOOK_COLOUR.value,),
        title='Paper and illumination',
        stage=Stage.BACKGROUND,
        scope=ProcessorScope.PAGE,
        summary='Remove shadows and choose a uniform paper tone',
        parameters=PaperParams.model_json_schema(),
        editor=EditorKind.REGIONS,
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Normalise local illumination with an editable protection mask.

        :param step_input: Source page and optional protected regions.
        :type step_input: StepInput
        :returns: Restored page.
        :rtype: StepResult
        :raises ConflictError: If the input is missing.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))

        params = PaperParams.model_validate(step_input.params)
        image = read_samples(step_input.image)
        if image.ndim != COLOR_PLANES:
            image = np.asarray(cv2.cvtColor(image, cv2.COLOR_GRAY2BGR), dtype=np.uint8)

        facts = step_input.input_data
        stored = facts.get(VersionData.PICTURE_REGIONS)
        found = Regions.from_data(stored) if isinstance(stored, dict) else Regions()
        extra = (
            step_input.edit.geometry.zones if step_input.edit and isinstance(step_input.edit.geometry, Regions) else ()
        )
        regions = Regions(zones=found.zones + extra)
        protected = PictureZones.paint(image.shape, regions.scaled(step_input.scale))

        frame = content_frame_of(facts)
        page, tone, sample = restore(image, _excluded(protected, frame, step_input.scale), params, step_input.scale)

        if params.clear_margins and frame:
            area = frame.scaled(step_input.scale)
            page[: round(area.top)] = tone
            page[round(area.top + area.height) :] = tone
            page[:, : round(area.left)] = tone
            page[:, round(area.left + area.width) :] = tone

        cv2.copyTo(image, protected, page)

        data = image_data(page, facts, ColorMode.COLOR) | source_size_data(image, step_input.scale)
        if sample:
            data[VersionData.PAPER_SAMPLE] = sample
        if frame:
            data[VersionData.CONTENT_FRAME] = frame.to_data()
        data[VersionData.ZONES] = found.to_data()[Regions.ZONES_KEY]
        data[VersionData.PICTURE_REGIONS] = regions.to_data()
        if VersionData.BLOCKS in facts:
            data[VersionData.BLOCKS] = facts[VersionData.BLOCKS]

        target = step_input.workdir / 'paper.png'
        write_png(page, target, facts=data)

        return StepResult(outputs=[StepOutput(image=target, color_mode=ColorMode.COLOR, data=data)])
