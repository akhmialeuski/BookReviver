"""Protect entire text blocks erased by stain separation, including at print DPI."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.step_settings import OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.density import FITTED_STAIN
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from tests.harness.images.runner import run_on

PAPER = '#F3E5C2'
INK = '#828282'
RUST = '#BB5D38'
SIZE = (390, 525)
FRAME = Rect(left=143, top=40, width=60, height=240)
STROKE = (143, 40, 148, 280)
STAIN = (170, 330, 180, 340)
BLOCK = LayoutRegion(kind='text', rect=FRAME)
CAPTION = LayoutRegion(kind='caption', rect=FRAME)
PICTURE = Block(kind=BlockKind.PICTURE, rect=Rect(left=155, top=40, width=30, height=240), score=None)
PANEL = (155, 40, 185, 280)
SCAN_DPI = 300
PRINT_DPI = 600
WINDOW = 41
PARAMS = {'method': 'sauvola', 'window': WINDOW, 'stain_strength': FITTED_STAIN, 'two_stains': True}


@pytest.mark.parametrize('output_dpi', [SCAN_DPI, PRINT_DPI])
def test_mixed_recovery(tmp_path: Path, output_dpi: int) -> None:
    """Keep a black picture from concealing text loss and leave external stains suppressed.

    :param tmp_path: Processing directory.
    :type tmp_path: Path
    :param output_dpi: Output resolution including an enlarged sheet.
    :type output_dpi: int
    """
    scan = Image.new('RGB', SIZE, PAPER)
    scan.paste(INK, STROKE)
    scan.paste(RUST, STAIN)
    scan.paste('black', PANEL)
    path = tmp_path / 'mixed.png'
    scan.save(path)
    params = {
        **PARAMS,
        'mode': OutputMode.MIXED,
        'original_pictures': True,
        'isolate_pictures': True,
        'output_dpi': output_dpi,
    }
    facts = {
        VersionData.DPI.value: SCAN_DPI,
        VersionData.WIDTH_PX.value: SIZE[0],
        VersionData.HEIGHT_PX.value: SIZE[1],
        VersionData.BLOCKS.value: [BLOCK.to_data(), CAPTION.to_data()],
        VersionData.PICTURE_REGIONS.value: Regions(zones=(PICTURE.zone(),)).to_data(),
    }
    result = run_on(Binarize(), path, tmp_path, params, facts=facts)
    assert result.review is ReviewReason.LOW_CONFIDENCE
    assert result.data[VersionData.RECOVERED_BLOCKS] == list(range(len((BLOCK, CAPTION))))
    assert result.image is not None
    factor = output_dpi // SCAN_DPI
    with Image.open(result.image) as image:
        for box, expected in ((STROKE, BLACK), (STAIN, WHITE), (PANEL, BLACK)):
            left, top, right, bottom = box
            centre = ((left + right) * factor // 2, (top + bottom) * factor // 2)
            assert image.convert('L').getpixel(centre) == expected


@pytest.mark.parametrize('enabled', [True, False])
def test_binary_recovery(tmp_path: Path, *, enabled: bool) -> None:
    """A misplaced frame over empty paper cannot fabricate a recovery.

    :param tmp_path: Processing folder.
    :type tmp_path: Path
    :param enabled: Whether recovery is requested.
    :type enabled: bool
    """
    path = tmp_path / 'text.png'
    page = Image.new('RGB', SIZE, PAPER)
    facts = {VersionData.BLOCKS.value: [BLOCK.to_data()]}
    params = {**PARAMS, 'guard_text': enabled}
    page.save(path)
    blank = run_on(Binarize(), path, tmp_path, params, facts=facts)
    assert blank.review is None
    assert VersionData.RECOVERED_BLOCKS not in blank.data
    page.paste(INK, STROKE)
    page.save(path)
    result = run_on(Binarize(), path, tmp_path, params, facts=facts)
    assert result.image is not None
    assert result.review is (ReviewReason.LOW_CONFIDENCE if enabled else None)
    with Image.open(result.image) as image:
        np.testing.assert_array_equal(image.convert('L').crop(STROKE), BLACK if enabled else WHITE)


INTERMEDIATE_DPI = 450
PLATE_TONES = (BLACK, WHITE)
PIXEL_CENTRE = 0.5


@pytest.mark.parametrize('dpi', [INTERMEDIATE_DPI, PRINT_DPI])
def test_no_dark_rim_on_enlarged_paper(tmp_path: Path, dpi: int) -> None:
    """Changing an isolated illustration must leave identical blank paper around it.

    :param tmp_path: Processing directory.
    :type tmp_path: Path
    :param dpi: Requested print resolution.
    :type dpi: int
    """
    path = tmp_path / 'edge.png'
    facts = {
        VersionData.DPI.value: SCAN_DPI,
        VersionData.WIDTH_PX.value: SIZE[0],
        VersionData.HEIGHT_PX.value: SIZE[1],
        VersionData.BLOCKS.value: [],
        VersionData.PICTURE_REGIONS.value: Regions(zones=(PICTURE.zone(),)).to_data(),
    }
    params = {
        'mode': OutputMode.MIXED,
        'method': 'sauvola',
        'original_pictures': True,
        'isolate_pictures': True,
        'output_dpi': dpi,
        'window': WINDOW,
    }
    for tone in PLATE_TONES:
        page = Image.new('L', SIZE, WHITE)
        page.paste(tone, PANEL)
        page.save(path)
        result = run_on(Binarize(), path, tmp_path, params, facts=facts)
        assert result.image is not None
        with Image.open(result.image) as output:
            samples = np.asarray(output.convert('L'))
            x = (np.arange(output.width) + PIXEL_CENTRE) * SCAN_DPI / dpi
            y = (np.arange(output.height) + PIXEL_CENTRE) * SCAN_DPI / dpi
            left, top, right, bottom = PANEL
            outside = (x < left) | (x >= right) | (y[:, None] < top) | (y[:, None] >= bottom)
            np.testing.assert_array_equal(samples[outside], WHITE)
