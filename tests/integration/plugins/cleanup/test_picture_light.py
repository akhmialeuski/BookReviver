"""Protected artwork cannot tint the estimated substrate for stain separation."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.density import FITTED_STAIN
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.pictures import LIGHT_LONG_SIDE_PX, fitted_light
from tests.harness.images.runner import run_on

WIDTH, HEIGHT = 390, 525
EDGE = 143
PAPER = (243, 229, 194)
DARK_PLATE = (35, 40, 70)
LIGHT_PLATE = (255, 232, 154)
STROKE = (EDGE, 40, EDGE + 5, 280)
DOT = (EDGE, 26, EDGE + 5, 31)
# Neutral print attenuates each paper channel by the same fraction.
INK_TRANSMISSION = 0.5
INK = tuple(round(channel * INK_TRANSMISSION) for channel in PAPER)
WINDOW = 41
FULL_SCAN = (HEIGHT, LIGHT_LONG_SIDE_PX + EDGE)
PLATE_REGION = np.s_[30:420, 91:651]
SAMPLE_TOLERANCE = 1 / WHITE


@pytest.mark.parametrize('colour', [False, True])
def test_masked_reduction(*, colour: bool) -> None:
    """A partial detector cell must include only the exposed substrate.

    :param colour: Exercise both scan formats.
    :type colour: bool
    """
    shape = (*FULL_SCAN, len(PAPER)) if colour else FULL_SCAN
    paper = np.empty(shape, dtype=np.uint8)
    paper[...] = PAPER if colour else PAPER[0]
    excluded = np.zeros(FULL_SCAN, dtype=np.uint8)
    np.testing.assert_array_equal(fitted_light(paper), fitted_light(paper, protected=excluded))
    excluded[PLATE_REGION] = WHITE
    dark, light = paper.copy(), paper.copy()
    dark[PLATE_REGION] = BLACK
    light[PLATE_REGION] = WHITE
    field = fitted_light(dark, protected=excluded)
    np.testing.assert_array_equal(field, fitted_light(light, protected=excluded))
    np.testing.assert_allclose(field, paper, atol=SAMPLE_TOLERANCE)


def test_sparse_paper_support() -> None:
    """A single observed column supports a constant fit and no paper leaves identity gain."""
    scan = np.full(FULL_SCAN, PAPER[0], dtype=np.uint8)
    excluded = np.full(FULL_SCAN, WHITE, dtype=np.uint8)
    np.testing.assert_array_equal(fitted_light(scan, protected=excluded), WHITE)
    excluded[:, EDGE] = BLACK
    np.testing.assert_allclose(fitted_light(scan, protected=excluded), scan, atol=SAMPLE_TOLERANCE)


@pytest.mark.parametrize(
    'classifier',
    [
        {'method': 'sauvola', 'window': WINDOW, 'isolate_pictures': True},
        {'method': 'otsu', 'text_threshold': True},
        {'method': 'otsu', 'text_threshold': True, 'illumination_span': WINDOW},
    ],
)
@pytest.mark.parametrize('two_stains', [False, True])
def test_colour_separation_preserves_neighbouring_ink(
    tmp_path: Path, classifier: dict[str, object], *, two_stains: bool
) -> None:
    """The physical pigment on a plate must not change a neighbouring faded letter.

    :param tmp_path: Folder for original and processed pages.
    :type tmp_path: Path
    :param classifier: Text threshold and light correction settings.
    :type classifier: dict[str, object]
    :param two_stains: Number of stain references used by the density model.
    :type two_stains: bool
    """
    source = tmp_path / 'plate.png'
    plate = Block(BlockKind.PICTURE, Rect(left=0, top=0, width=EDGE, height=HEIGHT), None)

    facts = {VersionData.BLOCKS.value: [], VersionData.PICTURE_REGIONS.value: Regions(zones=(plate.zone(),)).to_data()}
    params = {
        **classifier,
        'mode': 'mixed',
        'original_pictures': True,
        'stain_strength': FITTED_STAIN,
        'two_stains': two_stains,
    }

    texts = []
    thresholds = []
    for colour in (DARK_PLATE, LIGHT_PLATE):
        scan = Image.new('RGB', (WIDTH, HEIGHT), PAPER)
        scan.paste(colour, (0, 0, EDGE, HEIGHT))
        scan.paste(INK, STROKE)
        scan.paste(INK, DOT)
        scan.save(source)

        output = run_on(Binarize(), source, tmp_path, params, facts=facts)
        assert output.image is not None
        if classifier['method'] == 'otsu':
            thresholds.append(output.data[VersionData.THRESHOLD])
        with Image.open(output.image) as page:
            np.testing.assert_array_equal(np.asarray(page)[:, :EDGE], np.asarray(scan)[:, :EDGE])
            np.testing.assert_array_equal(np.asarray(page.crop(DOT)), BLACK)
            np.testing.assert_array_equal(np.asarray(page.crop(STROKE)), BLACK)
            texts.append(np.asarray(page)[:, EDGE:])

    np.testing.assert_array_equal(texts[0], texts[1])
    if thresholds:
        assert thresholds[0] == thresholds[1]


CALIBRATED_PAPER = '#F3E5C2'
CALIBRATED_INK = '#828282'
RUST = '#BB5D38'
BLUE = '#3F7FDF'
RUST_SPOT = (EDGE + 25, 63, EDGE + 32, 70)
BLUE_SPOT = (EDGE + 60, 63, EDGE + 68, 71)


def test_calibrated_grey_ink_on_yellow_paper(tmp_path: Path) -> None:
    """Calibrate a stroke whose spectral transmittance differs from neutral ink.

    :param tmp_path: Directory of the yellow scan and its binary output.
    :type tmp_path: Path
    """
    source = tmp_path / 'yellow.png'
    scan = Image.new('RGB', (WIDTH, HEIGHT), CALIBRATED_PAPER)
    expected = Image.new('L', scan.size, WHITE)
    for mark in (STROKE, DOT):
        scan.paste(CALIBRATED_INK, mark)
        expected.paste(BLACK, mark)
    scan.paste(RUST, RUST_SPOT)
    scan.paste(BLUE, BLUE_SPOT)
    scan.save(source)
    params = {
        'method': 'sauvola',
        'window': WINDOW,
        'stain_strength': FITTED_STAIN,
        'two_stains': True,
        'paper_rgb': CALIBRATED_PAPER,
        'ink_rgb': CALIBRATED_INK,
        'stain_rgb': RUST,
        'second_stain_rgb': BLUE,
    }
    output = run_on(Binarize(), source, tmp_path, params)
    assert output.image is not None
    with Image.open(output.image) as page:
        np.testing.assert_array_equal(page.convert('L'), expected)


CAPTION_INK = (180, 180, 180)


@pytest.mark.parametrize('covered', [False, True])
@pytest.mark.parametrize('plate_colour', [DARK_PLATE, LIGHT_PLATE])
def test_otsu_keeps_caption_outside_empty_frame(
    tmp_path: Path, plate_colour: tuple[int, int, int], *, covered: bool
) -> None:
    """Recover a caption when the text frame contains only artwork or blank paper.

    :param tmp_path: Temporary scan folder.
    :type tmp_path: Path
    :param plate_colour: Protected original picture.
    :type plate_colour: tuple[int, int, int]
    :param covered: Limit the measurement frame to the plate.
    :type covered: bool
    """
    source = tmp_path / 'caption.png'
    scan = Image.new('RGB', (WIDTH, HEIGHT), PAPER)
    plate = Rect(left=0, top=0, width=EDGE, height=HEIGHT)
    scan.paste(plate_colour, plate.pixel_bounds(*scan.size))
    scan.paste(CAPTION_INK, STROKE)
    scan.paste(CAPTION_INK, DOT)
    scan.save(source)

    blank = Rect(left=0, top=STROKE[-1], width=WIDTH, height=HEIGHT - STROKE[-1])
    facts = {
        VersionData.CONTENT_FRAME.value: (plate if covered else blank).to_data(),
        VersionData.PICTURE_REGIONS.value: Regions(zones=(Block(BlockKind.PICTURE, plate, None).zone(),)).to_data(),
    }

    params = {'method': 'otsu', 'mode': 'mixed', 'original_pictures': True, 'smooth': False}
    output = run_on(Binarize(), source, tmp_path, params, facts=facts)

    assert output.image is not None
    assert output.data[VersionData.THRESHOLD] == CAPTION_INK[0]

    with Image.open(output.image) as page:
        np.testing.assert_array_equal(np.asarray(page)[:, :EDGE], np.asarray(scan)[:, :EDGE])
        for mark in (STROKE, DOT):
            np.testing.assert_array_equal(np.asarray(page.crop(mark)), BLACK)
        np.testing.assert_array_equal(np.asarray(page)[STROKE[-1] :, EDGE:], WHITE)
