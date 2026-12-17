"""Making a page black and white, or bringing its light level, by a method chosen in the form of the step.

``cleanup.binarize`` is the first step of the Cleanup stage. It reads the page the Geometry stage left and writes a page
of the ``mode`` the user chose:

- ``bw``: every pixel is ink or paper;
- ``gray`` and ``color``: the page keeps its tones and its light is levelled, so the paper is white wherever the scan
  was lit unevenly;
- ``mixed``: the text is ink or paper and the pictures keep their tones, as ScanTailor does. The pictures are found by
  their tones, and a ``regions`` edit adds a zone the search missed or removes one it took for a picture.

The threshold of a method that works from the neighbourhood of a pixel (Sauvola, Wolf, ISauvola, Su, Gatos, NICK,
Bradley) is worked out by the Doxa library, ``doxapy``, and OpenCV supplies the masked Otsu threshold.
The parameters a method
has are those of the form: ``window`` and ``k``. A JSON Schema ``oneOf`` over ``method`` shows a form only the fields
of the method chosen, and the parameters are checked by the model of that method.

``thickness`` moves the line between ink and paper to either side, so the strokes come out thinner or thicker, and
``smooth`` rounds the staircase of the edge. Both are done on the ink the method found: the ink is blurred by a
fraction of a pixel and cut at a level, which is what a shifted threshold does to a stroke, whatever the method is.
``output_dpi`` makes a black and white page at a higher resolution than the scan, which cuts the thin serifs of an old
type at their true place and not on the grid of the scan. The scan is enlarged first and the threshold is worked out on
the enlarged page, with the window enlarged in step. A page whose resolution is not known is not enlarged, and neither
is a preview, which is made to be fast.
"""

from functools import cached_property, lru_cache
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Final, Literal, Self, override

import cv2
import doxapy
import numpy as np
from attrs import asdict
from PIL import Image
from pydantic import ConfigDict, Field, RootModel, Tag, field_validator, model_validator

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Regions
from bookreviver.domain.images import ColorMode
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import PageSize, VersionData
from bookreviver.plugins.cleanup.density import ThreeDyes, ink_weights, separate_ink
from bookreviver.plugins.cleanup.output_raster import OutputRaster
from bookreviver.plugins.cleanup.sbb import predict
from bookreviver.plugins.kit.base import (
    METHOD_KEY,
    METHOD_TITLE,
    HexColour,
    ModelProcessor,
    Params,
    labelled,
    method_discriminator,
)
from bookreviver.plugins.kit.cv_image import (
    BLACK,
    COLOR_PLANES,
    NO_IMAGE,
    WHITE,
    content_frame_of,
    image_data,
    read_samples,
    settle_review,
    source_size_data,
    write_png,
)
from bookreviver.plugins.kit.heron import detect, picture_zones
from bookreviver.plugins.kit.illumination import paper_field
from bookreviver.plugins.kit.pictures import PictureZones, fitted_light, level_light
from bookreviver.ports.processing import FULL_SCALE, StepOutput, StepResult

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.domain.geometry import Zone
    from bookreviver.plugins.cleanup.output_raster import PictureGrid
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.plugins.kit.pictures import Planes
    from bookreviver.ports.processing import StepInput

BINARIZED_IMAGE_NAME: str = 'binarized.png'
# What the thickness slider spans, each way, and how far the level the blurred ink is cut at moves across it
THICKNESS_LIMIT: int = 50
THICKNESS_REACH: float = 0.8
# The level the blurred ink is cut at when the strokes are left as they are
NEUTRAL_CUT: float = 0.5
# The blur in pixels of the scan that rounds the edge, and the one that only moves it, which is gentler so a thin
# stroke survives
SMOOTH_SIGMA_PX: float = 1.0
SHIFT_SIGMA_PX: float = 0.7
# The least window of a method and the factor beyond which a page is not enlarged, which a mistaken resolution could ask
MIN_WINDOW_PX: int = 3
MAX_WINDOW_PX: int = 301
MAX_ENLARGEMENT: float = 4.0
# The factor of a page made at the size of its scan
NO_ENLARGEMENT: float = 1.0
# Zero keeps the resolution of the scan, and no scan is made below the least resolution
KEEP_RESOLUTION: int = 0
MIN_OUTPUT_DPI: int = 72
MAX_OUTPUT_DPI: int = 1_200
# How much of the fitted stain is taken out of the density of the page: zero turns the separation off, one removes the
# whole fitted stain, and the limit takes out twice as much for a stain the sample was taken too light for
KEEP_STAINS: float = 0.0
FITTED_STAIN: float = 1.0
STAIN_STRENGTH_LIMIT: float = 2.0
# The ink of most old books is black, and the stain is the rust brown of foxing on a page whose paper is levelled to
# white
BLACK_INK_RGB: Final[str] = '#000000'
FOXING_STAIN_RGB: Final[str] = '#BB5D38'
# The names the parameters of the form have, and the words of the form that several methods share
WINDOW_PARAM: Final[str] = 'window'
K_PARAM: Final[str] = 'k'
METHOD_DESCRIPTION: Final[str] = 'How the ink is parted from the paper'
K_TITLE: Final[str] = 'Coefficient k'
DUMP_MODE: Final[str] = 'json'
DEFAULT_METHOD: Final[BinarizationMethod] = BinarizationMethod.SAUVOLA

# The algorithm of Doxa that each method offered by the step is
ALGORITHMS: Final[dict[BinarizationMethod, doxapy.Binarization.Algorithms]] = {
    BinarizationMethod.SAUVOLA: doxapy.Binarization.Algorithms.SAUVOLA,
    BinarizationMethod.WOLF: doxapy.Binarization.Algorithms.WOLF,
    BinarizationMethod.ISAUVOLA: doxapy.Binarization.Algorithms.ISAUVOLA,
    BinarizationMethod.SU: doxapy.Binarization.Algorithms.SU,
    BinarizationMethod.GATOS: doxapy.Binarization.Algorithms.GATOS,
    BinarizationMethod.NICK: doxapy.Binarization.Algorithms.NICK,
    BinarizationMethod.BRADLEY: doxapy.Binarization.Algorithms.BRADLEY,
}


def _method(method: BinarizationMethod) -> Any:
    """Declare the field that names the method of an option of the form, which is set by choosing the option.

    :param method: The method of the option.
    :type method: BinarizationMethod
    :returns: The field, with the method as its only value.
    :rtype: Any
    """
    return Field(default=method, title=METHOD_TITLE, description=METHOD_DESCRIPTION)


@lru_cache
def _three_dyes(ink: str, first: str, second: str, paper: str) -> ThreeDyes:
    """Reuse the same read-only projection matrices across validation and book pages.

    :param paper: Colour of the substrate.
    :type paper: str
    :param ink: Ink sample.
    :type ink: str
    :param first: First stain.
    :type first: str
    :param second: Second stain.
    :type second: str
    :returns: Calibrated projections.
    :rtype: ThreeDyes
    """
    return ThreeDyes(ink, first, second, paper)


class CommonParams(Params):
    """What every method shares: what the page becomes, and how its strokes and its resolution come out.

    :ivar mode: What the page is made into.
    :ivar stain_strength: Amount of estimated stain removed from the optical density.
    :ivar paper_rgb: Unprinted substrate at the sampling location.
    :ivar two_stains: Separate a second absorber.
    :ivar second_stain_rgb: Colour of the second isolated stain.
    :ivar ink_rgb: Colour of a clean stroke on the sampled paper.
    :ivar stain_rgb: Reference colour of the stain on the sampled paper.
    :ivar original_pictures: Keep the original colour and brightness within mixed picture zones.
    :ivar thickness: How much thinner (below zero) or thicker (above zero) the strokes come out.
    :ivar smooth: Whether the staircase of the edges is rounded.
    :ivar output_dpi: Resolution in dots per inch of a black and white page, or zero to keep the one of the scan.
    """

    mode: Annotated[OutputMode, labelled(OutputMode)] = Field(
        default=OutputMode.BW, title='Output', description='What the page is made into'
    )
    illumination_span: int = Field(
        default=0,
        ge=0,
        title='Correct shadows before thresholding, px',
        description='Zero keeps the current tone method. Set wider than the largest stroke to remove gutter shading.',
    )
    edge_ink: bool = Field(
        default=False,
        title='Preserve strokes touching the scan edge',
        description='For tight crops, choose a window radius wider than the edge stroke. '
        'Leave off for dark gutter shadows. Requires a positive shadow correction window.',
    )
    stain_strength: float = Field(
        default=KEEP_STAINS,
        ge=KEEP_STAINS,
        le=STAIN_STRENGTH_LIMIT,
        title='Suppress colour stains',
        description=(
            f'For BW and mixed output. Set to {FITTED_STAIN:g} to remove the fitted stain or {KEEP_STAINS:g} to '
            'disable separation.'
        ),
    )
    paper_rgb: str = Field(
        default='#FFFFFF',
        pattern=r'^#[0-9a-fA-F]{6}$',
        json_schema_extra={'format': 'color'},
        title='Paper beside the colour samples',
        description='Sample blank paper under the same light as ink and stains. Keep white for corrected samples.',
    )
    ink_rgb: HexColour = Field(
        default=BLACK_INK_RGB,
        title='Ink colour',
        description='Sample a clean stroke on the sampled paper. Keep black for neutral ink.',
    )
    stain_rgb: HexColour = Field(
        default=FOXING_STAIN_RGB,
        title='Stain colour',
        description='Sample a stain on the sampled paper. Choose a different hue from the ink.',
    )
    two_stains: bool = Field(
        default=False,
        title='Separate two stain colours',
        description='Use three independent reference colours. Suppress colour stains controls both stains.',
    )
    second_stain_rgb: str = Field(
        default='#3F7FDF',
        pattern=r'^#[0-9a-fA-F]{6}$',
        json_schema_extra={'format': 'color'},
        title='Second stain colour',
        description='Sample the second stain on the sampled paper, away from the ink and the first stain.',
    )
    use_layout_pictures: bool = Field(
        default=True,
        title='Use picture zones from Layout and Background',
        description='In Mixed mode use the existing Layout selection, including empty selections. '
        'Turn off to detect pictures again. Local edits always apply last.',
    )
    heron_pictures: bool = Field(
        default=False,
        title='Detect pictures with Docling Heron',
        description='Use the local layout model in Mixed mode before thresholding. Downloads once.',
    )
    picture_contours: bool = Field(
        default=False,
        title='Trace picture contours',
        description='In mixed output, follow the outer border of each detected illustration instead of its rectangle.',
    )
    original_pictures: bool = Field(
        default=False,
        title='Keep original picture colours',
        description='In mixed output, copy the picture pixels without paper or stain correction.',
    )
    thickness: int = Field(
        default=0,
        ge=-THICKNESS_LIMIT,
        le=THICKNESS_LIMIT,
        title='Stroke thickness',
        description='Thinner strokes below zero, thicker above',
    )
    smooth: bool = Field(default=False, title='Smooth edges', description='Round the staircase of the edges of letters')
    output_dpi: int = Field(
        default=KEEP_RESOLUTION,
        ge=KEEP_RESOLUTION,
        le=MAX_OUTPUT_DPI,
        title='Output resolution, dpi',
        description=f'Resolution of a black and white page, {KEEP_RESOLUTION} keeps the one of the scan',
    )

    @model_validator(mode='after')
    def check_colours(self) -> Self:
        """Reject inseparable samples before running a batch.

        :returns: The validated parameters.
        :rtype: Self
        :raises ValueError: If the colour basis is rank deficient.
        """
        if self.two_stains:
            _three_dyes(self.ink_rgb, self.stain_rgb, self.second_stain_rgb, self.paper_rgb)
        else:
            ink_weights(sample=self.stain_rgb, ink_rgb=self.ink_rgb, paper=self.paper_rgb)
        return self

    @field_validator('output_dpi')
    @classmethod
    def _is_a_resolution(cls, value: int) -> int:
        """Check that the resolution is zero or one a scan can have.

        :param value: The resolution asked for.
        :type value: int
        :returns: The resolution.
        :rtype: int
        :raises ValueError: If it is above zero and below the least resolution.
        """
        if KEEP_RESOLUTION < value < MIN_OUTPUT_DPI:
            err_msg = f'The resolution is {KEEP_RESOLUTION} or at least {MIN_OUTPUT_DPI} dpi, not {value}.'
            raise ValueError(err_msg)
        return value


class WindowParams(CommonParams):
    """A method that works from the neighbourhood of a pixel.

    :ivar window: Side of the neighbourhood in pixels of the scan.
    """

    window: int = Field(
        default=41,
        ge=MIN_WINDOW_PX,
        le=MAX_WINDOW_PX,
        title='Window, px',
        description='Side of the neighbourhood the threshold is worked out in, in pixels of the scan',
    )


class SensitiveParams(WindowParams):
    """A method of the neighbourhood that has the weight of the deviation of the tones as its coefficient.

    :ivar k: The coefficient.
    """

    k: float = Field(
        default=0.2,
        ge=-1,
        le=1,
        title=K_TITLE,
        description='How far under the mean of the neighbourhood the threshold lies, more for a larger value',
    )


class OtsuParams(CommonParams):
    """Otsu, one threshold for the page."""

    model_config = ConfigDict(title='Otsu')

    text_threshold: bool = Field(
        default=True,
        title='Measure Otsu threshold on text',
        description='Exclude margins and protected pictures from the histogram. The full page is still rendered.',
    )
    method: Literal[BinarizationMethod.OTSU] = _method(BinarizationMethod.OTSU)


class SauvolaParams(SensitiveParams):
    """Sauvola, a threshold for each neighbourhood."""

    model_config = ConfigDict(title='Sauvola')

    method: Literal[BinarizationMethod.SAUVOLA] = _method(BinarizationMethod.SAUVOLA)


class WolfParams(SensitiveParams):
    """Wolf, Sauvola with the contrast of the whole page."""

    model_config = ConfigDict(title='Wolf')

    method: Literal[BinarizationMethod.WOLF] = _method(BinarizationMethod.WOLF)


class ISauvolaParams(SensitiveParams):
    """ISauvola, Sauvola for a stained page."""

    model_config = ConfigDict(title='ISauvola')

    method: Literal[BinarizationMethod.ISAUVOLA] = _method(BinarizationMethod.ISAUVOLA)


class GatosParams(SensitiveParams):
    """Gatos, a surface of the background under the ink."""

    model_config = ConfigDict(title='Gatos')

    method: Literal[BinarizationMethod.GATOS] = _method(BinarizationMethod.GATOS)


class NickParams(SensitiveParams):
    """NICK, for pages of pale ink, whose coefficient is below zero."""

    model_config = ConfigDict(title='NICK')

    method: Literal[BinarizationMethod.NICK] = _method(BinarizationMethod.NICK)
    k: float = Field(
        default=-0.2,
        ge=-1,
        le=1,
        title=K_TITLE,
        description='How far under the mean of the neighbourhood the threshold lies, more below zero',
    )


class SuParams(WindowParams):
    """Su, which follows the edges of the strokes."""

    model_config = ConfigDict(title='Su')

    method: Literal[BinarizationMethod.SU] = _method(BinarizationMethod.SU)


class BradleyParams(WindowParams):
    """Bradley, the mean of the neighbourhood."""

    model_config = ConfigDict(title='Bradley')

    method: Literal[BinarizationMethod.BRADLEY] = _method(BinarizationMethod.BRADLEY)


class NeuralParams(CommonParams):
    """SBB ink probabilities on overlapping colour patches."""

    model_config = ConfigDict(title='SBB neural network')
    method: Literal[BinarizationMethod.NEURAL] = _method(BinarizationMethod.NEURAL)
    probability: float = Field(
        default=0.5,
        gt=0,
        lt=1,
        title='Minimum ink probability',
        description='Equal odds at 0.5. Lower to retain faint strokes. The model downloads once and runs locally.',
    )


BinarizeChoice = Annotated[
    Annotated[OtsuParams, Tag(BinarizationMethod.OTSU)]
    | Annotated[SauvolaParams, Tag(BinarizationMethod.SAUVOLA)]
    | Annotated[WolfParams, Tag(BinarizationMethod.WOLF)]
    | Annotated[ISauvolaParams, Tag(BinarizationMethod.ISAUVOLA)]
    | Annotated[SuParams, Tag(BinarizationMethod.SU)]
    | Annotated[GatosParams, Tag(BinarizationMethod.GATOS)]
    | Annotated[NickParams, Tag(BinarizationMethod.NICK)]
    | Annotated[BradleyParams, Tag(BinarizationMethod.BRADLEY)]
    | Annotated[NeuralParams, Tag(BinarizationMethod.NEURAL)],
    method_discriminator(DEFAULT_METHOD),
]


class BinarizeParams(RootModel[BinarizeChoice]):
    """The method of the binarization and its parameters, Sauvola when none is named."""


class InkMask:
    """Finds the ink of a gray page by a method of Doxa, and moves and rounds its edge."""

    NEIGHBOURHOOD_KEYS: ClassVar[frozenset[str]] = frozenset({WINDOW_PARAM, K_PARAM})

    def __init__(self, gray: Samples, params: CommonParams, *, window_factor: float, sigma_factor: float) -> None:
        """Take the page and what the user asked of its ink.

        :param gray: Single-plane samples of the page.
        :type gray: Samples
        :param params: The parameters of the method that was chosen.
        :type params: CommonParams
        :param window_factor: Size of the page over the size of the scan, by which the window is multiplied.
        :type window_factor: float
        :param sigma_factor: Size of the page over the size of the scan, at least 1, by which the blur is multiplied.
        :type sigma_factor: float
        """
        self._gray = np.ascontiguousarray(gray)
        self._params = params
        self._window_factor = window_factor
        self._sigma_factor = sigma_factor

    def find(self) -> NDArray[np.bool_]:
        """Find the ink.

        :returns: True where the pixel is ink.
        :rtype: NDArray[np.bool_]
        """
        method = BinarizationMethod(self._params.model_dump(mode=DUMP_MODE)[METHOD_KEY])
        options = self._params.model_dump(mode=DUMP_MODE, include=set(self.NEIGHBOURHOOD_KEYS))
        if WINDOW_PARAM in options:
            options[WINDOW_PARAM] = max(MIN_WINDOW_PX, round(options[WINDOW_PARAM] * self._window_factor))
        binarization = doxapy.Binarization(ALGORITHMS[method])
        binarization.initialize(self._gray)
        binary = np.empty_like(self._gray)
        binarization.to_binary(binary, options)
        return self.finish(binary == BLACK)

    def otsu(self, selection: Samples | None) -> tuple[float, NDArray[np.bool_]]:
        """Calculate a single threshold from the selected histogram and apply it across the page.

        :param selection: Nonzero pixels vote in the histogram, or None for the whole scan.
        :type selection: Samples | None
        :returns: The actual threshold and the edge-treated text.
        :rtype: tuple[float, NDArray[np.bool_]]
        """
        # Otsu maximises between-class variance. A large dark illustration can otherwise
        # form that second class by itself and leave faint strokes in the paper class.
        flags = cv2.THRESH_BINARY | cv2.THRESH_OTSU
        if selection is None or not selection.any():
            threshold, binary = cv2.threshold(self._gray, BLACK, WHITE, flags)
            ink = binary == BLACK
        else:
            threshold, _ = cv2.thresholdWithMask(self._gray, np.empty_like(self._gray), selection, BLACK, WHITE, flags)
            # The frame limits measurement only. Keep marginalia outside it.
            ink = self._gray <= threshold
        return float(threshold), self.finish(np.asarray(ink, dtype=np.bool_))

    def finish(self, ink: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """Apply the same requested edge treatment to all classifiers.

        :param ink: Predicted ink mask.
        :type ink: NDArray[np.bool_]
        :returns: Ink after optional edge shifts and smoothing.
        :rtype: NDArray[np.bool_]
        """
        if self._params.thickness == 0 and not self._params.smooth:
            return ink
        sigma = (SMOOTH_SIGMA_PX if self._params.smooth else SHIFT_SIGMA_PX) * self._sigma_factor
        soft = cv2.GaussianBlur(ink.astype(np.float32), (0, 0), sigma)
        cut = NEUTRAL_CUT - NEUTRAL_CUT * THICKNESS_REACH * self._params.thickness / THICKNESS_LIMIT
        return np.asarray(soft > cut, dtype=np.bool_)


class ScanTones:
    """Share the paper estimate within one page and keep a separate, unmodified source for illustrations."""

    def __init__(self, raster: OutputRaster, params: CommonParams) -> None:
        """Keep the input at output resolution.

        :param raster: Enlarged scan and its placement.
        :type raster: OutputRaster
        :param params: Choices for stain removal and pictures.
        :type params: CommonParams
        """
        # Never overwrite the colour original. Mixed mode and Heron still need the source
        # artwork even when the classifier reads corrected reflectance.
        self.raster = raster
        self.page = raster.page
        self.area = raster.area
        self.params = params
        self.threshold: float | None = None
        self.picture_grid: PictureGrid | None = None

    @cached_property
    def background(self) -> Samples | Planes:
        """Shared illumination for the density model and the colour illustration layer.

        :returns: Estimated paper colour in scanner units.
        :rtype: Samples | Planes
        """
        image = self.page[self.area]
        if self.params.illumination_span:
            return paper_field(image, self.params.illumination_span * self.raster.ratio, edge_ink=self.params.edge_ink)
        return fitted_light(image)

    @cached_property
    def corrected(self) -> Samples:
        """Page after optional morphological flat-field correction.

        :returns: Corrected page or the original.
        :rtype: Samples
        """
        if not self.params.illumination_span:
            return self.page
        values = cv2.divide(self.page[self.area], np.maximum(self.background, 1), scale=WHITE)
        return self.sheet(np.asarray(values, dtype=np.uint8))

    @cached_property
    def gray(self) -> Samples:
        """Grayscale input for thresholding without stain separation.

        :returns: Single channel image.
        :rtype: Samples
        """
        page = self.corrected
        if page.ndim == COLOR_PLANES:
            return np.asarray(cv2.cvtColor(page, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
        return page

    def sheet(self, layer: Samples) -> Samples:
        """Put a corrected scan back on the common white sheet.

        :param layer: Single or multiple corrected channels.
        :type layer: Samples
        :returns: The layer with the original sheet dimensions.
        :rtype: Samples
        """
        if layer.shape[:2] == self.page.shape[:2]:
            return layer
        result = np.full((*self.page.shape[:2], *layer.shape[2:]), WHITE, dtype=np.uint8)
        result[self.area] = layer
        return result

    @cached_property
    def balanced_gray(self) -> Samples:
        """Flat-field corrected gray scan in sheet coordinates.

        :returns: White background with corrected gray samples.
        :rtype: Samples
        """
        return self.gray if self.params.illumination_span else self.sheet(level_light(self.gray[self.area]))

    @cached_property
    def balanced(self) -> Samples:
        """Compute the full colour correction at most once and only when needed.

        :returns: Paper-normalised samples.
        :rtype: Samples
        """
        if self.params.illumination_span:
            return self.corrected
        return self.sheet(level_light(image=self.page[self.area], background=self.background))

    def ink_plane(self) -> Samples:
        """Apply stain separation before the selected threshold, only to the text layer.

        :returns: A single channel for the threshold algorithm.
        :rtype: Samples
        """
        if self.params.stain_strength == KEEP_STAINS or self.page.ndim != COLOR_PLANES:
            return self.gray
        params = self.params
        scan = self.page[self.area]
        if params.two_stains:
            dyes = _three_dyes(params.ink_rgb, params.stain_rgb, params.second_stain_rgb, params.paper_rgb)
            return self.sheet(dyes.separate(scan, params.stain_strength, background=self.background))
        return self.sheet(
            separate_ink(
                scan=scan,
                background=self.background,
                projections=ink_weights(sample=params.stain_rgb, ink_rgb=params.ink_rgb, paper=params.paper_rgb),
                strength=params.stain_strength,
            )
        )


class Binarize(ModelProcessor):
    """Makes a page black and white, or levels its light, by the method the user chose."""

    params_model = BinarizeParams
    spec = ProcessorSpec(
        key='cleanup.binarize',
        version='14',
        title='Binarization',
        summary='Makes the page black and white',
        stage=Stage.CLEANUP,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        parameters=BinarizeParams.model_json_schema(),
        editor=EditorKind.REGIONS,
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Make the page of the mode and by the method in the parameters.

        :param step_input: The image of the page, the parameters, and the regions edit if there is one.
        :type step_input: StepInput
        :returns: One output holding the page, with the picture zones it found in its data for a mixed page.
        :rtype: StepResult
        :raises ConflictError: If there is no image, or it cannot be read.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))
        params = BinarizeParams.model_validate(step_input.params).root
        scan = read_samples(step_input.image)
        facts = step_input.input_data
        enlargement = self._enlargement(params, step_input)
        tones = ScanTones(OutputRaster(scan, step_input, enlargement), params)
        zones: list[dict[str, object]] = []
        pictures = Regions()
        if params.mode in {OutputMode.GRAY, OutputMode.COLOR}:
            result = tones.balanced_gray if params.mode is OutputMode.GRAY else tones.balanced
        elif params.mode is OutputMode.MIXED:
            result, zones, pictures = self._mixed(tones, step_input, enlargement)
        else:
            result = self._paint(self._ink(tones, step_input, enlargement))
        color_mode = self._color_mode(result)
        target = step_input.workdir / BINARIZED_IMAGE_NAME
        data = image_data(result, facts, color_mode) | source_size_data(scan, step_input.scale)
        data |= self._method_data(params, tones.threshold, zones)
        if pictures.zones:
            # The editor needs detections in input space. Later ink steps need the final ordered
            # polygons in output space, including manual exclusions and any DPI enlargement.
            data[VersionData.PICTURE_REGIONS] = pictures.scaled(1 / step_input.scale).to_data()
        if tones.picture_grid is not None:
            data[VersionData.PICTURE_GRID] = asdict(tones.picture_grid)
        if frame := content_frame_of(facts):
            data[VersionData.CONTENT_FRAME] = frame.scaled(enlargement).to_data()
        transform = tones.raster.transform()
        if enlargement > NO_ENLARGEMENT:
            data[VersionData.DPI] = float(facts[VersionData.DPI]) * enlargement
        write_png(result, target, facts=data)
        review = settle_review(data, None, facts)
        return StepResult(
            outputs=[StepOutput(image=target, color_mode=color_mode, transform=transform, data=data, review=review)]
        )

    def _ink(
        self, tones: ScanTones, step_input: StepInput, enlargement: float, picture: NDArray[np.bool_] | None = None
    ) -> NDArray[np.bool_]:
        """Keep colour as SBB evidence unless the user selected calibrated ink separation.

        :param tones: Input layers.
        :type tones: ScanTones
        :param step_input: Source geometry and preview scale.
        :type step_input: StepInput
        :param enlargement: Output scaling.
        :type enlargement: float
        :param picture: Final illustration mask in output pixels.
        :type picture: NDArray[np.bool_] | None
        :returns: Foreground mask.
        :rtype: NDArray[np.bool_]
        """
        params = tones.params
        gray = tones.ink_plane()
        ratio = step_input.scale * enlargement
        # Synthetic padding biases both global histograms and neighbourhood
        # thresholds. Give each method exactly the same boundary conditions
        # as when processing the original raster on its own.
        area = tones.area
        mask = InkMask(gray[area], params, window_factor=ratio, sigma_factor=enlargement)
        if isinstance(params, OtsuParams):
            selected = self._text_pixels(gray, step_input, ratio, picture) if params.text_threshold else None
            tones.threshold, ink = mask.otsu(None if selected is None else selected[area])
        elif isinstance(params, NeuralParams):
            source = gray if params.stain_strength != KEEP_STAINS else tones.corrected
            ink = mask.finish(predict(source[area], self.settings, params.probability))
        else:
            ink = mask.find()
        if ink.shape == gray.shape:
            return ink
        result = np.zeros(gray.shape, dtype=np.bool_)
        result[area] = ink
        return result

    @staticmethod
    def _text_pixels(
        gray: Samples, step_input: StepInput, ratio: float, picture: NDArray[np.bool_] | None
    ) -> Samples | None:
        """Intersect the working frame with the complement of the final picture mask.

        :param gray: Threshold plane.
        :type gray: Samples
        :param step_input: Frame metadata in input coordinates.
        :type step_input: StepInput
        :param ratio: Scale from source coordinates to output pixels.
        :type ratio: float
        :param picture: Protected pixels after all additions and exclusions.
        :type picture: NDArray[np.bool_] | None
        :returns: Histogram selection or None if unrestricted.
        :rtype: Samples | None
        """
        frame = content_frame_of(step_input.input_data, step_input.scale)
        if frame is None:
            return np.asarray(~picture, dtype=np.uint8) if picture is not None else None
        area = frame.scaled(ratio)
        rows = slice(max(0, round(area.top)), max(0, round(area.top + area.height)))
        cols = slice(max(0, round(area.left)), max(0, round(area.left + area.width)))
        selected = np.zeros_like(gray)
        selected[rows, cols] = 1 if picture is None else ~picture[rows, cols]
        return selected

    @staticmethod
    def _method_data(
        params: BinarizeChoice, threshold: float | None, zones: list[dict[str, object]]
    ) -> dict[str, object]:
        """Return what the version records of the method and the mode: the threshold of Otsu, the zones of a mixed page.

        :param params: The parameters of the step.
        :type params: BinarizeChoice
        :param threshold: The Otsu threshold when binarization was applied.
        :type threshold: float | None
        :param zones: The picture zones a mixed page found, empty for the other modes.
        :type zones: list[dict[str, object]]
        :returns: The data to add to the version.
        :rtype: dict[str, object]
        """
        data: dict[str, object] = {VersionData.METHOD: params.method.value, VersionData.MODE: params.mode.value}
        if threshold is not None:
            data[VersionData.THRESHOLD] = threshold
        if params.mode is OutputMode.MIXED:
            data[VersionData.ZONES] = zones
        return data

    @staticmethod
    def _enlargement(params: CommonParams, step_input: StepInput) -> float:
        """Work out how much larger than the scan the page is to be made.

        :param params: The parameters of the step.
        :type params: CommonParams
        :param step_input: The step input, whose facts may give the resolution of the scan and whose scale tells a
                           preview from a full run.
        :type step_input: StepInput
        :returns: The factor, 1 when the page keeps the size of the scan.
        :rtype: float
        """
        size = PageSize.from_data(step_input.input_data)
        wanted = params.output_dpi != KEEP_RESOLUTION and params.mode in {OutputMode.BW, OutputMode.MIXED}
        if not wanted or size is None or size.dpi is None or step_input.scale < FULL_SCALE:
            return NO_ENLARGEMENT
        return min(MAX_ENLARGEMENT, max(NO_ENLARGEMENT, params.output_dpi / size.dpi))

    @staticmethod
    def _paint(ink: NDArray[np.bool_]) -> Samples:
        """Paint the ink black on white.

        :param ink: True where the pixel is ink.
        :type ink: NDArray[np.bool_]
        :returns: A plane of black and white samples.
        :rtype: Samples
        """
        return np.multiply(~ink, WHITE, dtype=np.uint8)

    def _illustrations(self, scan: ScanTones) -> list[Zone]:
        """Find illustrations on the original scan while colour is still available.

        :param scan: Colour or grayscale samples.
        :type scan: ScanTones
        :returns: Automatic protection polygons.
        :rtype: list[Zone]
        """
        if scan.params.heron_pictures:
            page = Image.fromarray(
                cv2.cvtColor(scan.page, cv2.COLOR_BGR2RGB) if scan.page.ndim == COLOR_PLANES else scan.page
            )
            return [
                zone
                for b in detect(page, self.settings)
                if b.kind == 'picture'
                for zone in picture_zones(page, b, trace=scan.params.picture_contours)
            ]
        search = PictureZones(scan.balanced_gray)
        return search.find(contours=scan.params.picture_contours)

    def _picture_zones(self, scan: ScanTones, step_input: StepInput) -> tuple[list[Zone], int]:
        """Choose picture zones in the raster coordinates of the mixed output.

        :param scan: Source of automatic detections when no layout exists.
        :type scan: ScanTones
        :param step_input: Upstream layout and paper corrections in full input pixels.
        :type step_input: StepInput
        :returns: Ordered zones and the number detected at output resolution.
        :rtype: tuple[list[Zone], int]
        """
        facts = step_input.input_data
        stored = facts.get(VersionData.PICTURE_REGIONS)
        inherited: list[Zone] = []
        if scan.params.use_layout_pictures and isinstance(stored, dict):
            inherited = [scan.raster.forward(zone) for zone in Regions.from_data(stored).zones]
            # Layout supplies a complete selection, even when empty. Background
            # alone supplies ordered corrections to apply after native detections.
            if VersionData.BLOCKS in facts:
                return inherited, 0
        detected = self._illustrations(scan)
        return [*detected, *inherited], len(detected)

    def _mixed(
        self, scan: ScanTones, step_input: StepInput, enlargement: float
    ) -> tuple[Samples, list[dict[str, object]], Regions]:
        """Make the text black and white and keep the pictures in their tones, with their light levelled.

        :param scan: The separate sources for picture detection and compositing.
        :type scan: ScanTones
        :param step_input: The step input, which may hold the regions edit.
        :type step_input: StepInput
        :param enlargement: Size of the page over the size of the scan.
        :type enlargement: float
        :returns: The page, detections in full input pixels and effective picture regions in current raster pixels.
        :rtype: tuple[Samples, list[dict[str, object]], Regions]
        """
        edit = step_input.edit
        drawn = edit.geometry.zones if edit is not None and isinstance(edit.geometry, Regions) else ()
        found, native = self._picture_zones(scan, step_input)
        pictures = Regions(zones=tuple(found) + tuple(scan.raster.forward(zone) for zone in drawn))
        grid = scan.raster.grid(native)
        if enlargement > 1 and native < len(pictures.zones):
            scan.picture_grid = grid
        picture = grid.paint(scan.gray.shape, pictures).astype(np.bool_)
        zones = [grid.inverse(zone).to_data() for zone in found]
        text = self._paint(self._ink(scan, step_input, enlargement, picture))
        if not picture.any():
            return text, zones, pictures
        tones = scan.page if scan.params.original_pictures else scan.balanced
        if tones.ndim == COLOR_PLANES:
            picture, text = picture[..., np.newaxis], text[..., np.newaxis]
        return np.asarray(np.where(picture, tones, text), dtype=np.uint8), zones, pictures

    @staticmethod
    def _color_mode(result: Samples) -> ColorMode:
        """Tell what the page is by its samples.

        :param result: The page that was made.
        :type result: Samples
        :returns: Colour for three planes, black and white for a plane of two tones, gray else.
        :rtype: ColorMode
        """
        if result.ndim == COLOR_PLANES:
            return ColorMode.COLOR
        return ColorMode.BILEVEL if np.all((result == BLACK) | (result == WHITE)) else ColorMode.GRAY
