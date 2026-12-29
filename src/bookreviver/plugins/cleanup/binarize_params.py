"""The parameters of ``cleanup.binarize``: one model for each method, chosen by the ``method`` the form names.

They and the limits of the form lie below both the step and its thresholds, which read them, so neither of the two
imports the other for them.
"""

from typing import Annotated, Any, Final, Literal, Self

from pydantic import ConfigDict, Field, RootModel, Tag, field_validator, model_validator

from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.plugins.cleanup.density import (
    FITTED_STAIN,
    KEEP_STAINS,
    WHITE_PAPER_RGB,
    ink_weights,
    three_dyes,
)
from bookreviver.plugins.kit.base import (
    METHOD_TITLE,
    HexColour,
    labelled,
    method_discriminator,
)
from bookreviver.plugins.kit.tess import LanguageParams

# What the thickness slider spans, each way
THICKNESS_LIMIT: int = 50
# The least window of a method
MIN_WINDOW_PX: int = 3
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
# The names the parameters of the form have, and the words of the form that several methods share. The label of a
# method is the note of its choice, and the network, whose label says only what it is, notes what it needs instead
NEURAL_NOTE: Final[str] = 'A neural model tells the ink from the paper. It is downloaded once and runs locally.'
K_TITLE: Final[str] = 'Coefficient k'
DEFAULT_METHOD: Final[BinarizationMethod] = BinarizationMethod.SAUVOLA
# The parameter of the versions of the SBB method before its batch became a setting of the machine, which a stored
# recipe may still hold
LEGACY_BATCH_PARAM: Final[str] = 'patch_batch'


def _method(method: BinarizationMethod, *, description: str | None = None) -> Any:
    """Declare the field that names the method of an option of the form, which is set by choosing the option.

    :param method: The method of the option.
    :type method: BinarizationMethod
    :param description: What the form notes under the choice of the method, its label when not given.
    :type description: str | None
    :returns: The field, with the method as its only value.
    :rtype: Any
    """
    return Field(default=method, title=METHOD_TITLE, description=description or method.label)


class CommonParams(LanguageParams):
    """What every method shares: what the page becomes, and how its strokes and its resolution come out.

    :ivar mode: What the page is made into.
    :ivar illumination_span: Width in pixels of the shadow correction before the threshold, zero for none.
    :ivar edge_ink: Whether strokes that touch the edge of the scan are kept by the shadow correction.
    :ivar suppress_showthrough: Suppress disconnected faint ink after thresholding.
    :ivar protect_faint_symbols: Preserve weak components overlapping recognised print.
    :ivar guard_text: Restore empty layout blocks after stain or show-through removal.
    :ivar stain_strength: Amount of estimated stain removed from the optical density.
    :ivar paper_rgb: Unprinted substrate at the sampling location.
    :ivar bound_stains: Bound the stain concentrations by the supplied references.
    :ivar two_stains: Separate a second absorber.
    :ivar second_stain_rgb: Colour of the second isolated stain.
    :ivar use_layout_pictures: Whether a mixed page takes its pictures from Layout and Background instead of a search.
    :ivar ink_rgb: Colour of a clean stroke on the sampled paper.
    :ivar stain_rgb: Reference colour of the stain on the sampled paper.
    :ivar heron_pictures: Whether Docling Heron finds the pictures of a mixed page before the threshold.
    :ivar picture_contours: Whether a picture of a mixed page follows its outer border instead of its rectangle.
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
    """Otsu, one threshold for the page.

    :ivar text_threshold: Whether the threshold is measured on the text alone, without the margins and the pictures.
    :ivar method: Otsu.
    """

    model_config = ConfigDict(title='Otsu')

    text_threshold: bool = Field(
        default=True,
        title='Measure Otsu threshold on text',
        description='Exclude margins and pictures from the histogram. Ignore pictures for lighting and smoothing.',
    )
    method: Literal[BinarizationMethod.OTSU] = _method(BinarizationMethod.OTSU)


class IsolatedWindow(WindowParams):
    """Local statistics with optional protection against adjacent plates.

    :ivar isolate_pictures: Whether the neighbourhood of a stroke of a mixed page takes the samples of the text alone.
    """

    isolate_pictures: bool = Field(
        default=False,
        title='Exclude pictures from local thresholds',
        description='In Mixed output, use only text-layer samples around each stroke, even at picture edges.',
    )


class SauvolaParams(SensitiveParams, IsolatedWindow):
    """Sauvola, a threshold for each neighbourhood.

    :ivar method: Sauvola.
    """

    model_config = ConfigDict(title='Sauvola')

    method: Literal[BinarizationMethod.SAUVOLA] = _method(BinarizationMethod.SAUVOLA)


class WolfParams(SensitiveParams, IsolatedWindow):
    """Wolf, Sauvola with the contrast of the whole page.

    :ivar method: Wolf.
    """

    model_config = ConfigDict(title='Wolf')

    method: Literal[BinarizationMethod.WOLF] = _method(BinarizationMethod.WOLF)


class ISauvolaParams(SensitiveParams):
    """ISauvola, Sauvola for a stained page.

    :ivar method: ISauvola.
    """

    model_config = ConfigDict(title='ISauvola')

    method: Literal[BinarizationMethod.ISAUVOLA] = _method(BinarizationMethod.ISAUVOLA)


class GatosParams(SensitiveParams):
    """Gatos, a surface of the background under the ink.

    :ivar method: Gatos.
    """

    model_config = ConfigDict(title='Gatos')

    method: Literal[BinarizationMethod.GATOS] = _method(BinarizationMethod.GATOS)


class NickParams(SensitiveParams, IsolatedWindow):
    """NICK, for pages of pale ink, whose coefficient is below zero.

    :ivar method: NICK.
    :ivar k: How far under the mean of the neighbourhood the threshold lies, more so the further below zero.
    """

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
    """Su, which follows the edges of the strokes.

    :ivar method: Su.
    """

    model_config = ConfigDict(title='Su')

    method: Literal[BinarizationMethod.SU] = _method(BinarizationMethod.SU)


class BradleyParams(IsolatedWindow):
    """Bradley, the mean of the neighbourhood.

    :ivar method: Bradley.
    """

    model_config = ConfigDict(title='Bradley')

    method: Literal[BinarizationMethod.BRADLEY] = _method(BinarizationMethod.BRADLEY)


class NeuralParams(CommonParams):
    """SBB ink probabilities on overlapping colour patches.

    :ivar method: The SBB network.
    :ivar blend_tiles: Whether overlapping patches average their probabilities across the seams.
    :ivar probability: Probability of ink above which a pixel is a stroke.
    """

    model_config = ConfigDict(title='SBB neural network')
    method: Literal[BinarizationMethod.NEURAL] = _method(BinarizationMethod.NEURAL, description=NEURAL_NOTE)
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

    @model_validator(mode='before')
    @classmethod
    def drop_legacy_batch(cls, raw: object) -> object:
        """Leave out the batch that a recipe saved before the batch became a setting of the machine.

        :param raw: The parameters as a recipe or a form gives them.
        :type raw: object
        :returns: The parameters without the legacy batch, or the value as it came when it is not a mapping.
        :rtype: object
        """
        if isinstance(raw, dict):
            return {name: value for name, value in raw.items() if name != LEGACY_BATCH_PARAM}
        return raw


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


def isolates_pictures(params: CommonParams) -> bool:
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
