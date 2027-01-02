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

from functools import partial
from typing import TYPE_CHECKING, override

import cv2
import numpy as np
from attrs import asdict
from PIL import Image

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import EditorKind, Regions
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, StageRule, VersionOutput
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.step_settings import OutputMode
from bookreviver.domain.versions import PageSize, VersionData
from bookreviver.plugins.cleanup.binarize_params import (
    KEEP_RESOLUTION,
    MAX_ENLARGEMENT,
    BinarizeParams,
    NeuralParams,
    OtsuParams,
    isolates_pictures,
)
from bookreviver.plugins.cleanup.density import KEEP_STAINS
from bookreviver.plugins.cleanup.output_raster import NO_ENLARGEMENT, OutputRaster
from bookreviver.plugins.cleanup.sbb import install_binarization_model, predict
from bookreviver.plugins.cleanup.scan_tones import ScanTones
from bookreviver.plugins.cleanup.showthrough import reconstruct
from bookreviver.plugins.cleanup.smoothing_check import check_smoothing
from bookreviver.plugins.cleanup.symbols import symbol_mask
from bookreviver.plugins.cleanup.text_guard import recover_print
from bookreviver.plugins.cleanup.thresholds import InkMask
from bookreviver.plugins.kit.base import ModelProcessor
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
from bookreviver.plugins.kit.tess import install_languages
from bookreviver.ports.processing import FULL_SCALE, StepOutput, StepResult

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.domain.geometry import Zone
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.plugins.cleanup.binarize_params import BinarizeChoice, CommonParams
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput


BINARIZED_IMAGE_NAME: str = 'binarized.png'
# The parameters under which a mixed page takes its pictures from Layout, which it then cannot do without
MIXED_WITH_LAYOUT_PICTURES: MetadataMap = {'mode': OutputMode.MIXED.value, 'use_layout_pictures': True}
GUARD_READS_LAYOUT: str = (
    'Binarization restores the text blocks Layout found when the removal of stains or show-through takes their ink.'
)
OTHER_RESOLUTION: str = 'A page made at another resolution no longer fits the regions drawn on it by hand.'
# The modes that make the page at the resolution of the output, which changes its size unless it keeps the resolution
RESIZING_MODES: tuple[OutputMode, ...] = (OutputMode.BW, OutputMode.MIXED)
# The stages whose regions the reader draws by hand on the page as it comes to them
HAND_DRAWN_STAGES: tuple[Stage, ...] = (Stage.LAYOUT, Stage.BACKGROUND)


class Binarize(ModelProcessor, ModelUser):
    """Makes a page black and white, or levels its light, by the method the user chose."""

    params_model = BinarizeParams
    spec = ProcessorSpec(
        key='cleanup.binarize',
        version='32',
        title='Binarization',
        summary='Makes the page black and white',
        stage=Stage.CLEANUP,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        parameters=BinarizeParams.model_json_schema(),
        editor=EditorKind.REGIONS,
        after_stages=(
            StageRule(
                stage=Stage.BACKGROUND,
                reason='Binarization thresholds the paper Background evened, so its shadows do not turn into ink.',
            ),
            StageRule(
                stage=Stage.LAYOUT,
                reason=GUARD_READS_LAYOUT,
                when={'guard_text': True, 'suppress_showthrough': True},
            ),
            StageRule(
                stage=Stage.LAYOUT,
                reason=GUARD_READS_LAYOUT,
                when={'guard_text': True},
                unless={'stain_strength': KEEP_STAINS},
            ),
        ),
        requires_after_stages=(
            StageRule(
                stage=Stage.LAYOUT,
                reason='Mixed output with the picture zones of Layout keeps in tones the pictures Layout found.',
                when=MIXED_WITH_LAYOUT_PICTURES,
            ),
            *(
                StageRule(
                    stage=stage,
                    reason=OTHER_RESOLUTION,
                    when={'mode': mode.value},
                    unless={'output_dpi': KEEP_RESOLUTION},
                )
                for stage in HAND_DRAWN_STAGES
                for mode in RESIZING_MODES
            ),
        ),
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
        data |= self._method_data(params, tones.evidence.threshold, zones)

        if pictures.zones:
            # The editor needs detections in input space. Later ink steps need the final ordered
            # polygons in output space, including manual exclusions and any DPI enlargement.
            data[VersionData.PICTURE_REGIONS] = pictures.scaled(1 / step_input.scale).to_data()
        elif params.mode is not OutputMode.MIXED and isinstance(stored := facts.get(VersionData.PICTURE_REGIONS), dict):
            # The page keeps the pictures of Layout, so a stage after Cleanup reads their zones on the page made here
            placed = Regions.from_data(stored).scaled(step_input.scale)
            carried = Regions(zones=tuple(tones.raster.forward(zone) for zone in placed.zones))
            data[VersionData.PICTURE_REGIONS] = carried.scaled(1 / step_input.scale).to_data()
        if tones.evidence.picture_grid is not None:
            data[VersionData.PICTURE_GRID] = asdict(tones.evidence.picture_grid)

        data |= tones.raster.placement_data(step_input)
        transform = tones.raster.transform()

        write_png(result, target, facts=data)
        data.update(self._evidence(tones=tones))
        review = settle_review(data, ReviewReason.LOW_CONFIDENCE if tones.evidence.recovered else None, facts)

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
        if tones.evidence.check is not None:
            data[VersionData.SMOOTHING_CHECK] = asdict(tones.evidence.check)
        if tones.evidence.reconstruction is not None:
            data[VersionData.INK_RECONSTRUCTION] = asdict(tones.evidence.reconstruction)
        if tones.evidence.recovered:
            data[VersionData.RECOVERED_BLOCKS] = tones.evidence.recovered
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
        removed = tones.evidence.reconstruction is not None and tones.evidence.reconstruction.excluded_components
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
            unseparated = params.model_copy(update={'stain_strength': KEEP_STAINS, 'suppress_showthrough': False})
            reference = ScanTones(tones.raster, unseparated, page=tones.page, artwork=tones.artwork)
            return self._threshold(reference, step_input, enlargement, picture)[0]

        tones.evidence.recovered = recover_print(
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
            tones.evidence.threshold, ink = mask.otsu(
                selection if params.text_threshold else None, artwork=tones.artwork
            )
        elif isinstance(params, NeuralParams):
            source = gray if params.stain_strength != KEEP_STAINS else tones.corrected
            ink = mask.finish(
                predict(
                    source[area],
                    self.settings,
                    params.probability,
                    blend=params.blend_tiles,
                )
            )
        else:
            ink = mask.find(tones.artwork)

        if mask.unsmoothed is not None:
            tones.evidence.check = check_smoothing(
                original=mask.unsmoothed,
                smoothed=ink,
                picture=None if picture is None else picture[area],
                settings=self.settings,
                language=params.language,
            )
            if tones.evidence.check is not None and not tones.evidence.check.accepted:
                ink = mask.unsmoothed

        candidate = ink
        if params.suppress_showthrough:
            ink, tones.evidence.reconstruction = reconstruct(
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
            scan.evidence.picture_grid = grid

        picture = grid.paint(scan.gray.shape, pictures).astype(np.bool_)
        zones = [grid.inverse(zone).to_data() for zone in found]

        text_scan = scan
        if isolates_pictures(scan.params) and picture.any():
            # Detection may already have used the unmasked light field. Keep
            # that cache for artwork and estimate the text layer independently.
            artwork = np.asarray(picture[scan.area], dtype=np.uint8)
            text_scan = ScanTones(
                scan.raster,
                scan.params,
                page=scan.raster.isolated_page(artwork=artwork),
                artwork=artwork,
                evidence=scan.evidence,
            )

        text = InkMask.paint(ink=self._ink(text_scan, step_input, enlargement, picture))

        if not picture.any():
            return text, zones, pictures

        tones = scan.page if scan.params.original_pictures else scan.balanced
        if tones.ndim == COLOR_PLANES:
            picture, text = picture[..., np.newaxis], text[..., np.newaxis]

        return np.asarray(np.where(picture, tones, text), dtype=np.uint8), zones, pictures
