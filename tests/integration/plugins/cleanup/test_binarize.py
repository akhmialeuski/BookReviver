"""Tests for the cleanup.binarize processor, on pages drawn for the tests with the ground truth of their ink."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.errors import ConflictError, InvalidParametersError
from bookreviver.domain.geometry import EditorKind, Point, Rect, Regions, TransformKind, Zone, ZoneMode
from bookreviver.domain.images import ColorMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import ProcessorScope
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.density import FITTED_STAIN
from bookreviver.plugins.cleanup.despeckle import MAX_STRENGTH
from bookreviver.plugins.kit.base import COLOUR_FORMAT
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import StepInput
from tests.harness.images.cleanup_pages import (
    INK,
    PAPER,
    PICTURE_COLUMNS,
    PICTURE_ROWS,
    lit_unevenly,
    read_gray,
    run_step,
    text_ink,
    with_picture,
)
from tests.harness.images.runner import run_on
from tests.harness.images.samples import save

if TYPE_CHECKING:
    from pathlib import Path

    from numpy.typing import NDArray

    from bookreviver.core.plugins import Processor
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.ports.processing import StepOutput

PAGE_NAME: str = 'page.png'
# What a method has to reach on the page of uneven light, which a single threshold does not
MIN_F_MEASURE: float = 0.9
FIXED_THRESHOLD: int = 128
# How far the page is turned, and what the scan of the test was made at
SCAN_DPI: int = 300
OUTPUT_DPI: int = 600
MIDDLE_TONES: int = 20
METHODS_OFFERED: set[str] = {method.value for method in BinarizationMethod}
# The names of the parameters, and the methods the tests choose
METHOD: str = 'method'
MODE: str = 'mode'
WINDOW: str = 'window'
K: str = 'k'
OUTPUT_DPI_PARAM: str = 'output_dpi'
STAIN_STRENGTH: str = 'stain_strength'
STAIN_RGB: str = 'stain_rgb'
INK_RGB: str = 'ink_rgb'
ORIGINAL_PICTURES: str = 'original_pictures'
TWO_STAINS: str = 'two_stains'
SECOND_STAIN_RGB: str = 'second_stain_rgb'
STRENGTH: str = 'strength'
AMOUNT: str = 'amount'
FORMAT: str = 'format'
# The yellowed paper the pages of the stain tests are drawn on
YELLOWED_PAPER: tuple[int, int, int] = (245, 220, 160)
OTSU: BinarizationMethod = BinarizationMethod.OTSU
SAUVOLA: BinarizationMethod = BinarizationMethod.SAUVOLA
MIXED: OutputMode = OutputMode.MIXED
KEY_PATTERN: str = r'cleanup\.binarize'
# The words of a JSON Schema the form is checked through
DEFS: str = '$defs'
REF: str = '$ref'
ONE_OF: str = 'oneOf'
PROPERTIES: str = 'properties'
CONST: str = 'const'
# The fields each method of the form shows beside the ones every method has
WINDOW_FIELDS: dict[str, set[str]] = {
    'otsu': {'text_threshold'},
    'neural': {'probability', 'patch_batch', 'blend_tiles'},
    'sauvola': {'isolate_pictures', WINDOW, K},
    'wolf': {'isolate_pictures', WINDOW, K},
    'isauvola': {WINDOW, K},
    'gatos': {WINDOW, K},
    'nick': {'isolate_pictures', WINDOW, K},
    'su': {WINDOW},
    'bradley': {'isolate_pictures', WINDOW},
}
COMMON_FIELDS: set[str] = {
    MODE,
    STAIN_STRENGTH,
    'guard_text',
    'suppress_showthrough',
    'protect_faint_symbols',
    'illumination_span',
    'edge_ink',
    STAIN_RGB,
    'bound_stains',
    TWO_STAINS,
    SECOND_STAIN_RGB,
    'paper_rgb',
    INK_RGB,
    ORIGINAL_PICTURES,
    'picture_contours',
    'heron_pictures',
    'use_layout_pictures',
    'thickness',
    'smooth',
    'preserve_strokes',
    'verify_smoothing',
    'language',
    OUTPUT_DPI_PARAM,
    METHOD,
}
# The names of the work directories of the tests that run a step twice, and the frame the crop recorded
GLOBAL_DIR: str = 'global'
REMOVED_DIR: str = 'removed'
LEFT: str = 'left'
TOP: str = 'top'
WIDTH: str = 'width'
HEIGHT: str = 'height'
# A rectangle that covers the picture the search finds with room round it, which the user draws to remove it
REMOVED_ROWS: slice = slice(480, 740)
REMOVED_COLUMNS: slice = slice(100, 500)
DRAWN_ROWS: slice = slice(100, 200)
DRAWN_COLUMNS: slice = slice(100, 400)


def _f_measure(result: NDArray[np.uint8], truth: NDArray[np.bool_]) -> float:
    """Score the ink a step found against the ink that was drawn.

    :param result: The black and white page the step made.
    :type result: NDArray[np.uint8]
    :param truth: True where the page was drawn with ink.
    :type truth: NDArray[np.bool_]
    :returns: The F-measure of the ink pixels, the harmonic mean of precision and recall.
    :rtype: float
    """
    found = result == INK
    hits = float((found & truth).sum())
    precision = hits / max(float(found.sum()), 1.0)
    recall = hits / float(truth.sum())
    return 2 * precision * recall / (precision + recall) if hits else 0.0


def _rectangle(rows: slice, columns: slice, mode: ZoneMode) -> Regions:
    """Build the regions edit that holds one rectangle.

    :param rows: Rows the rectangle covers.
    :type rows: slice
    :param columns: Columns the rectangle covers.
    :type columns: slice
    :param mode: Whether it adds a picture or removes one.
    :type mode: ZoneMode
    :returns: The edit.
    :rtype: Regions
    """
    corners = (
        (columns.start, rows.start),
        (columns.stop, rows.start),
        (columns.stop, rows.stop),
        (columns.start, rows.stop),
    )
    return Regions(zones=(Zone(mode=mode, points=tuple(Point(x=x, y=y) for x, y in corners)),))


class TestStainSeparation:
    """Tests for optical density and protected picture zones."""

    def test_stain_suppression_separates_brown_dirt_from_gray_ink(self, fx_binarize: Processor, tmp_path: Path) -> None:
        """Draw marks of equal brightness, compare defaults and suppression, then check a protected picture.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Output directory.
        :type tmp_path: Path
        """
        scan = Image.new('RGB', (600, 800), YELLOWED_PAPER)
        stain = (180, 80, 35)
        stroke = (105, 105, 105)
        scan.paste(stain, (40, 50, 45, 55))
        scan.paste(stroke, (60, 50, 65, 55))
        scan.paste(stain, (150, 150, 155, 155))
        image = save(image=scan, path=tmp_path / PAGE_NAME)
        original = run_step(processor=fx_binarize, image=image, workdir=tmp_path)
        assert original.image is not None
        before = read_gray(path=original.image)
        expect(before[52, 42] == before[52, 62] == INK)
        output = run_step(
            processor=fx_binarize,
            image=image,
            workdir=tmp_path,
            params={MODE: MIXED, STAIN_STRENGTH: FITTED_STAIN},
            edit=_rectangle(DRAWN_ROWS, DRAWN_COLUMNS, ZoneMode.ADD),
        )
        assert output.image is not None
        after = read_gray(path=output.image)
        expect(after[52, 42] == PAPER)
        expect(after[52, 62] == INK)
        expect(INK < after[152, 152] < PAPER)
        assert_expectations()

    @pytest.mark.parametrize('sample', ['#888888', 'brown', '#11223Z'])
    def test_invalid_stain_reference_is_rejected(self, fx_binarize: Processor, sample: str) -> None:
        """Reject neutral and malformed reference colours.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param sample: Invalid reference.
        :type sample: str
        """
        with pytest.raises(InvalidParametersError):
            fx_binarize.validate_params({STAIN_RGB: sample})

    def test_two_stains_cross_a_dotted_letter(self, fx_binarize: Processor, tmp_path: Path) -> None:
        """Compare the whole page with its ink mask, including a dot on both stains.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        expected = np.full((320, 240), PAPER, dtype=np.uint8)
        expected[245:249, 118:122] = INK
        expected[253:285, 118:122] = INK
        # Each absorber multiplies reflectance independently in the regularised RGB space.
        scan = np.full((*expected.shape, 3), PAPER + 1, dtype=np.int32)
        scan[expected == INK] //= 2
        scan[240:260] //= [2, 4, 8]
        scan[:, 114:126] //= [8, 2, 4]
        source = save(image=Image.fromarray((scan - 1).astype(np.uint8)), path=tmp_path / PAGE_NAME)
        output = run_step(
            fx_binarize,
            source,
            tmp_path,
            {
                METHOD: SAUVOLA,
                STAIN_STRENGTH: FITTED_STAIN,
                TWO_STAINS: True,
                INK_RGB: '#7F7F7F',
                STAIN_RGB: '#7F3F1F',
                SECOND_STAIN_RGB: '#1F7F3F',
                'illumination_span': 41,
            },
        )
        assert output.image is not None
        np.testing.assert_array_equal(read_gray(output.image), expected)

    def test_ink_crossing_a_blue_stain_is_continuous(self, fx_binarize: Processor, tmp_path: Path) -> None:
        """Draw a calibrated stain over a faint stroke, separate them, and verify the entire ink mask.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        page = np.full((800, 600, 3), PAPER, dtype=np.uint8)
        page[390:400, 80:520] = (63, 127, 223)
        page[300:500, 298:302] = 127
        page[390:400, 298:302] = (31, 63, 111)
        source = save(image=Image.fromarray(page), path=tmp_path / PAGE_NAME)
        output = run_step(
            processor=fx_binarize,
            image=source,
            workdir=tmp_path,
            params={STAIN_STRENGTH: FITTED_STAIN, STAIN_RGB: '#3F7FDF'},
        )
        assert output.image is not None
        expected = np.full(page.shape[:2], PAPER, dtype=np.uint8)
        expected[300:500, 298:302] = INK
        np.testing.assert_array_equal(read_gray(path=output.image), expected)

    @pytest.mark.parametrize('ink', ['#FFFFFF', '#7F3F1F', '#3F0F03'])
    def test_collinear_ink_and_stain_are_rejected(self, fx_binarize: Processor, ink: str) -> None:
        """Reject white, identical and doubled stain densities before the batch starts.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param ink: Reference with no independent colour information.
        :type ink: str
        """
        with pytest.raises(InvalidParametersError):
            fx_binarize.validate_params({INK_RGB: ink, STAIN_RGB: '#7F3F1F'})

    def test_ochre_ink_survives_a_brown_stain(self, fx_binarize: Processor, tmp_path: Path) -> None:
        """Recover every coloured stroke pixel, including the overlap of two calibrated absorbers.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        page = np.full((800, 600, 3), PAPER, dtype=np.uint8)
        page[390:400, 80:520] = (127, 63, 31)
        page[300:500, 298:302] = (127, 95, 31)
        # Reflectances multiply in the overlap, using the same one-count black offset as the scanner model.
        page[390:400, 298:302] = (63, 23, 3)
        source = save(image=Image.fromarray(page), path=tmp_path / PAGE_NAME)
        output = run_step(
            processor=fx_binarize,
            image=source,
            workdir=tmp_path,
            params={STAIN_STRENGTH: FITTED_STAIN, STAIN_RGB: '#7F3F1F', INK_RGB: '#7F5F1F'},
        )
        assert output.image is not None
        expected = np.full(page.shape[:2], PAPER, dtype=np.uint8)
        expected[300:500, 298:302] = INK
        np.testing.assert_array_equal(read_gray(path=output.image), expected)

    @pytest.mark.parametrize('amount', [-1, 0, 1])
    def test_mixed_halftone_survives_ink_steps_and_manual_exclusions(
        self, fx_binarize: Processor, fx_despeckle: Processor, fx_thickness: Processor, tmp_path: Path, amount: int
    ) -> None:
        """Verify black dots, stroke edges and the valid text inside a hole in a protected picture.

        :param fx_binarize: Mixed output processor.
        :type fx_binarize: Processor
        :param fx_despeckle: Dust removal processor.
        :type fx_despeckle: Processor
        :param fx_thickness: Stroke processor.
        :type fx_thickness: Processor
        :param tmp_path: Output folder.
        :type tmp_path: Path
        :param amount: Shrink, preserve or grow strokes.
        :type amount: int
        """
        pixels = np.full((800, 600, 3), PAPER, dtype=np.uint8)
        pixels[DRAWN_ROWS, DRAWN_COLUMNS] = (215, 193, 125)
        pixels[120, 120] = INK
        pixels[140:150, 130:140] = INK
        pixels[140:150, 95:100] = INK
        pixels[110:190, 200:300] = PAPER
        pixels[150, 250] = INK
        pixels[250:550:30, 60:540] = INK
        source = save(image=Image.fromarray(pixels), path=tmp_path / PAGE_NAME)
        add = _rectangle(DRAWN_ROWS, DRAWN_COLUMNS, ZoneMode.ADD)
        exclude = _rectangle(slice(110, 189), slice(200, 299), ZoneMode.REMOVE)
        mixed = run_step(
            fx_binarize,
            source,
            tmp_path,
            {MODE: MIXED, ORIGINAL_PICTURES: True},
            edit=Regions(zones=add.zones + exclude.zones),
        )
        assert mixed.image is not None
        cleaned = run_step(fx_despeckle, mixed.image, tmp_path, {STRENGTH: MAX_STRENGTH}, facts=mixed.data)
        assert cleaned.image is not None
        assert cleaned.mask is not None
        mask = read_gray(cleaned.mask)
        expect(mask[120, 120] == INK)
        expect(mask[150, 250] == PAPER)
        changed = run_step(fx_thickness, cleaned.image, tmp_path, {AMOUNT: amount}, facts=cleaned.data)
        assert changed.image is not None
        with Image.open(changed.image) as image:
            np.testing.assert_array_equal(np.asarray(image)[DRAWN_ROWS, 100:200], pixels[DRAWN_ROWS, 100:200])
        assert_expectations()

    @pytest.mark.parametrize('scale', [1.0, 0.5])
    def test_picture_coordinates_follow_output_dpi_and_preview_scale(
        self, fx_binarize: Processor, tmp_path: Path, scale: float
    ) -> None:
        """Verify the saved polygons are in full output pixels, including on a preview.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        :param scale: Ratio of the input image to the full scan.
        :type scale: float
        """
        width, height = 600, 800
        scan = Image.new('L', (round(width * scale), round(height * scale)), PAPER)
        source = save(image=scan, path=tmp_path / PAGE_NAME)
        drawn = _rectangle(DRAWN_ROWS, DRAWN_COLUMNS, ZoneMode.ADD)
        out = run_step(
            fx_binarize,
            source,
            tmp_path,
            {MODE: MIXED, OUTPUT_DPI_PARAM: OUTPUT_DPI},
            edit=drawn,
            scale=scale,
            facts={VersionData.DPI: SCAN_DPI, VersionData.WIDTH_PX: width, VersionData.HEIGHT_PX: height},
        )
        factor = OUTPUT_DPI / SCAN_DPI if scale == 1 else 1.0
        assert out.data[VersionData.PICTURE_REGIONS] == drawn.scaled(factor).to_data()

    def test_original_picture_pixels_survive_stain_removal(self, fx_binarize: Processor, tmp_path: Path) -> None:
        """Compare a protected gradient with the input pixel for pixel after stain separation.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        pixels = np.full((800, 600, 3), YELLOWED_PAPER, dtype=np.uint8)
        pixels[DRAWN_ROWS, DRAWN_COLUMNS, 0] = np.arange(300).astype(np.uint8)
        source = save(image=Image.fromarray(pixels), path=tmp_path / PAGE_NAME)
        output = run_step(
            processor=fx_binarize,
            image=source,
            workdir=tmp_path,
            params={MODE: MIXED, STAIN_STRENGTH: FITTED_STAIN, ORIGINAL_PICTURES: True},
            edit=_rectangle(DRAWN_ROWS, DRAWN_COLUMNS, ZoneMode.ADD),
        )
        assert output.image is not None
        with Image.open(output.image) as result:
            np.testing.assert_array_equal(
                np.asarray(result)[DRAWN_ROWS, DRAWN_COLUMNS], pixels[DRAWN_ROWS, DRAWN_COLUMNS]
            )


class TestBinarize:
    """Tests for Binarize."""

    def test_spec_is_the_first_step_of_the_cleanup_stage_with_the_regions_editor(self, fx_binarize: Processor) -> None:
        """Verify the spec: the key, the stage, the page scope and the editor of the picture zones.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        """
        spec = fx_binarize.spec
        expect(spec.key == KEY_PATTERN.replace('\\', ''))
        expect(spec.stage is Stage.CLEANUP)
        expect(spec.scope is ProcessorScope.PAGE)
        expect(spec.editor is EditorKind.REGIONS)
        assert_expectations()

    def test_form_offers_every_method_and_each_shows_only_its_own_fields(self, fx_binarize: Processor) -> None:
        """Verify the schema is a ``oneOf`` over the methods that lists the fields of each.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        """
        schema = fx_binarize.spec.parameters
        definitions = schema[DEFS]
        options = [definitions[option[REF].rsplit('/', 1)[1]][PROPERTIES] for option in schema[ONE_OF]]
        fields = {properties[METHOD][CONST]: set(properties) for properties in options}
        offered = set(fields)
        expect(offered == METHODS_OFFERED)
        for properties in options:
            expect(properties[INK_RGB][FORMAT] == COLOUR_FORMAT)
            expect(properties[STAIN_RGB][FORMAT] == COLOUR_FORMAT)
        for method, extra in WINDOW_FIELDS.items():
            expect(fields[method] == COMMON_FIELDS | extra)
        assert_expectations()

    def test_the_default_parameters_are_sauvola_with_a_window_of_41_and_k_of_0_2(self, fx_binarize: Processor) -> None:
        """Verify a step made from the defaults alone is the method the page is best served by.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        """
        params = fx_binarize.validate_params({})
        expect(params[METHOD] == SAUVOLA)
        expect((params[WINDOW], params[K]) == (41, 0.2))
        expect(params[MODE] == OutputMode.BW)
        assert_expectations()

    @pytest.mark.parametrize(
        'raw',
        [
            {METHOD: 'neural', 'probability': 1.1},
            {METHOD: OTSU, K: 0.3},
            {METHOD: SAUVOLA, WINDOW: 2},
            {OUTPUT_DPI_PARAM: 50},
        ],
        ids=['invalid-probability', 'otsu-has-no-k', 'window-too-small', 'resolution-too-low'],
    )
    def test_parameters_that_do_not_fit_the_method_are_refused(
        self, fx_binarize: Processor, raw: dict[str, object]
    ) -> None:
        """Verify a method that is not offered, a field the method lacks and a value out of range are all errors.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param raw: The parameters that do not fit.
        :type raw: dict[str, object]
        """
        with pytest.raises(InvalidParametersError, match=KEY_PATTERN):
            fx_binarize.validate_params(raw)

    def test_sauvola_keeps_the_ink_of_a_page_lit_unevenly_where_a_fixed_threshold_does_not(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify Sauvola reaches an F-measure of 0.9 against the ground truth, and a fixed threshold does not.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        truth = text_ink()
        scan = lit_unevenly(truth)
        image = save(Image.fromarray(scan), tmp_path / PAGE_NAME)
        output = run_step(fx_binarize, image, tmp_path, {METHOD: SAUVOLA})
        assert output.image is not None
        fixed = np.where(scan < FIXED_THRESHOLD, INK, PAPER).astype(np.uint8)
        expect(_f_measure(read_gray(output.image), truth) >= MIN_F_MEASURE)
        expect(_f_measure(fixed, truth) < MIN_F_MEASURE)
        expect(output.color_mode is ColorMode.BILEVEL)
        assert_expectations()

    @pytest.mark.parametrize('method', sorted(METHODS_OFFERED - {OTSU, BinarizationMethod.NEURAL.value}))
    def test_every_local_method_beats_the_one_threshold_of_otsu_on_the_page_lit_unevenly(
        self, fx_binarize: Processor, tmp_path: Path, method: str
    ) -> None:
        """Verify the neighbourhood methods that Doxa gives work on the page, and do better than Otsu does.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param method: The method under test.
        :type method: str
        """
        truth = text_ink()
        image = save(Image.fromarray(lit_unevenly(truth)), tmp_path / PAGE_NAME)
        (tmp_path / GLOBAL_DIR).mkdir()
        local = run_step(fx_binarize, image, tmp_path, {METHOD: method})
        global_ = run_step(fx_binarize, image, tmp_path / GLOBAL_DIR, {METHOD: OTSU})
        assert local.image is not None
        assert global_.image is not None
        expect(_f_measure(read_gray(local.image), truth) > _f_measure(read_gray(global_.image), truth))
        expect(local.data[VersionData.METHOD] == method)
        assert_expectations()

    def test_otsu_records_its_threshold_and_a_local_method_does_not(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify the one threshold of Otsu is in the data of the version, since it is the one a page has.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = save(Image.fromarray(lit_unevenly(text_ink())), tmp_path / PAGE_NAME)
        otsu = run_step(fx_binarize, image, tmp_path, {METHOD: OTSU})
        local = run_step(fx_binarize, image, tmp_path, {METHOD: SAUVOLA})
        expect(0 < otsu.data[VersionData.THRESHOLD] < PAPER)
        expect(VersionData.THRESHOLD not in local.data)
        assert_expectations()

    def test_thickness_makes_the_strokes_thinner_below_zero_and_thicker_above(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify the ink grows with the slider, which is the shift of the threshold ScanTailor has.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = save(Image.fromarray(lit_unevenly(text_ink())), tmp_path / PAGE_NAME)
        ink = []
        for thickness in (-30, 0, 30):
            output = run_step(fx_binarize, image, tmp_path, {'thickness': thickness})
            assert output.image is not None
            ink.append(int((read_gray(output.image) == INK).sum()))
        assert ink[0] < ink[1] < ink[2]

    def test_smoothing_rounds_the_edges_without_losing_the_letters(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify a smoothed page still scores as the ground truth does.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        truth = text_ink()
        image = save(Image.fromarray(lit_unevenly(truth)), tmp_path / PAGE_NAME)
        output = run_step(fx_binarize, image, tmp_path, {'smooth': True})
        assert output.image is not None
        assert _f_measure(read_gray(output.image), truth) >= MIN_F_MEASURE

    def test_output_resolution_enlarges_a_black_and_white_page_and_records_the_scale(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify a page of 300 dpi made at 600 is twice the size, with the scale in its transform and the new dpi.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        scan = lit_unevenly(text_ink())
        image = save(Image.fromarray(scan), tmp_path / PAGE_NAME)

        height, width = scan.shape
        facts: MetadataMap = {VersionData.DPI: SCAN_DPI, VersionData.WIDTH_PX: width, VersionData.HEIGHT_PX: height}

        output = run_step(fx_binarize, image, tmp_path, {OUTPUT_DPI_PARAM: OUTPUT_DPI}, facts=facts)

        assert output.image is not None
        expect(read_gray(output.image).shape == (2 * height, 2 * width))
        expect(output.transform.kind is TransformKind.SCALE)
        expect(output.transform.to_output(Point(x=10, y=20)) == Point(x=20, y=40))
        expect(output.data[VersionData.DPI] == OUTPUT_DPI)

        with Image.open(output.image) as page:
            expect(page.info['dpi'] == pytest.approx((OUTPUT_DPI, OUTPUT_DPI), abs=0.02))

        expect((output.data[VersionData.SOURCE_WIDTH_PX], output.data[VersionData.SOURCE_HEIGHT_PX]) == (width, height))
        assert_expectations()

    def test_a_page_of_unknown_resolution_and_a_preview_are_not_enlarged(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify the factor is only worked out from a known resolution, and a preview is made at the size it reads.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        scan = lit_unevenly(text_ink())
        image = save(Image.fromarray(scan), tmp_path / PAGE_NAME)
        height, width = scan.shape
        sized: MetadataMap = {VersionData.WIDTH_PX: width, VersionData.HEIGHT_PX: height}
        unknown = run_step(fx_binarize, image, tmp_path, {OUTPUT_DPI_PARAM: OUTPUT_DPI}, facts=sized)
        preview = run_step(
            fx_binarize,
            image,
            tmp_path,
            {OUTPUT_DPI_PARAM: OUTPUT_DPI},
            facts={**sized, VersionData.DPI: SCAN_DPI},
            scale=0.5,
        )
        assert unknown.image is not None
        assert preview.image is not None
        expect(read_gray(unknown.image).shape == scan.shape)
        expect(read_gray(preview.image).shape == scan.shape)
        expect(unknown.transform.kind is TransformKind.IDENTITY)
        assert_expectations()

    @pytest.mark.parametrize(MODE, [OutputMode.GRAY, OutputMode.COLOR])
    def test_gray_and_colour_modes_level_the_light_and_keep_the_tones(
        self, fx_binarize: Processor, tmp_path: Path, mode: OutputMode
    ) -> None:
        """Verify the paper at both corners comes out as bright, and the page is not made black and white.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param mode: The mode under test.
        :type mode: OutputMode
        """
        scan = lit_unevenly(text_ink())
        image = save(Image.fromarray(scan), tmp_path / PAGE_NAME)
        output = run_step(fx_binarize, image, tmp_path, {MODE: mode})
        assert output.image is not None
        leveled = read_gray(output.image)
        margin = np.s_[10:40, 10:40], np.s_[-40:-10, -40:-10]
        lit, dark = (float(np.median(leveled[corner])) for corner in margin)
        expect(float(np.median(scan[margin[0]])) - float(np.median(scan[margin[1]])) > 3 * MIDDLE_TONES)
        expect(abs(lit - dark) < MIDDLE_TONES)
        expect(output.color_mode is ColorMode.GRAY)
        assert_expectations()

    def test_mixed_mode_keeps_the_picture_in_tones_and_makes_the_text_black_and_white(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify the picture zone is found by itself, stays gray, and the text round it is ink or paper only.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = save(Image.fromarray(with_picture(lit_unevenly(text_ink()))), tmp_path / PAGE_NAME)
        output = run_step(fx_binarize, image, tmp_path, {MODE: MIXED})
        assert output.image is not None
        page = read_gray(output.image)
        picture = page[PICTURE_ROWS, PICTURE_COLUMNS]
        text = page[: PICTURE_ROWS.start - 20]
        expect(len(np.unique(picture)) > MIDDLE_TONES)
        expect(set(np.unique(text)) == {INK, PAPER})
        expect(output.color_mode is ColorMode.GRAY)
        expect(len(output.data[VersionData.ZONES]) == 1)
        expect(output.data[VersionData.PICTURE_REGIONS] == {Regions.ZONES_KEY: output.data[VersionData.ZONES]})
        assert_expectations()

    def test_mixed_mode_of_a_page_with_no_picture_is_black_and_white(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify no zone is found in text, and the page is then bilevel as a black and white one is.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = save(Image.fromarray(lit_unevenly(text_ink())), tmp_path / PAGE_NAME)
        output = run_step(fx_binarize, image, tmp_path, {MODE: MIXED})
        expect(output.color_mode is ColorMode.BILEVEL)
        expect(output.data[VersionData.ZONES] == [])
        assert_expectations()

    def test_a_zone_drawn_over_the_text_keeps_it_in_tones_and_a_zone_removed_makes_the_picture_text(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify the regions edit changes the result: the user adds a zone the search missed and removes one it found.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        image = save(Image.fromarray(with_picture(lit_unevenly(text_ink()))), tmp_path / PAGE_NAME)
        added = run_step(
            fx_binarize, image, tmp_path, {MODE: MIXED}, edit=_rectangle(DRAWN_ROWS, DRAWN_COLUMNS, ZoneMode.ADD)
        )
        (tmp_path / REMOVED_DIR).mkdir()
        removed = run_step(
            fx_binarize,
            image,
            tmp_path / REMOVED_DIR,
            {MODE: MIXED},
            edit=_rectangle(REMOVED_ROWS, REMOVED_COLUMNS, ZoneMode.REMOVE),
        )
        assert added.image is not None
        assert removed.image is not None
        expect(len(np.unique(read_gray(added.image)[DRAWN_ROWS, DRAWN_COLUMNS])) > len({INK, PAPER}))
        expect(set(np.unique(read_gray(removed.image))) == {INK, PAPER})
        assert_expectations()

    def test_the_frame_of_the_crop_becomes_the_content_frame_of_the_cleaned_page(
        self, fx_binarize: Processor, tmp_path: Path
    ) -> None:
        """Verify the frame the crop found is moved by its margin into the pixels of the cropped page, and scaled.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        scan = lit_unevenly(text_ink())
        height, width = scan.shape
        frame = {LEFT: 500.0, TOP: 900.0, WIDTH: width - 80.0, HEIGHT: height - 120.0}
        facts: MetadataMap = {VersionData.FRAME: frame, VersionData.WIDTH_PX: width, VersionData.HEIGHT_PX: height}
        image = save(Image.fromarray(scan), tmp_path / PAGE_NAME)
        output = run_step(fx_binarize, image, tmp_path, facts=facts)
        expect(
            output.data[VersionData.CONTENT_FRAME]
            == {LEFT: 40.0, TOP: 60.0, WIDTH: width - 80.0, HEIGHT: height - 120.0}
        )
        assert_expectations()

    def test_a_step_with_no_image_is_an_error(self, fx_binarize: Processor, tmp_path: Path) -> None:
        """Verify a step that reads an image fails with the key of the processor when it is given none.

        :param fx_binarize: The processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        step_input = StepInput(image=None, params=fx_binarize.validate_params({}), workdir=tmp_path)
        with pytest.raises(ConflictError, match=KEY_PATTERN):
            fx_binarize.run(step_input)


def _paper_with_exclusion(source: Path, scale: float) -> StepOutput:
    """Apply an exclusion after selecting a picture in Layout.

    :param source: Input raster inside the work directory.
    :type source: Path
    :param scale: Preview or full resolution.
    :type scale: float
    :returns: Paper output with ordered regions.
    :rtype: StepOutput
    """
    block = Block(BlockKind.PICTURE, Rect(left=20, top=20, width=140, height=140), 1)
    manual = Regions.from_data({'blocks': [{'kind': block.kind, 'rect': block.rect.to_data()}], 'zones': []})
    layout = run_on(Layout(), source, source.parent, edit=manual, scale=scale)

    hole = Block(BlockKind.TEXT, Rect(left=40, top=40, width=80, height=80), 1).zone().to_data()
    hole['mode'] = 'remove'
    excluded = Regions.from_data({'zones': [hole]})
    return run_on(Paper(), source, source.parent, edit=excluded, facts=layout.data, scale=scale)


@pytest.mark.parametrize('scale', [1.0, 0.5])
def test_mixed_mode_inherits_ordered_layout_and_paper_edits(tmp_path: Path, scale: float) -> None:
    """Keep the restored selection at both preview and enlarged output resolution.

    :param tmp_path: Page work directory.
    :type tmp_path: Path
    :param scale: Preview or full resolution.
    :type scale: float
    """
    source = tmp_path / 'mixed.png'
    colour = (126, 65, 38)
    size = 200
    Image.new('RGB', (round(size * scale), round(size * scale)), colour).save(source)
    paper = _paper_with_exclusion(source, scale)
    assert paper.image is not None

    patch = Regions(zones=(Block(BlockKind.PICTURE, Rect(left=60, top=60, width=20, height=20), 1).zone(),))
    facts = {**paper.data, VersionData.DPI: 300, VersionData.WIDTH_PX: size, VersionData.HEIGHT_PX: size}
    params = {'mode': 'mixed', 'method': 'otsu', 'original_pictures': True, 'output_dpi': 600, 'heron_pictures': True}
    # An unconfigured detector would fail if the explicitly selected regions were discarded.
    out = run_on(Binarize(), paper.image, tmp_path, params, edit=patch, facts=facts, scale=scale)

    inherited = Regions.from_data(paper.data[VersionData.PICTURE_REGIONS])
    full = Regions(zones=inherited.zones + patch.zones)
    factor = 2 if scale == 1 else 1

    assert out.data[VersionData.PICTURE_REGIONS] == full.scaled(factor).to_data()
    assert out.data[VersionData.ZONES] == inherited.to_data()['zones']
    assert out.image is not None

    with Image.open(out.image) as page:
        position = round(30 * factor * scale)
        assert page.getpixel((position, position)) == colour
        hole_pixel = round(100 * factor * scale)
        assert page.getpixel((hole_pixel, hole_pixel)) in {(0, 0, 0), (255, 255, 255)}


def test_mixed_mode_respects_an_empty_layout(tmp_path: Path) -> None:
    """Leave a deliberately empty layout empty without invoking a second model.

    :param tmp_path: Page work directory.
    :type tmp_path: Path
    """
    source = tmp_path / 'empty.png'
    Image.new('RGB', (100, 100), 'lightblue').save(source)
    layout = run_on(Layout(), source, tmp_path, edit=Regions(blocks=()))

    out = run_on(Binarize(), source, tmp_path, {'mode': 'mixed', 'heron_pictures': True}, facts=layout.data)

    assert out.data[VersionData.ZONES] == []


@pytest.mark.parametrize('scale', [0.5, 1.0])
@pytest.mark.parametrize('restricted', [False, True])
def test_otsu_excludes_pictures_and_margins_from_its_histogram(
    tmp_path: Path, scale: float, *, restricted: bool
) -> None:
    """Preserve faded type next to a darker plate and outside the measurement frame.

    :param tmp_path: Test working folder.
    :type tmp_path: Path
    :param scale: Preview or full resolution.
    :type scale: float
    :param restricted: Whether to measure just the text area.
    :type restricted: bool
    """
    source = tmp_path / 'faint.png'
    scan = Image.new('L', (200, 200), 240)

    scan.paste(30, (0, 0, 100, 200))
    scan.paste(30, (100, 0, 200, 50))
    scan.paste(180, (110, 80, 190, 90))
    scan.paste(180, (110, 170, 190, 180))

    scan.resize((round(200 * scale), round(200 * scale)), Image.Resampling.NEAREST).save(source)

    plate = Block(BlockKind.PICTURE, Rect(left=0, top=0, width=100, height=200), 1)

    facts: dict[str, object] = {
        VersionData.CONTENT_FRAME: Rect(left=0, top=50, width=200, height=100).to_data(),
        VersionData.BLOCKS: [],
        VersionData.PICTURE_REGIONS: Regions(zones=(plate.zone(),)).to_data(),
    }

    params = {
        'mode': 'mixed',
        'method': 'otsu',
        'text_threshold': restricted,
        'smooth': False,
        'original_pictures': True,
    }

    result = run_on(Binarize(), source, tmp_path, params, facts=facts, scale=scale)

    assert result.data[VersionData.THRESHOLD] == (180 if restricted else 30)
    assert result.image is not None
    with Image.open(result.image) as image:
        assert image.getpixel((0, 0)) == 30
        for y in (84, 174):
            assert image.getpixel((round(130 * scale), round(y * scale))) == (0 if restricted else 255)


@pytest.mark.parametrize('method', ['sauvola', 'wolf', 'nick', 'bradley'])
@pytest.mark.parametrize('span', [0, 31])
def test_local_picture_isolation(tmp_path: Path, method: str, span: int) -> None:
    """Keep the same faded letters beside a dark or light artwork panel after smoothing.

    :param tmp_path: Image folder.
    :type tmp_path: Path
    :param method: Local threshold algorithm.
    :type method: str
    :param span: Optional illumination correction window.
    :type span: int
    """
    source = tmp_path / 'plate.png'
    plate = Block(BlockKind.PICTURE, Rect(left=0, top=0, width=90, height=320), None)
    facts = {VersionData.BLOCKS.value: [], VersionData.PICTURE_REGIONS.value: Regions(zones=(plate.zone(),)).to_data()}
    params = {
        'method': method,
        'isolate_pictures': True,
        'mode': 'mixed',
        'window': 41,
        'original_pictures': True,
        'illumination_span': span,
    }

    texts = []
    for value in (10, 255):
        scan = Image.new('L', (290, 320), 230)
        scan.paste(value, (0, 0, 90, 320))
        scan.paste(130, (90, 40, 95, 280))
        scan.paste(130, (90, 26, 95, 31))
        scan.save(source)

        output = run_on(Binarize(), source, tmp_path, params, facts=facts)

        assert output.image is not None
        with Image.open(output.image) as page:
            pixels = np.asarray(page.convert('L'))
            np.testing.assert_array_equal(pixels[:, :90], value)
            texts.append(pixels[:, 90:])

    np.testing.assert_array_equal(texts[0], texts[1])
    assert texts[0][28, 2] == 0
    assert texts[0][160, 2] == 0
