"""Tests for the text blocks Binarize recovers after the separation of the stains erased them, at scan and print DPI."""

from typing import TYPE_CHECKING
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.density import FITTED_STAIN
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from tests.harness.images.runner import run_on

if TYPE_CHECKING:
    from pathlib import Path

# Grey ink on yellow paper with a rust stain, whose separation takes the grey ink away with the stain
PAPER = '#F3E5C2'
INK = '#828282'
RUST = '#BB5D38'
SIZE = (390, 525)
FRAME = Rect(left=143, top=40, width=60, height=240)
STROKE = (143, 40, 148, 280)
STAIN = (170, 330, 180, 340)
BLOCK = LayoutRegion(kind=BlockKind.TEXT, rect=FRAME)
CAPTION = LayoutRegion(kind=BlockKind.CAPTION, rect=FRAME)
PICTURE = Block(kind=BlockKind.PICTURE, rect=Rect(left=155, top=40, width=30, height=240), score=None)
PANEL = (155, 40, 185, 280)
SCAN_DPI = 300
PRINT_DPI = 600
WINDOW_PX = 41
# A sheet with a black stroke of the front, a faint stroke of the back the layout covers only in part, and a faint
# stroke of the back outside any block
SHEET = (240, 240)
FRONT = (40, 40, 46, 160)
BACK = (116, 40, 122, 160)
BACK_TONE = 168
PARTIAL_TEXT = LayoutRegion(kind=BlockKind.TEXT, rect=Rect(left=100, top=60, width=40, height=40))
UNRELATED = (155, 40, 161, 160)
PREDICT = 'bookreviver.plugins.cleanup.binarize.predict'
# The parameters of Binarize
METHOD: str = 'method'
MODE: str = 'mode'
WINDOW: str = 'window'
STAIN_STRENGTH: str = 'stain_strength'
TWO_STAINS: str = 'two_stains'
ORIGINAL_PICTURES: str = 'original_pictures'
ISOLATE_PICTURES: str = 'isolate_pictures'
OUTPUT_DPI: str = 'output_dpi'
GUARD_TEXT: str = 'guard_text'
SMOOTH: str = 'smooth'
SHOW_THROUGH: str = 'suppress_showthrough'
PARAMS = {METHOD: BinarizationMethod.SAUVOLA, WINDOW: WINDOW_PX, STAIN_STRENGTH: FITTED_STAIN, TWO_STAINS: True}


class TestBinarizeGuardText:
    """Tests for Binarize.run with the print of the text blocks recovered."""

    @pytest.mark.parametrize('output_dpi', [SCAN_DPI, PRINT_DPI])
    def test_mixed_recovery(self, tmp_path: Path, output_dpi: int) -> None:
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
            MODE: OutputMode.MIXED,
            ORIGINAL_PICTURES: True,
            ISOLATE_PICTURES: True,
            OUTPUT_DPI: output_dpi,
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
    def test_binary_recovery(self, tmp_path: Path, *, enabled: bool) -> None:
        """A misplaced frame over empty paper cannot fabricate a recovery.

        :param tmp_path: Processing folder.
        :type tmp_path: Path
        :param enabled: Whether recovery is requested.
        :type enabled: bool
        """
        path = tmp_path / 'text.png'
        page = Image.new('RGB', SIZE, PAPER)
        facts = {VersionData.BLOCKS.value: [BLOCK.to_data()]}
        params = {**PARAMS, GUARD_TEXT: enabled}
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

    def test_recovery_preserves_the_stroke_beyond_a_tight_layout_box(self, tmp_path: Path) -> None:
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

        params = {METHOD: BinarizationMethod.NEURAL, SMOOTH: False, SHOW_THROUGH: True}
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
