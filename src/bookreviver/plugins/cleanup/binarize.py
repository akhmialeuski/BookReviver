"""Making a page black and white, or bringing its light level, by a method chosen in the form of the step.

``cleanup.binarize`` is the first step of the Cleanup stage. It reads the page the Geometry stage left and writes a page
of the ``mode`` the user chose:

- ``bw``: every pixel is ink or paper;
- ``gray`` and ``color``: the page keeps its tones and its light is levelled, so the paper is white wherever the scan
  was lit unevenly;
- ``mixed``: the text is ink or paper and the pictures keep their tones, as ScanTailor does. The pictures are found by
  their tones, and a ``regions`` edit adds a zone the search missed or removes one it took for a picture.

The threshold of a method that works from the neighbourhood of a pixel (Sauvola, Wolf, ISauvola, Su, Gatos, NICK,
Bradley) uses Doxa. OpenCV supplies masked Otsu and box moments for the optional picture exclusions. The parameters a
method has are those of the form: ``window`` and ``k``. A JSON Schema ``oneOf`` over ``method`` shows a form only the
fields of the method chosen, and the parameters are checked by the model of that method.

``thickness`` moves the line between ink and paper to either side, so the strokes come out thinner or thicker, and
``smooth`` rounds the staircase of the edge. Both are done on the ink the method found: the ink is blurred by a
fraction of a pixel and cut at a level, which is what a shifted threshold does to a stroke, whatever the method is.
``output_dpi`` makes a black and white page at a higher resolution than the scan, which cuts the thin serifs of an old
type at their true place and not on the grid of the scan. The scan is enlarged first and the threshold is worked out on
the enlarged page, with the window enlarged in step. A page whose resolution is not known is not enlarged, and neither
is a preview, which is made to be fast.
"""

from functools import cached_property
from typing import TYPE_CHECKING, override

import cv2
import numpy as np
from attrs import asdict
from PIL import Image

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Regions
from bookreviver.domain.images import ColorMode
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_settings import OutputMode
from bookreviver.domain.versions import PageSize, VersionData
from bookreviver.plugins.cleanup.binarize_params import (
    KEEP_RESOLUTION,
    KEEP_STAINS,
    MAX_ENLARGEMENT,
    BinarizeParams,
    IsolatedWindow,
    NeuralParams,
    OtsuParams,
)
from bookreviver.plugins.cleanup.density import TwoDyes, three_dyes
from bookreviver.plugins.cleanup.output_raster import NO_ENLARGEMENT, OutputRaster
from bookreviver.plugins.cleanup.sbb import install_binarization_model, predict
from bookreviver.plugins.cleanup.thresholds import InkMask
from bookreviver.plugins.kit.base import (
    ModelProcessor,
)
from bookreviver.plugins.kit.cv_image import (
    BLACK,
    COLOR_PLANES,
    NO_IMAGE,
    WHITE,
    content_frame_of,
    frame_slices,
    image_data,
    read_samples,
    settle_review,
    source_size_data,
    write_png,
)
from bookreviver.plugins.kit.heron import detect, install_layout_model, picture_zones
from bookreviver.plugins.kit.illumination import divide_light, paper_field
from bookreviver.plugins.kit.pictures import PictureZones, fitted_light, level_light
from bookreviver.ports.processing import FULL_SCALE, StepOutput, StepResult

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.domain.geometry import Zone
    from bookreviver.plugins.cleanup.binarize_params import BinarizeChoice, CommonParams
    from bookreviver.plugins.cleanup.output_raster import PictureGrid
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.plugins.kit.pictures import Planes
    from bookreviver.ports.processing import StepInput

BINARIZED_IMAGE_NAME: str = 'binarized.png'


class ScanTones:
    """Share the paper estimate within one page and keep a separate, unmodified source for illustrations.

    :ivar raster: The enlarged scan and its place on the sheet.
    :ivar page: The sheet at the resolution of the output, never changed, from which the pictures are taken.
    :ivar area: The rows and the columns of the sheet the scan covers.
    :ivar params: The parameters of the step.
    :ivar threshold: The threshold Otsu found, or None for another method or before it runs.
    :ivar picture_grid: The grid an enlarged mixed page maps its pictures by, or None when the pictures keep the cells
                        of the scan.
    :ivar artwork: The pictures kept out of the paper estimate and of the neighbourhoods of a local threshold, or None
                   when nothing is kept out.
    :ivar corrected: The sheet with its shadows corrected, or the sheet itself when no correction is asked.
    :ivar gray: The corrected sheet in one channel.
    """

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
        self.artwork: Samples | None = None

    @cached_property
    def background(self) -> Samples | Planes:
        """Shared illumination for the density model and the colour illustration layer.

        :returns: Estimated paper colour in scanner units.
        :rtype: Samples | Planes
        """
        image = self.page[self.area]
        if self.params.illumination_span:
            return paper_field(
                image,
                self.params.illumination_span * self.raster.ratio,
                edge_ink=self.params.edge_ink,
                protected=self.artwork,
            )
        return fitted_light(image, protected=self.artwork)

    @cached_property
    def corrected(self) -> Samples:
        """Page after optional morphological flat-field correction.

        :returns: Corrected page or the original.
        :rtype: Samples
        """
        if not self.params.illumination_span:
            return self.page
        return self.raster.sheet(divide_light(self.page[self.area], self.background))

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

    @cached_property
    def balanced_gray(self) -> Samples:
        """Flat-field corrected gray scan in sheet coordinates.

        :returns: White background with corrected gray samples.
        :rtype: Samples
        """
        return self.gray if self.params.illumination_span else self.raster.sheet(level_light(self.gray[self.area]))

    @cached_property
    def balanced(self) -> Samples:
        """Compute the full colour correction at most once and only when needed.

        :returns: Paper-normalised samples.
        :rtype: Samples
        """
        if self.params.illumination_span:
            return self.corrected
        return self.raster.sheet(level_light(image=self.page[self.area], background=self.background))

    def ink_plane(self) -> Samples:
        """Apply stain separation before the selected threshold, only to the text layer.

        :returns: A single channel for the threshold algorithm.
        :rtype: Samples
        """
        if self.params.stain_strength == KEEP_STAINS or self.page.ndim != COLOR_PLANES:
            return self.gray
        params = self.params
        dyes = (
            three_dyes(params.ink_rgb, params.stain_rgb, params.second_stain_rgb, params.paper_rgb)
            if params.two_stains
            else TwoDyes(params.ink_rgb, params.stain_rgb, params.paper_rgb)
        )
        return self.raster.sheet(
            dyes.separate(
                self.page[self.area], params.stain_strength, background=self.background, bounded=params.bound_stains
            )
        )


class Binarize(ModelProcessor, ModelUser):
    """Makes a page black and white, or levels its light, by the method the user chose."""

    params_model = BinarizeParams
    spec = ProcessorSpec(
        key='cleanup.binarize',
        version='22',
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
        """Download the SBB model of the binarization and the Heron model that finds the pictures.

        :raises ConflictError: If the processor was given no settings, or a model cannot be downloaded or verified.
        """
        install_binarization_model(self.settings)
        install_layout_model(self.settings)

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
        data |= tones.raster.placement_data(step_input)
        transform = tones.raster.transform()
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
        rows, cols = frame_slices(frame.scaled(ratio), gray.shape)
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
        if isinstance(scan.params, IsolatedWindow) and scan.params.isolate_pictures and picture.any():
            # Detection may already have used the unmasked light field. Keep
            # that cache for artwork and estimate the text layer independently.
            text_scan = ScanTones(scan.raster, scan.params)
            text_scan.artwork = np.asarray(picture[scan.area], dtype=np.uint8)
        text = self._paint(self._ink(text_scan, step_input, enlargement, picture))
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
