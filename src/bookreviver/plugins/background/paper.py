"""Restore a uniform paper tone by morphological flat-field correction."""

from typing import TYPE_CHECKING, Annotated, Final, override

import cv2
import numpy as np
from pydantic import Field

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Regions
from bookreviver.domain.images import ColorMode
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, StageRule
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_settings import PaperParam, PaperSurface
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.corrections import Corrections
from bookreviver.plugins.background.paper_book import DEFAULT_SURFACE, PaperBook
from bookreviver.plugins.kit.base import HexColour, ModelProcessor, OptionalHexColour, Params, labelled
from bookreviver.plugins.kit.cv_image import (
    COLOR_PLANES,
    NO_IMAGE,
    WHITE,
    content_frame_of,
    frame_slices,
    image_data,
    odd_size,
    read_samples,
    scan_area,
    source_size_data,
    write_png,
)
from bookreviver.plugins.kit.illumination import paper_field
from bookreviver.plugins.kit.print_areas import print_areas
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
    :ivar edge_ink: Whether a stroke touching the edge of a tight crop stays ink, the closing reading only the samples
                    of the scan instead of padding past its edge.
    :ivar clear_margins: Whether the space outside the frame of the text is painted with the paper.
    :ivar keep_margin_text: Whether the text blocks of the Layout outside the frame, such as headers, footnotes and page
                            numbers, keep their print when the margins are cleared.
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
    edge_ink: bool = Field(
        default=False,
        title='Preserve strokes touching the scan edge',
        description='For tight crops, choose a window radius wider than the edge stroke. '
        'Leave off for dark gutter shadows.',
    )
    clear_margins: bool = Field(
        default=False,
        title='Clear margins',
        description='Replace the space outside the text frame with the chosen paper. Picture zones stay protected.',
    )
    keep_margin_text: bool = Field(
        default=True,
        title='Keep printed blocks in cleared margins',
        description='Retain Layout text including headers, footnotes and page numbers outside the main frame. '
        'Turn off to remove everything except protected artwork from the margins.',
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
    excluded = np.ones_like(protected)
    inside = frame_slices(frame.scaled(scale), protected.shape)
    excluded[inside] = protected[inside]
    return excluded


def _texture_field(background: Samples, span: int, protected: Samples | None) -> Samples:
    """Normalise the box filter by observed paper area only.

    :param background: Illumination estimate.
    :type background: Samples
    :param span: Width of the low-pass kernel.
    :type span: int
    :param protected: Protected artwork, or None on text-only pages.
    :type protected: Samples | None
    :returns: Smoothed illumination, with neutral white over unsupported pixels.
    :rtype: Samples
    """
    height, width = background.shape[:2]
    size = min(span, 2 * width - 1), min(span, 2 * height - 1)

    if protected is None:
        return np.asarray(cv2.blur(background, size), dtype=np.uint8)

    # Normalised convolution keeps the DC response equal to one at any
    # mask boundary. Accumulate exact integer sums before the final division.
    valid = np.asarray(protected == 0, dtype=np.uint8)
    count = cv2.boxFilter(valid, cv2.CV_64F, size, normalize=False)

    result = np.empty_like(background)
    for channel in range(COLOR_PLANES):
        sums = cv2.boxFilter(background[..., channel] * valid, cv2.CV_64F, size, normalize=False)
        result[..., channel] = cv2.divide(sums, count, dtype=cv2.CV_8U)

    result[count == 0] = WHITE
    return result


def _paper_median(background: Samples, excluded: Samples) -> Samples:
    """Find both middle order statistics of each channel without copying all paper pixels.

    :param background: Estimated BGR paper field.
    :type background: Samples
    :param excluded: Nonzero outside the measurable area. At least one pixel must be measurable.
    :type excluded: Samples
    :returns: Component medians rounded down as for conversion to uint8.
    :rtype: Samples
    """
    # calcHist returns float32. Keep even a constant-colour bin inside
    # its consecutive-integer range, then accumulate the strips in int64.
    max_exact = 1 << (np.finfo(np.float32).nmant + 1)
    rows = max(1, max_exact // background.shape[1])
    levels = WHITE + 1
    counts = np.zeros((COLOR_PLANES, levels), dtype=np.int64)

    for top in range(0, len(background), rows):
        strip = background[top : top + rows]
        mask = np.asarray(excluded[top : top + rows] == 0, dtype=np.uint8)
        for channel in range(COLOR_PLANES):
            histogram = cv2.calcHist([strip], [channel], mask, [levels], [0, levels])
            counts[channel] += histogram.ravel().astype(np.int64)

    cumulative = counts.cumsum(axis=1)
    size = int(cumulative[0, -1])
    middle = [(size - 1) // 2, size // 2]

    return np.array([np.searchsorted(c, middle, side='right').sum() // 2 for c in cumulative], dtype=np.uint8)


def restore(
    image: Samples, protected: Samples, params: PaperParams, scale: float, *, excluded: Samples | None = None
) -> tuple[Samples, Samples, str]:
    """Estimate unprinted paper and separate illumination from reflectance.

    :param image: BGR input scan.
    :type image: Samples
    :param protected: Mask of artwork.
    :type protected: Samples
    :param params: Paper and closing settings.
    :type params: PaperParams
    :param scale: Preview scale.
    :type scale: float
    :param excluded: Additional frame exclusion for the page median only.
    :type excluded: Samples | None
    :returns: Restored page, BGR paper value and RGB sample.
    :rtype: tuple[Samples,Samples,str]
    """
    span = odd_size(params.span * scale)
    artwork = protected if protected.any() else None
    background = paper_field(image, span, edge_ink=params.edge_ink, protected=artwork)
    samples = protected if excluded is None else excluded
    tone = np.full(COLOR_PLANES, WHITE, dtype=np.uint8)
    sample = ''

    if params.surface in PaperSurface.measured() and not samples.all():
        tone = _paper_median(background, samples)
        sample = '#' + tone[::-1].tobytes().hex()

    if params.surface is PaperSurface.BOOK and params.book_colour:
        tone = np.frombuffer(bytes.fromhex(params.book_colour[1:]), dtype=np.uint8)[::-1]
    if params.surface is PaperSurface.SAMPLE:
        tone = np.frombuffer(bytes.fromhex(params.colour[1:]), dtype=np.uint8)[::-1]

    if params.surface is PaperSurface.TEXTURE:
        # Low-pass only the illumination estimate to keep the paper's high frequencies.
        background = _texture_field(background, span, artwork)
    result = np.empty_like(image)
    for channel, value in enumerate(tone):
        result[..., channel] = cv2.divide(
            image[..., channel], np.maximum(background[..., channel], 1), scale=float(value)
        )

    return result, tone, sample


def _restore_sheet(
    image: Samples, corrections: Corrections, params: PaperParams, step_input: StepInput, frame: Rect | None
) -> tuple[Samples, str]:
    """Restore the measured scan, fill unused text space and retain protected artwork.

    :param image: Placed page.
    :type image: Samples
    :param corrections: Artwork and brush masks of the page.
    :type corrections: Corrections
    :param params: Target surface and margin policy.
    :type params: PaperParams
    :param step_input: Placement metadata and scale.
    :type step_input: StepInput
    :param frame: Common work area in full pixels.
    :type frame: Rect | None
    :returns: Restored sheet and measured colour.
    :rtype: tuple[Samples, str]
    """
    protected = corrections.excluded
    facts = step_input.input_data

    # Restrict both passes of morphological closing and the texture
    # filter to observed pixels. A white margin is not an observation of
    # illumination, even when it lies inside the common text frame.
    scan = scan_area(facts, image.shape, step_input.scale)
    excluded = _excluded(protected, frame, step_input.scale)
    clearing = params.clear_margins and frame is not None

    # Apply the same domain to both extrema of the closing and to normalised
    # texture convolution. Otherwise a discarded gutter can erase an edge stroke
    # before the margin is painted. Retained headers need illumination correction
    # but must stay out of the book colour sample.
    domain_mask = excluded if clearing else protected
    if clearing and params.keep_margin_text:
        areas = print_areas(blocks=facts.get(VersionData.BLOCKS), shape=image.shape, scale=step_input.scale)
        if areas:
            domain_mask = excluded.copy()
            for area in areas.values():
                domain_mask[area] = protected[area]

    layer, tone, sample = restore(image[scan], domain_mask[scan], params, step_input.scale, excluded=excluded[scan])

    page = layer
    if VersionData.SCAN_FRAME in facts:
        page = image.copy()
        if frame:
            page[frame_slices(frame.scaled(step_input.scale), image.shape)] = tone
        page[scan] = layer

    if clearing:
        np.copyto(page, tone, where=domain_mask[..., None].astype(np.bool_))

    cv2.copyTo(image, protected, page)
    if corrections.cleared is not None:
        np.copyto(page, tone, where=corrections.cleared[..., None].astype(np.bool_))

    return page, sample


class Paper(ModelProcessor):
    """Preserve ordered artwork exclusions through the paper correction."""

    book_step = PaperBook(PAPER_KEY)
    params_model = PaperParams
    spec = ProcessorSpec(
        key=PAPER_KEY,
        version='9',
        paper_tools=True,
        book_fields=(PaperParam.BOOK_COLOUR.value,),
        title='Paper and illumination',
        stage=Stage.BACKGROUND,
        scope=ProcessorScope.PAGE,
        summary='Remove shadows and choose a uniform paper tone',
        parameters=PaperParams.model_json_schema(),
        editor=EditorKind.REGIONS,
        after_stages=(
            StageRule(
                stage=Stage.LAYOUT,
                reason='Paper and illumination leaves the pictures Layout found as they are, and without Layout evens '
                'them like paper. It also keeps the print of the blocks in cleared margins.',
            ),
        ),
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Normalise local illumination with an editable protection mask.

        :param step_input: Source page and optional protected regions.
        :type step_input: StepInput
        :returns: Restored page.
        :rtype: StepResult
        :raises ConflictError: If the input is missing or a stroke of the paper tools no longer fits the page.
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
        corrections = Corrections.of(image, found, step_input)

        frame = content_frame_of(facts)
        page, sample = _restore_sheet(image, corrections, params, step_input, frame)
        data = image_data(page, facts, ColorMode.COLOR) | source_size_data(image, step_input.scale)

        if VersionData.SCAN_FRAME in facts:
            data[VersionData.SCAN_FRAME] = facts[VersionData.SCAN_FRAME]
        if sample:
            data[VersionData.PAPER_SAMPLE] = sample
        if frame:
            data[VersionData.CONTENT_FRAME] = frame.to_data()

        data[VersionData.ZONES] = found.to_data()[Regions.ZONES_KEY]
        data[VersionData.PICTURE_REGIONS] = corrections.regions.to_data()
        if VersionData.BLOCKS in facts:
            data[VersionData.BLOCKS] = facts[VersionData.BLOCKS]

        target = step_input.workdir / 'paper.png'
        write_png(page, target, facts=data)

        return StepResult(outputs=[StepOutput(image=target, color_mode=ColorMode.COLOR, data=data)])
