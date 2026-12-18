"""Making a page black and white, or bringing its light level, by a method chosen in the form of the step.

``cleanup.binarize`` is the first step of the Cleanup stage. It reads the page the Geometry stage left and writes a page
of the ``mode`` the user chose:

- ``bw``: every pixel is ink or paper;
- ``gray`` and ``color``: the page keeps its tones and its light is levelled, so the paper is white wherever the scan
  was lit unevenly;
- ``mixed``: the text is ink or paper and the pictures keep their tones, as ScanTailor does. The pictures are found by
  their tones, and a ``regions`` edit adds a zone the search missed or removes one it took for a picture.

The threshold of a method that works from the neighbourhood of a pixel (Sauvola, Wolf, ISauvola, Su, Gatos, NICK,
Bradley) uses Doxa. OpenCV supplies masked Otsu and box moments for the optional picture exclusions.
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

from functools import partial
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, Self, override

import cv2
import numpy as np
from attrs import asdict
from PIL import Image
from pydantic import ConfigDict, Field, RootModel, Tag, field_validator, model_validator

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Regions
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import PageSize, VersionData
from bookreviver.plugins.cleanup.density import (
    FITTED_STAIN,
    KEEP_STAINS,
    WHITE_PAPER_RGB,
    ink_weights,
    three_dyes,
)
from bookreviver.plugins.cleanup.output_raster import NO_ENLARGEMENT, OutputRaster
from bookreviver.plugins.cleanup.sbb import install_binarization_model, predict
from bookreviver.plugins.cleanup.scan_tones import ScanTones
from bookreviver.plugins.cleanup.showthrough import reconstruct
from bookreviver.plugins.cleanup.smoothing_check import check_smoothing
from bookreviver.plugins.cleanup.symbols import symbol_mask
from bookreviver.plugins.cleanup.text_guard import recover_print
from bookreviver.plugins.cleanup.thresholds import MIN_WINDOW_PX, THICKNESS_LIMIT, InkMask
from bookreviver.plugins.kit.base import (
    METHOD_TITLE,
    HexColour,
    ModelProcessor,
    labelled,
    method_discriminator,
)
from bookreviver.plugins.kit.cv_image import (
    COLOR_PLANES,
    NO_IMAGE,
    color_mode_of,
    image_data,
    read_samples,
    settle_review,
    source_size_data,
    write_png,
)
from bookreviver.plugins.kit.heron import detect, install_layout_model, picture_zones
from bookreviver.plugins.kit.pictures import PictureZones
from bookreviver.plugins.kit.tess import LanguageParams, install_languages
from bookreviver.ports.processing import FULL_SCALE, StepOutput, StepResult

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.domain.geometry import Zone
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput

BINARIZED_IMAGE_NAME: str = 'binarized.png'
MAX_WINDOW_PX: int = 301
MAX_ENLARGEMENT: float = 4.0
# Zero keeps the resolution of the scan, and no scan is made below the least resolution
KEEP_RESOLUTION: int = 0
MIN_OUTPUT_DPI: int = 72
MAX_OUTPUT_DPI: int = 1_200
# How much of the fitted stain is taken out of the density of the page: zero turns the separation off, and the limit
# takes out twice the fitted stain, for a stain the sample was taken too light for
STAIN_STRENGTH_LIMIT: float = 2.0
# The ink of most old books is black, and the stain is the rust brown of foxing on a page whose paper is levelled to
# white, and the second stain is a blue one, far in hue from both
BLACK_INK_RGB: Final[str] = '#000000'
FOXING_STAIN_RGB: Final[str] = '#BB5D38'
BLUE_STAIN_RGB: Final[str] = '#3F7FDF'
# The names the parameters of the form have, and the words of the form that several methods share
METHOD_DESCRIPTION: Final[str] = 'How the ink is parted from the paper'
K_TITLE: Final[str] = 'Coefficient k'
DEFAULT_METHOD: Final[BinarizationMethod] = BinarizationMethod.SAUVOLA


def _method(method: BinarizationMethod) -> Any:
    """Declare the field that names the method of an option of the form, which is set by choosing the option.

    :param method: The method of the option.
    :type method: BinarizationMethod
    :returns: The field, with the method as its only value.
    :rtype: Any
    """
    return Field(default=method, title=METHOD_TITLE, description=METHOD_DESCRIPTION)


class CommonParams(LanguageParams):
    """What every method shares: what the page becomes, and how its strokes and its resolution come out.

    :ivar mode: What the page is made into.
    :ivar suppress_showthrough: Suppress disconnected faint ink after thresholding.
    :ivar protect_faint_symbols: Preserve weak components overlapping recognised print.
    :ivar guard_text: Restore empty layout blocks after stain or show-through removal.
    :ivar stain_strength: Amount of estimated stain removed from the optical density.
    :ivar paper_rgb: Unprinted substrate at the sampling location.
    :ivar bound_stains: Bound the stain concentrations by the supplied references.
    :ivar two_stains: Separate a second absorber.
    :ivar second_stain_rgb: Colour of the second isolated stain.
    :ivar ink_rgb: Colour of a clean stroke on the sampled paper.
    :ivar stain_rgb: Reference colour of the stain on the sampled paper.
    :ivar original_pictures: Keep the original colour and brightness within mixed picture zones.
    :ivar thickness: How much thinner (below zero) or thicker (above zero) the strokes come out.
    :ivar verify_smoothing: Compare text recognition before accepting smoothing.
    :ivar preserve_strokes: Keep the connectivity of thresholded ink during smoothing.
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
    suppress_showthrough: bool = Field(
        default=False,
        title='Suppress faint show-through',
        description='For black and white or mixed output, keep strokes connected to dark ink. '
        'Faint isolated punctuation and faded print may disappear. Check the preview.',
    )
    protect_faint_symbols: bool = Field(
        default=False,
        title='Protect faint symbols',
        description='During show-through suppression, use local Tesseract in the selected language to keep '
        'recognised print, including detached dots and accents. Unrecognised marks can still disappear.',
    )
    guard_text: bool = Field(
        default=True,
        title='Protect text during stain and show-through removal',
        description='If a Layout text block loses all ink, retry it without suppression and mark recovered blocks '
        'for review. This may restore stains inside the affected text.',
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
    paper_rgb: HexColour = Field(
        default=WHITE_PAPER_RGB,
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
    bound_stains: bool = Field(
        default=False,
        title='Use darkest stain samples as limits',
        description='Sample each stain at its darkest isolated point. Limit each fitted stain to that density '
        'to preserve darker overlapping text. Leave off if stronger stains occur elsewhere.',
    )
    two_stains: bool = Field(
        default=False,
        title='Separate two stain colours',
        description='Sample paper, ink and both stains under the same light. On yellow paper, default colours can '
        'erase pale text. Check a preview before applying to the book. Suppress colour stains controls both stains.',
    )
    second_stain_rgb: HexColour = Field(
        default=BLUE_STAIN_RGB,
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
    verify_smoothing: bool = Field(
        default=False,
        title='Verify smoothing with OCR',
        description='With Smooth edges on, compare both versions in the selected language. Keep smoothing only when '
        'mean word confidence rises without losing recognized letters or digits. Requires two local OCR passes.',
    )
    preserve_strokes: bool = Field(
        default=True,
        title='Keep strokes connected during smoothing',
        description='Protect thin strokes, dots and holes in letters. Turn off for unrestricted edge smoothing.',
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
            three_dyes(self.ink_rgb, self.stain_rgb, self.second_stain_rgb, self.paper_rgb)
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
        description='Exclude margins and pictures from the histogram. Ignore pictures for lighting and smoothing.',
    )
    method: Literal[BinarizationMethod.OTSU] = _method(BinarizationMethod.OTSU)


class IsolatedWindow(WindowParams):
    """Local statistics with optional protection against adjacent plates."""

    isolate_pictures: bool = Field(
        default=False,
        title='Exclude pictures from local thresholds',
        description='In Mixed output, use only text-layer samples around each stroke, even at picture edges.',
    )


class SauvolaParams(SensitiveParams, IsolatedWindow):
    """Sauvola, a threshold for each neighbourhood."""

    model_config = ConfigDict(title='Sauvola')

    method: Literal[BinarizationMethod.SAUVOLA] = _method(BinarizationMethod.SAUVOLA)


class WolfParams(SensitiveParams, IsolatedWindow):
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


class NickParams(SensitiveParams, IsolatedWindow):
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


class BradleyParams(IsolatedWindow):
    """Bradley, the mean of the neighbourhood."""

    model_config = ConfigDict(title='Bradley')

    method: Literal[BinarizationMethod.BRADLEY] = _method(BinarizationMethod.BRADLEY)


class NeuralParams(CommonParams):
    """SBB ink probabilities on overlapping colour patches."""

    model_config = ConfigDict(title='SBB neural network')
    method: Literal[BinarizationMethod.NEURAL] = _method(BinarizationMethod.NEURAL)
    patch_batch: int = Field(
        default=1,
        ge=1,
        title='Patches per model call',
        description='A larger batch uses more memory. One processes one patch at a time.',
    )
    blend_tiles: bool = Field(
        default=False,
        title='Blend overlapping patches',
        description='Spread unused tile space over seams and average foreground probabilities before thresholding.',
    )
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


def _isolate_pictures(params: CommonParams) -> bool:
    """Apply the chosen sampling domain throughout text processing.

    :param params: Selected classifier and its settings.
    :type params: CommonParams
    :returns: Whether protected pixels are missing observations in the text layer.
    :rtype: bool
    """
    if isinstance(params, OtsuParams):
        # Histogram masking alone cannot undo contamination during resampling
        # or colour separation before Otsu maximises between-class variance.
        return params.text_threshold
    return isinstance(params, IsolatedWindow) and params.isolate_pictures


class BinarizeParams(RootModel[BinarizeChoice]):
    """The method of the binarization and its parameters, Sauvola when none is named."""


class Binarize(ModelProcessor, ModelUser):
    """Makes a page black and white, or levels its light, by the method the user chose."""

    params_model = BinarizeParams
    spec = ProcessorSpec(
        key='cleanup.binarize',
        version='30',
        title='Binarization',
        summary='Makes the page black and white',
        stage=Stage.CLEANUP,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        parameters=BinarizeParams.model_json_schema(),
        editor=EditorKind.REGIONS,
    )

    @override
    def install_models(self) -> None:
        """Download the models of SBB, of Heron for the pictures and of Tesseract for the printed symbols.

        :raises ConflictError: If the processor was given no settings, or a model cannot be downloaded or verified.
        """
        install_binarization_model(self.settings)
        install_layout_model(self.settings)
        install_languages(self.settings)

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
            result = InkMask.paint(ink=self._ink(tones, step_input, enlargement))
        color_mode = color_mode_of(image=result, facts={})
        target = step_input.workdir / BINARIZED_IMAGE_NAME
        data = image_data(result, facts, color_mode) | source_size_data(scan, step_input.scale)
        data |= self._method_data(params, tones.threshold, zones)
        if pictures.zones:
            # The editor needs detections in input space. Later ink steps need the final ordered
            # polygons in output space, including manual exclusions and any DPI enlargement.
            data[VersionData.PICTURE_REGIONS] = pictures.scaled(1 / step_input.scale).to_data()
        if tones.picture_grid is not None:
            data[VersionData.PICTURE_GRID] = asdict(tones.picture_grid)
        data |= tones.raster.placement_data(step_input)
        transform = tones.raster.transform()
        write_png(result, target, facts=data)
        data.update(self._evidence(tones=tones))
        review = settle_review(data, ReviewReason.LOW_CONFIDENCE if tones.recovered else None, facts)
        return StepResult(
            outputs=[StepOutput(image=target, color_mode=color_mode, transform=transform, data=data, review=review)]
        )

    @staticmethod
    def _evidence(tones: ScanTones) -> dict[str, object]:
        """Record decisions about the ink layer without storing recognized text.

        :param tones: Diagnostics from the selected text layer.
        :type tones: ScanTones
        :returns: Optional per-page evidence.
        :rtype: dict[str, object]
        """
        data: dict[str, object] = {}
        if tones.check is not None:
            data[VersionData.SMOOTHING_CHECK] = asdict(tones.check)
        if tones.reconstruction is not None:
            data[VersionData.INK_RECONSTRUCTION] = asdict(tones.reconstruction)
        if tones.recovered:
            data[VersionData.RECOVERED_BLOCKS] = tones.recovered
        return data

    def _ink(
        self, tones: ScanTones, step_input: StepInput, enlargement: float, picture: NDArray[np.bool_] | None = None
    ) -> NDArray[np.bool_]:
        """Check for lost text after colour separation or removal of disconnected faint components.

        :param tones: Input layers.
        :type tones: ScanTones
        :param step_input: Layout and scale.
        :type step_input: StepInput
        :param enlargement: Resolution factor.
        :type enlargement: float
        :param picture: Final protected pixels.
        :type picture: NDArray[np.bool_] | None
        :returns: Ink with missing text blocks restored where possible.
        :rtype: NDArray[np.bool_]
        """
        ink, candidate = self._threshold(tones, step_input, enlargement, picture)
        params = tones.params
        separated = params.stain_strength and tones.page.ndim == COLOR_PLANES
        removed = tones.reconstruction is not None and tones.reconstruction.excluded_components
        if not params.guard_text or not (separated or removed):
            return ink
        blocks = step_input.input_data.get(VersionData.BLOCKS)
        if not isinstance(blocks, list) or not blocks:
            return ink

        def baseline() -> NDArray[np.bool_]:
            """Supply the unsuppressed ink only if a block is missing.

            :returns: Full sheet in output coordinates.
            :rtype: NDArray[np.bool_]
            """
            # Reconstruction is subtractive. Without prior colour separation the
            # candidate already is the exact baseline, even for a tiled SBB run.
            if not separated:
                return tones.restore_canvas(candidate)
            reference = ScanTones(
                tones.raster, params.model_copy(update={'stain_strength': KEEP_STAINS, 'suppress_showthrough': False})
            )
            reference.page = tones.page
            reference.artwork = tones.artwork
            return self._threshold(reference, step_input, enlargement, picture)[0]

        tones.recovered = recover_print(
            ink=ink,
            blocks=blocks,
            raster=tones.raster,
            picture=picture,
            reference=baseline,
        )
        return ink

    def _threshold(
        self, tones: ScanTones, step_input: StepInput, enlargement: float, picture: NDArray[np.bool_] | None = None
    ) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
        """Keep colour as SBB evidence unless the user selected calibrated ink separation.

        :param tones: Input layers.
        :type tones: ScanTones
        :param step_input: Source geometry and preview scale.
        :type step_input: StepInput
        :param enlargement: Output scaling.
        :type enlargement: float
        :param picture: Final illustration mask in output pixels.
        :type picture: NDArray[np.bool_] | None
        :returns: Full sheet and the original candidate in scan coordinates.
        :rtype: tuple[NDArray[np.bool_], NDArray[np.bool_]]
        """
        params = tones.params
        gray = tones.ink_plane()
        ratio = step_input.scale * enlargement
        # Synthetic padding biases both global histograms and neighbourhood
        # thresholds. Give each method exactly the same boundary conditions
        # as when processing the original raster on its own.
        area = tones.area
        mask = InkMask(gray[area], params, window_factor=ratio, sigma_factor=enlargement)
        selection = None
        if params.suppress_showthrough or (isinstance(params, OtsuParams) and params.text_threshold):
            selected = tones.raster.text_pixels(step_input=step_input, picture=picture)
            if selected is not None:
                selection = selected[area]
        if isinstance(params, OtsuParams):
            tones.threshold, ink = mask.otsu(selection if params.text_threshold else None, artwork=tones.artwork)
        elif isinstance(params, NeuralParams):
            source = gray if params.stain_strength != KEEP_STAINS else tones.corrected
            ink = mask.finish(
                predict(
                    source[area],
                    self.settings,
                    params.probability,
                    batch_size=params.patch_batch,
                    blend=params.blend_tiles,
                )
            )
        else:
            ink = mask.find(tones.artwork)
        if mask.unsmoothed is not None:
            tones.check = check_smoothing(
                original=mask.unsmoothed,
                smoothed=ink,
                picture=None if picture is None else picture[area],
                settings=self.settings,
                language=params.language,
            )
            if tones.check is not None and not tones.check.accepted:
                ink = mask.unsmoothed
        candidate = ink
        if params.suppress_showthrough:
            ink, tones.reconstruction = reconstruct(
                gray=gray[area],
                ink=ink,
                selection=selection,
                recognize=partial(symbol_mask, settings=self.settings, language=params.language)
                if params.protect_faint_symbols
                else None,
            )
        return tones.restore_canvas(ink), candidate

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
            return picture_zones(page, detect(page, self.settings), trace=scan.params.picture_contours)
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
        if enlargement > NO_ENLARGEMENT and native < len(pictures.zones):
            scan.picture_grid = grid
        picture = grid.paint(scan.gray.shape, pictures).astype(np.bool_)
        zones = [grid.inverse(zone).to_data() for zone in found]
        text_scan = scan
        if _isolate_pictures(scan.params) and picture.any():
            # Detection may already have used the unmasked light field. Keep
            # that cache for artwork and estimate the text layer independently.
            text_scan = ScanTones(scan.raster, scan.params)
            text_scan.artwork = np.asarray(picture[scan.area], dtype=np.uint8)
            text_scan.page = scan.raster.isolated_page(artwork=text_scan.artwork)
        text = InkMask.paint(ink=self._ink(text_scan, step_input, enlargement, picture))
        scan.threshold = text_scan.threshold
        scan.recovered = text_scan.recovered
        scan.check = text_scan.check
        scan.reconstruction = text_scan.reconstruction
        if not picture.any():
            return text, zones, pictures
        tones = scan.page if scan.params.original_pictures else scan.balanced
        if tones.ndim == COLOR_PLANES:
            picture, text = picture[..., np.newaxis], text[..., np.newaxis]
        return np.asarray(np.where(picture, tones, text), dtype=np.uint8), zones, pictures
