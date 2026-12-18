"""Faint reverse print, weak foreground and protected content on a controlled scan."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.step_settings import OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.showthrough import reconstruct
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from tests.harness.images.runner import run_on

SHEET = (240, 240)
FRONT = (40, 40, 46, 160)
BACK = (116, 40, 122, 160)
BACK_TONE = 168
PICTURE = Block(kind='picture', rect=Rect(left=145, top=30, width=65, height=160), score=None)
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
