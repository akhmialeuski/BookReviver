"""Tests for the cleanup.despeckle processor, on lines of letters with dots drawn for the tests."""

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.errors import ConflictError, InvalidParametersError
from bookreviver.domain.images import ColorMode
from bookreviver.domain.processors import ProcessorScope, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.despeckle import (
    MAX_STRENGTH,
    NARROW_SIDE_REACH,
    Despeckle,
    DespeckleParams,
    SpeckFinder,
    is_mark,
)
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.cleanup_pages import INK, PAPER, marks_line, read_gray, run_step
from tests.harness.images.samples import save
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

if TYPE_CHECKING:
    from bookreviver.core.plugins import Processor

PAGE_NAME: str = 'page.png'
KEY_PATTERN: str = r'cleanup\.despeckle'
STRENGTH: str = 'strength'
SIDE_REACH: str = 'side_reach'
PROTECT: str = 'protect_diacritics'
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

        output = run_step(processor, path, workdir, {STRENGTH: MAX_STRENGTH, 'protect_symbols': protect})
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

    output = run_step(processor, path, tmp_path, {STRENGTH: MAX_STRENGTH, 'protect_symbols': True})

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
