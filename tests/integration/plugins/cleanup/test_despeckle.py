"""Tests for the cleanup.despeckle processor, on lines of letters with dots drawn for the tests."""

import re
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.errors import ConflictError, InvalidParametersError
from bookreviver.domain.geometry import Rect, Regions, Zone, ZoneMode
from bookreviver.domain.images import ColorMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import ProcessorScope, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.despeckle import (
    MAX_STRENGTH,
    NARROW_SIDE_REACH,
    Despeckle,
    DespeckleParams,
    SpeckFinder,
    is_mark,
)
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.models import NOT_CONFIGURED
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.cleanup_pages import INK, PAPER, marks_line, read_gray, run_step
from tests.harness.images.runner import run_on
from tests.harness.images.samples import save
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

if TYPE_CHECKING:
    from bookreviver.core.plugins import Processor
    from bookreviver.domain.metadata import MetadataMap

PAGE_NAME: str = 'page.png'
KEY_PATTERN: str = r'cleanup\.despeckle'
STRENGTH: str = 'strength'
SIDE_REACH: str = 'side_reach'
PROTECT: str = 'protect_diacritics'
PROTECT_SYMBOLS: str = 'protect_symbols'
MAX_AREA_MM2: str = 'max_area_mm2'
# A speck of dust in the margin, far from every letter, as rows then columns, and its side in pixels
DUST_AT: tuple[int, int] = (60, 560)
DUST_SIDE_PX: int = 3
# A black speck inside a gray picture, whose tones are not ink
PICTURE_TONE: int = 90
# The gray level that splits the clean scan into ink and paper
INK_THRESHOLD: int = 128


def _paint_dust(page: np.ndarray, *, side: int = DUST_SIDE_PX) -> None:
    """Draw a speck of dust in the margin of a page.

    :param page: The samples of the page, changed.
    :type page: np.ndarray
    :param side: Side of the speck in pixels.
    :type side: int
    """
    top, left = DUST_AT
    page[top : top + side, left : left + side] = INK


class TestDespeckle:
    """Tests for Despeckle."""

    def test_narrow_side_protection_spares_the_dots_but_removes_dust_between_letters(
        self, fx_despeckle: Processor, tmp_path: Path
    ) -> None:
        """Draw dust beside a stem, narrow the protection, and check the marks and removal mask.

        :param fx_despeckle: Processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Output directory.
        :type tmp_path: Path
        """
        line, dots = marks_line()
        row = line.shape[0] // 2
        gap = (dots[0][1] + dots[1][1]) // 2
        line[row, gap] = INK
        image = save(image=Image.fromarray(line), path=tmp_path / PAGE_NAME)
        output = run_step(
            processor=fx_despeckle,
            image=image,
            workdir=tmp_path,
            params={STRENGTH: MAX_STRENGTH, SIDE_REACH: NARROW_SIDE_REACH},
        )
        assert output.image is not None
        assert output.mask is not None
        cleaned = read_gray(path=output.image)
        expect(all(cleaned[dot] == INK for dot in dots))
        expect(cleaned[row, gap] == PAPER)
        expect(read_gray(path=output.mask)[row, gap] == PAPER)
        expect(output.data[VersionData.SPECKS] == 1)
        assert_expectations()

    def test_spec_is_a_step_of_the_cleanup_stage_that_writes_an_image_and_a_mask(self, fx_despeckle: Processor) -> None:
        """Verify the spec: the key, the stage, the page scope and the outputs.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        """
        spec = fx_despeckle.spec
        expect(spec.key == 'cleanup.despeckle')
        expect(spec.stage is Stage.CLEANUP)
        expect(spec.scope is ProcessorScope.PAGE)
        expect(spec.outputs == {VersionOutput.IMAGE, VersionOutput.MASK})
        assert_expectations()

    @pytest.mark.parametrize('raw', [{STRENGTH: 0}, {STRENGTH: 4}, {'size': 3}], ids=['below', 'above', 'unknown'])
    def test_strength_out_of_range_and_unknown_parameters_are_refused(
        self, fx_despeckle: Processor, raw: dict[str, int]
    ) -> None:
        """Verify the strength is 1 to 3 and a misspelt parameter is an error.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param raw: The parameters that do not fit.
        :type raw: dict[str, int]
        """
        with pytest.raises(InvalidParametersError, match=KEY_PATTERN):
            fx_despeckle.validate_params(raw)

    def test_the_dots_of_i_and_yo_survive_the_strongest_setting_when_they_are_protected(
        self, fx_despeckle: Processor, tmp_path: Path
    ) -> None:
        """Verify strength 3 with the protection on keeps every dot over a stem, and still removes dust in the margin.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        line, dots = marks_line()
        _paint_dust(line)
        image = save(Image.fromarray(line), tmp_path / PAGE_NAME)
        output = run_step(fx_despeckle, image, tmp_path, {STRENGTH: MAX_STRENGTH, PROTECT: True})
        assert output.image is not None
        cleaned = read_gray(output.image)
        expect(all(cleaned[row, column] == INK for row, column in dots))
        expect(cleaned[DUST_AT] == PAPER)
        expect(output.data[VersionData.SPECKS] == 1)
        assert_expectations()

    def test_the_same_setting_takes_the_dots_when_the_protection_is_off(
        self, fx_despeckle: Processor, tmp_path: Path
    ) -> None:
        """Verify the dots are as small as dust, which is why the protection exists.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        line, dots = marks_line()
        image = save(Image.fromarray(line), tmp_path / PAGE_NAME)
        output = run_step(fx_despeckle, image, tmp_path, {STRENGTH: MAX_STRENGTH, PROTECT: False})
        assert output.image is not None
        cleaned = read_gray(output.image)
        expect(all(cleaned[row, column] == PAPER for row, column in dots))
        expect(output.data[VersionData.SPECKS] == len(dots))
        assert_expectations()

    def test_a_careful_setting_leaves_what_an_aggressive_one_takes(
        self, fx_despeckle: Processor, tmp_path: Path
    ) -> None:
        """Verify the strength is a size: a speck of 3 pixels goes at strength 3 and stays at strength 1.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        line, _ = marks_line()
        _paint_dust(line, side=DUST_SIDE_PX)
        image = save(Image.fromarray(line), tmp_path / PAGE_NAME)
        careful = run_step(fx_despeckle, image, tmp_path, {STRENGTH: 1})
        assert careful.image is not None
        careful_dust = read_gray(careful.image)[DUST_AT]
        aggressive = run_step(fx_despeckle, image, tmp_path, {STRENGTH: MAX_STRENGTH})
        assert aggressive.image is not None
        expect(careful_dust == INK)
        expect(read_gray(aggressive.image)[DUST_AT] == PAPER)
        assert_expectations()

    def test_the_mask_marks_what_was_removed_and_nothing_else(self, fx_despeckle: Processor, tmp_path: Path) -> None:
        """Verify ``mask.png`` is white on the pixels of the removed specks and black elsewhere.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        line, _ = marks_line()
        _paint_dust(line)
        image = save(Image.fromarray(line), tmp_path / PAGE_NAME)
        output = run_step(fx_despeckle, image, tmp_path, {STRENGTH: MAX_STRENGTH})
        assert output.mask is not None
        assert output.mask.name == 'mask.png'
        mask = read_gray(output.mask)
        expect(int((mask == PAPER).sum()) == DUST_SIDE_PX**2)
        expect(mask[DUST_AT] == PAPER)
        expect(output.color_mode is ColorMode.BILEVEL)
        assert_expectations()

    def test_the_tones_of_a_picture_are_never_taken_for_dust(self, fx_despeckle: Processor, tmp_path: Path) -> None:
        """Verify only pure black is ink: a small dark spot of a gray picture stays.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        page = np.full((800, 600), PAPER, dtype=np.uint8)
        page[300:303, 300:303] = PICTURE_TONE
        image = save(Image.fromarray(page), tmp_path / PAGE_NAME)
        output = run_step(fx_despeckle, image, tmp_path, {STRENGTH: MAX_STRENGTH, PROTECT: False})
        assert output.image is not None
        expect(read_gray(output.image)[300, 300] == PICTURE_TONE)
        expect(output.data[VersionData.SPECKS] == 0)
        assert_expectations()

    def test_the_content_frame_is_carried_to_the_next_step(self, fx_despeckle: Processor, tmp_path: Path) -> None:
        """Verify the frame an earlier step recorded is in the data, since the eraser reads it from the step before.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        line, _ = marks_line()
        frame = {'left': 10.0, 'top': 20.0, 'width': 300.0, 'height': 400.0}
        image = save(Image.fromarray(line), tmp_path / PAGE_NAME)
        output = run_step(fx_despeckle, image, tmp_path, facts={VersionData.CONTENT_FRAME: frame})
        assert output.data[VersionData.CONTENT_FRAME] == frame

    def test_a_step_with_no_image_is_an_error(self, fx_despeckle: Processor, tmp_path: Path) -> None:
        """Verify a step that reads an image fails with the key of the processor when it is given none.

        :param fx_despeckle: The processor under test.
        :type fx_despeckle: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        step_input = StepInput(image=None, params=fx_despeckle.validate_params({}), workdir=tmp_path)
        with pytest.raises(ConflictError, match=KEY_PATTERN):
            fx_despeckle.run(step_input)


@pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
def test_recognized_symbols_only_keep_ink_that_would_be_removed(tmp_path: Path) -> None:
    """Verify the protection of recognized punctuation and accents takes away nothing the step keeps without it.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    page = read_gray(SCANS_DIR / 'book_clean_page.jpg')
    path = save(Image.fromarray(np.where(page < INK_THRESHOLD, INK, PAPER).astype(np.uint8)), tmp_path / PAGE_NAME)

    removed = []

    for protect in (False, True):
        processor = Despeckle()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        workdir = tmp_path / str(protect)
        workdir.mkdir()

        output = run_step(processor, path, workdir, {STRENGTH: MAX_STRENGTH, PROTECT_SYMBOLS: protect})
        assert output.mask is not None
        removed.append(read_gray(output.mask) > 0)

    unprotected, protected = removed
    assert not np.any(protected & ~unprotected)


@pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
@pytest.mark.parametrize('specks', [0, 1], ids=['blank', 'one speck'])
def test_recognized_symbols_on_a_page_without_text(specks: int, tmp_path: Path) -> None:
    """Run the protection of recognized symbols on a page where Tesseract finds no text.

    Tesseract still stops at one empty symbol on such a page and refuses its text, which must not fail the step.

    :param specks: How many specks of dust the page holds.
    :type specks: int
    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    page = np.full((400, 700), PAPER, dtype=np.uint8)
    if specks:
        _paint_dust(page)
    path = save(Image.fromarray(page), tmp_path / PAGE_NAME)
    processor = Despeckle()
    processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

    output = run_step(processor, path, tmp_path, {STRENGTH: MAX_STRENGTH, PROTECT_SYMBOLS: True})

    assert output.image is not None
    assert output.mask is not None


@pytest.mark.parametrize('symbol', ['i', 'j', 'ё', 'й', 'ї', '…', ',', ';', ':', '!', '?'])
def test_dotted_letters_and_punctuation_have_protected_marks(symbol: str) -> None:
    """Include decomposed accents and Unicode punctuation.

    :param symbol: A letter with a dot or an accent, or a punctuation mark.
    :type symbol: str
    """
    assert is_mark(symbol)


def test_whole_component_survives_even_if_ocr_box_intersects_one_pixel() -> None:
    """Keep a connected comma but remove an equal-sized isolated stain."""
    ink = np.zeros((1000, 300), dtype=np.bool_)
    ink[60:85, 40:46] = True
    ink[80:82, 60] = True
    ink[80:82, 120] = True

    protected = np.zeros_like(ink)
    protected[80, 60] = True

    expected = np.zeros_like(ink)
    expected[80:82, 120] = True

    removed, count = SpeckFinder(ink, DespeckleParams(strength=3, protect_diacritics=False)).find(lambda: protected)

    assert count == 1
    np.testing.assert_array_equal(removed, expected)


class TestPhysicalArea:
    """Tests for the largest speck given in square millimetres, on full pages and previews."""

    @pytest.mark.parametrize(('dpi', 'scale', 'factor'), [(254, 1.0, 1), (508, 1.0, 2), (508, 0.5, 1)])
    def test_exact_physical_area(self, tmp_path: Path, dpi: int, scale: float, factor: int) -> None:
        """Remove a 0.2 mm square of dust, keeping a matching dot and a larger particle.

        :param tmp_path: Output directory.
        :type tmp_path: Path
        :param dpi: Pixels per inch of the input version.
        :type dpi: int
        :param scale: Preview factor.
        :type scale: float
        :param factor: Enlargement of the test raster.
        :type factor: int
        """
        page = Image.new('L', (200, 400), 'white')
        for x in range(20, 150, 20):
            page.paste(0, (x, 100, x + 3, 120))
            page.paste(0, (x, 94, x + 2, 96))
        page.paste(0, (180, 180, 183, 182))

        scan = page.copy()
        # More dust than text by both count and ink area.
        dust = range(10, 150, 10)
        for x in dust:
            for y in dust:
                scan.paste(0, (x, 200 + y, x + 2, 202 + y))

        size = (page.width * factor, page.height * factor)
        source = tmp_path / 'scan.png'
        scan.resize(size, Image.Resampling.NEAREST).save(source)

        output = run_on(
            Despeckle(),
            source,
            tmp_path,
            {MAX_AREA_MM2: 0.04, STRENGTH: MAX_STRENGTH},
            facts={VersionData.DPI: dpi},
            scale=scale,
        )
        assert output.image is not None
        assert output.data[VersionData.SPECKS] == len(dust) ** 2
        with Image.open(output.image) as cleaned:
            np.testing.assert_array_equal(cleaned.convert('L'), page.resize(size, Image.Resampling.NEAREST))

    @pytest.mark.parametrize('dpi', [0, None, -1])
    def test_physical_area_requires_resolution(self, tmp_path: Path, dpi: int | None) -> None:
        """Reject missing calibration even for an empty page.

        :param tmp_path: Processing directory.
        :type tmp_path: Path
        :param dpi: Invalid or absent calibration.
        :type dpi: int | None
        """
        source = tmp_path / 'blank.png'
        Image.new('L', (100, 100), 'white').save(source)

        with pytest.raises(ConflictError, match='DPI'):
            run_on(Despeckle(), source, tmp_path, {MAX_AREA_MM2: 0.01}, facts={VersionData.DPI: dpi})

    def test_ocr_runs_only_for_remaining_candidates(self, tmp_path: Path) -> None:
        """Avoid loading a model once proximity has already saved the only dot.

        :param tmp_path: Processing directory.
        :type tmp_path: Path
        """
        page = Image.new('L', (200, 400), 'white')
        page.paste(0, (20, 100, 23, 120))
        page.paste(0, (20, 94, 22, 96))
        source = tmp_path / 'dot.png'
        page.save(source)
        params = {MAX_AREA_MM2: 0.04, PROTECT_SYMBOLS: True}

        output = run_on(Despeckle(), source, tmp_path, params, facts={VersionData.DPI: 254})
        assert output.data[VersionData.SPECKS] == 0
        assert output.image is not None
        with Image.open(output.image) as result:
            np.testing.assert_array_equal(result.convert('L'), page)

        # Recognition is still mandatory if a second isolated mark might be punctuation.
        page.paste(0, (160, 30, 162, 32))
        page.save(source)
        with pytest.raises(ConflictError, match=re.escape(NOT_CONFIGURED)):
            run_on(Despeckle(), source, tmp_path, params, facts={VersionData.DPI: 254})


class TestBinarizedSheet:
    """Tests for a page the binarization enlarged or padded, whose picture grid and scan frame the step keeps."""

    def test_enlarged_illustration_preserves_inclusive_bounds_and_holes(self, tmp_path: Path) -> None:
        """Check every output pixel, then remove dust inside the hole and just outside the frame.

        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        source = tmp_path / 'diagram.png'
        Image.new('RGB', (200, 160), '#dbad92').save(source)

        border = Block(BlockKind.PICTURE, Rect(left=20, top=20, width=160, height=120), 1).zone()
        hole = Block(BlockKind.PICTURE, Rect(left=60, top=50, width=80, height=60), 1).zone()

        params: MetadataMap = {'mode': 'mixed', 'method': 'otsu', 'original_pictures': True, 'output_dpi': 600}
        facts: MetadataMap = {
            VersionData.DPI: 300,
            VersionData.WIDTH_PX: 200,
            VersionData.HEIGHT_PX: 160,
            VersionData.BLOCKS: [],
            VersionData.PICTURE_REGIONS: Regions(zones=(border,)).to_data(),
        }
        edit = Regions(zones=(Zone(mode=ZoneMode.REMOVE, points=hole.points),))

        out = run_on(Binarize(), source, tmp_path, params, facts=facts, edit=edit)

        assert out.image is not None
        expected = np.zeros((320, 400), dtype=np.bool_)
        expected[40:280, 40:360] = True
        expected[100:220, 120:280] = False
        with Image.open(out.image) as image:
            pixels = np.array(image)
        np.testing.assert_array_equal(pixels[..., 0] != pixels[..., 1], expected)

        dots = [(279, 359), (219, 279), (281, 361)]
        for dot in dots:
            pixels[dot] = 0
        Image.fromarray(pixels).save(source)

        result = run_on(Despeckle(), source, tmp_path, {MAX_AREA_MM2: 0.01, PROTECT: False}, facts=out.data)

        assert result.mask is not None
        assert result.data[VersionData.PICTURE_GRID] == out.data[VersionData.PICTURE_GRID]
        with Image.open(result.mask) as mask:
            assert [mask.getpixel((x, y)) != 0 for y, x in dots] == [False, True, True]

    def test_a_black_and_white_page_is_cleaned_inside_the_zones_of_its_pictures(self, tmp_path: Path) -> None:
        """Verify a black and white page that carries the zones of Layout loses the same specks as one without them.

        The zones go on with the page for the stages after Cleanup, while its pictures are ink like the text. A mixed
        page keeps the tones of its pictures, so its specks inside a zone stay.

        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        pixels = np.full((160, 200), 255, dtype=np.uint8)
        dots = [(40, 60), (80, 100), (120, 140)]
        for dot in dots:
            pixels[dot] = 0
        source = tmp_path / 'page.png'
        Image.fromarray(pixels).save(source)

        zone = Block(BlockKind.PICTURE, Rect(left=20, top=20, width=160, height=120), 1).zone()
        regions = Regions(zones=(zone,)).to_data()
        params: MetadataMap = {MAX_AREA_MM2: 0.01, PROTECT: False}

        def removed(facts: MetadataMap) -> list[bool]:
            """Clean the page with some facts and tell which of the specks went.

            :param facts: What the page carries beside its resolution.
            :type facts: MetadataMap
            :returns: For each speck, whether the step removed it.
            :rtype: list[bool]
            """
            result = run_on(Despeckle(), source, tmp_path, params, facts={VersionData.DPI: 300, **facts})
            assert result.mask is not None
            with Image.open(result.mask) as mask:
                return [mask.getpixel((x, y)) != 0 for y, x in dots]

        bare = removed({})
        expect(bare == [True, True, True])
        expect(removed({VersionData.PICTURE_REGIONS: regions, VersionData.MODE: 'bw'}) == bare)
        expect(removed({VersionData.PICTURE_REGIONS: regions, VersionData.MODE: 'mixed'}) == [False, False, False])
        assert_expectations()

    @pytest.mark.parametrize('height', [400, 4200])
    def test_padding_preserves_dots_without_protecting_dust(self, tmp_path: Path, height: int) -> None:
        """Keep dot protection and the editor mask aligned on short and padded sheets.

        :param tmp_path: Working directory.
        :type tmp_path: Path
        :param height: Total sheet height including generated white space.
        :type height: int
        """
        top = (height - 400) // 2
        frame = Rect(left=0, top=top, width=260, height=400)
        expected = np.full((height, 260), 255, dtype=np.uint8)
        dust = np.zeros_like(expected)
        for x in range(30, 250, 50):
            for y in range(top + 40, top + 390, 50):
                expected[y : y + 20, x : x + 4] = 0
                expected[y - 6, x + 1 : x + 3] = 0
                dust[y + 8, x + 21 : x + 23] = 255

        path = tmp_path / 'sheet.png'
        Image.fromarray(expected - dust).save(path)
        params: MetadataMap = {'method': 'otsu', 'smooth': False}
        source = run_on(Binarize(), path, tmp_path, params, facts={VersionData.SCAN_FRAME: frame.to_data()})
        assert source.image is not None

        clean = run_on(Despeckle(), source.image, tmp_path, {}, facts=source.data)

        assert clean.data[VersionData.SPECKS] == 35
        assert clean.data[VersionData.SCAN_FRAME] == frame.to_data()
        assert clean.image is not None
        assert clean.mask is not None
        with Image.open(clean.image) as result, Image.open(clean.mask) as mask:
            np.testing.assert_array_equal(result.convert('L'), expected)
            np.testing.assert_array_equal(mask.convert('L'), dust)
