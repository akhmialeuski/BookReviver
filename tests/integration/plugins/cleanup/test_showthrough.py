"""Faint reverse print, weak foreground and protected content on a controlled scan."""

from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np
import pytest
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.step_settings import OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.output_raster import OutputRaster
from bookreviver.plugins.cleanup.showthrough import reconstruct
from bookreviver.plugins.cleanup.stroke_topology import INK_CONNECTIVITY
from bookreviver.plugins.cleanup.text_guard import recover_print
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

SHEET = (240, 240)
FRONT = (40, 40, 46, 160)
BACK = (116, 40, 122, 160)
BACK_TONE = 168
PICTURE = Block(kind=BlockKind.PICTURE, rect=Rect(left=145, top=30, width=65, height=160), score=None)
FADED_PRINT = LayoutRegion(kind='text', rect=Rect(left=100, top=30, width=40, height=160))
SHOW_THROUGH = 'suppress_showthrough'
FRONT_POINT = (43, 70)
BACK_POINT = (119, 70)
PICTURE_POINT = (175, 70)
SCAN_DPI = 300
PRINT_DPI = 600


def test_connected_weak_strokes_survive_reconstruction() -> None:
    """An entire diagonal stroke survives on the strength of a single dark marker."""
    gray = np.full(SHEET, WHITE, dtype=np.uint8)
    np.fill_diagonal(gray, BACK_TONE)
    gray[0, 0] = BLACK
    gray[: SHEET[0] // 2, -1] = BLACK
    gray[-1, 0] = BACK_TONE
    ink = gray != WHITE
    result, evidence = reconstruct(gray=gray, ink=ink, selection=None)
    assert evidence is not None
    assert evidence.excluded_components == 1
    assert np.diagonal(result).all()
    assert not result[-1, 0]


def test_no_seeds_or_no_contrast_keeps_the_original_ink() -> None:
    """A blank histogram or an empty marker must not erase a page."""
    gray = np.full(SHEET, WHITE, dtype=np.uint8)
    ink = np.eye(*SHEET, dtype=np.bool_)
    assert reconstruct(gray=gray, ink=ink, selection=None)[0] is ink
    gray[-1, 0] = BLACK
    assert reconstruct(gray=gray, ink=ink, selection=None)[0] is ink


@pytest.mark.parametrize('dpi', [SCAN_DPI, PRINT_DPI])
def test_mixed_picture_and_faded_block(tmp_path: Path, dpi: int) -> None:
    """Compare the same disconnected component with and without a print annotation.

    :param tmp_path: Isolated scan and output directory.
    :type tmp_path: Path
    :param dpi: Target resolution for the raster and region projection.
    :type dpi: int
    """
    image = Image.new('L', SHEET, WHITE)
    image.paste(BLACK, FRONT)
    image.paste(BACK_TONE, BACK)
    image.paste(BACK_TONE, PICTURE.rect.pixel_bounds(*SHEET))
    path = tmp_path / 'ink.png'
    image.save(path)
    factor = dpi // SCAN_DPI
    for enabled, annotated, expected in ((False, False, BLACK), (True, False, WHITE), (True, True, BLACK)):
        params = {
            'mode': OutputMode.MIXED,
            'method': 'sauvola',
            'isolate_pictures': True,
            'original_pictures': True,
            'output_dpi': dpi,
            SHOW_THROUGH: enabled,
        }
        facts = {
            VersionData.DPI.value: SCAN_DPI,
            VersionData.WIDTH_PX.value: SHEET[0],
            VersionData.HEIGHT_PX.value: SHEET[1],
            VersionData.BLOCKS.value: [FADED_PRINT.to_data()] if annotated else [],
            VersionData.PICTURE_REGIONS.value: Regions(zones=(PICTURE.zone(),)).to_data(),
        }
        result = run_on(Binarize(), path, tmp_path, params, facts=facts)
        assert result.image is not None
        assert (VersionData.INK_RECONSTRUCTION in result.data) == enabled
        if annotated:
            assert result.review is ReviewReason.LOW_CONFIDENCE
            assert result.data[VersionData.RECOVERED_BLOCKS] == [0]
        with Image.open(result.image) as output:
            for (x, y), value in ((FRONT_POINT, BLACK), (BACK_POINT, expected), (PICTURE_POINT, BACK_TONE)):
                assert output.convert('L').getpixel((x * factor, y * factor)) == value


def test_ocr_recovers_only_connected_parts_of_recognised_ink() -> None:
    """One marked pixel recovers a detached accent, leaving an identical spot outside."""
    gray = np.full(SHEET, WHITE, dtype=np.uint8)
    accent = np.s_[25:30, 40:46]
    stain = np.s_[25:30, 110:116]
    gray[accent] = gray[stain] = BACK_TONE
    gray[40:160, 40:46] = BLACK
    ink = gray != WHITE
    protected = np.zeros_like(ink)
    protected[29:160, 40:46] = True
    recognize = Mock(return_value=protected)
    result, evidence = reconstruct(gray, ink, None, recognize)
    recognize.assert_called_once()
    assert np.array_equal(recognize.call_args.args[0], ink)
    assert evidence is not None
    assert evidence.rescued_components == evidence.excluded_components == 1
    assert result[accent].all()
    assert not result[stain].any()
    assert not (result & ~ink).any()


def test_no_ocr_when_all_components_have_markers() -> None:
    """Avoid loading the model if the first pass retains every stroke."""
    gray = np.full(SHEET, WHITE, dtype=np.uint8)
    np.fill_diagonal(gray, BLACK)
    ink = gray == BLACK
    recognize = Mock()
    result, evidence = reconstruct(gray, ink, None, recognize)
    recognize.assert_not_called()
    assert evidence is not None
    assert evidence.rescued_components == evidence.excluded_components == 0
    assert result is ink


PREDICT = 'bookreviver.plugins.cleanup.binarize.predict'
PARTIAL_TEXT = LayoutRegion(kind='text', rect=Rect(left=100, top=60, width=40, height=40))
UNRELATED = (155, 40, 161, 160)


def test_recovery_preserves_the_stroke_beyond_a_tight_layout_box(tmp_path: Path) -> None:
    """Restore connected strokes only and run the neural classifier once.

    :param tmp_path: Isolated source and output directory.
    :type tmp_path: Path
    """
    image = Image.new('L', SHEET, WHITE)
    image.paste(BLACK, FRONT)
    image.paste(BACK_TONE, BACK)
    image.paste(BACK_TONE, UNRELATED)
    path = tmp_path / 'faded.png'
    image.save(path)
    params = {'method': 'neural', 'smooth': False, SHOW_THROUGH: True}
    facts = {VersionData.BLOCKS.value: [PARTIAL_TEXT.to_data()]}
    with patch(PREDICT, return_value=np.asarray(image) != WHITE) as predict:
        result = run_on(Binarize(), path, tmp_path, params, facts=facts)
    assert result.image is not None
    assert result.review is ReviewReason.LOW_CONFIDENCE
    with Image.open(result.image) as output:
        binary = output.convert('L')
        assert binary.crop(BACK).getextrema() == (BLACK, BLACK)
        assert binary.crop(UNRELATED).getextrema() == (WHITE, WHITE)
    predict.assert_called_once()


def test_recovered_ink_cannot_cross_artwork() -> None:
    """An illustration must not bridge the missing print to a second component."""
    baseline = np.zeros(SHEET, dtype=np.bool_)
    baseline[BACK[1] : BACK[3], BACK[0] : BACK[2]] = True
    picture = np.zeros_like(baseline)
    barrier = SHEET[0] // 2
    picture[barrier] = True
    ink = np.zeros_like(baseline)
    raster = Mock(spec=OutputRaster, ratio=1.0, dx=0.0, dy=0.0)
    recovered = recover_print(ink, [PARTIAL_TEXT.to_data()], raster, picture, lambda: baseline)
    assert recovered == [0]
    assert np.array_equal(ink[:barrier], baseline[:barrier])
    assert not ink[barrier:].any()
    assert baseline[barrier].any()


MODELS = ProcessingSettings().models_dir.resolve()
LANGUAGE = 'rus'
MODEL = MODELS / 'tessdata' / f'{LANGUAGE}.traineddata'
PROTECTION = 'protect_faint_symbols'
RESCUED = 'rescued_components'
EXCLUDED = 'excluded_components'


@pytest.mark.skipif(not MODEL.exists(), reason='Russian OCR model required')
def test_symbol_recovery_on_a_bound_scan(tmp_path: Path) -> None:
    """Check actual restored component identities independently of the OCR transcription.

    :param tmp_path: Isolated classifier outputs.
    :type tmp_path: Path
    """
    processor = Binarize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    source = SCANS_DIR / 'book_scan_on_binding.jpg'
    masks = []
    reports = []
    for suppress, protect in ((False, False), (True, False), (True, True)):
        params = {'method': 'sauvola', 'language': LANGUAGE, SHOW_THROUGH: suppress, PROTECTION: protect}
        result = run_on(processor, source, tmp_path, params)
        assert result.image is not None
        with Image.open(result.image) as output:
            masks.append(np.asarray(output.convert('L')) == BLACK)
        if suppress:
            reports.append(result.data[VersionData.INK_RECONSTRUCTION])
    original, filtered, guarded = masks
    assert not (guarded & ~original).any()
    assert not (filtered & ~guarded).any()
    # Reconstruct the expected pixel set independently from the original labels.
    # A partial accent or an invented pixel inside a symbol box violates equality.
    _, labels = cv2.connectedComponents(original.astype(np.uint8), connectivity=INK_CONNECTIVITY)
    restored = np.unique(labels[guarded & ~filtered])
    before, after = reports
    assert len(restored) == after[RESCUED] > 0
    assert before[EXCLUDED] == len(restored) + after[EXCLUDED]
    np.testing.assert_array_equal(guarded, filtered | np.isin(labels, restored))


@pytest.mark.parametrize('mixed', [False, True])
def test_existing_print_never_requests_another_pass(*, mixed: bool) -> None:
    """Leave surviving print untouched, even in a mixed output with protected artwork.

    :param mixed: Include the artwork mask in the print coverage check.
    :type mixed: bool
    """
    ink = np.zeros(SHEET, dtype=np.bool_)
    ink[BACK_POINT[::-1]] = True
    raster = Mock(spec=OutputRaster, ratio=1.0, dx=0.0, dy=0.0)
    baseline = Mock()
    picture = np.zeros_like(ink) if mixed else None
    assert not recover_print(ink, [PARTIAL_TEXT.to_data()], raster, picture, baseline)
    baseline.assert_not_called()
