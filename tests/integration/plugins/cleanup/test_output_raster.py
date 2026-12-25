"""Tests for the raster Binarize writes at a print resolution larger than that of the scan."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.output_raster import PIXEL_CENTRE
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from tests.harness.images.runner import run_on

if TYPE_CHECKING:
    from pathlib import Path

# A sheet of blank paper with a picture in it, whose tone the test changes from black to white
SIZE = (390, 525)
PICTURE = Block(kind=BlockKind.PICTURE, rect=Rect(left=155, top=40, width=30, height=240), score=None)
PANEL = (155, 40, 185, 280)
PLATE_TONES = (BLACK, WHITE)
SCAN_DPI = 300
INTERMEDIATE_DPI = 450
PRINT_DPI = 600
WINDOW_PX = 41
# The parameters of Binarize
METHOD: str = 'method'
MODE: str = 'mode'
WINDOW: str = 'window'
ORIGINAL_PICTURES: str = 'original_pictures'
ISOLATE_PICTURES: str = 'isolate_pictures'
OUTPUT_DPI: str = 'output_dpi'


class TestBinarizeEnlargedRaster:
    """Tests for Binarize.run at a print resolution that enlarges the raster of the scan."""

    @pytest.mark.parametrize('dpi', [INTERMEDIATE_DPI, PRINT_DPI])
    def test_no_dark_rim_on_enlarged_paper(self, tmp_path: Path, dpi: int) -> None:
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
            MODE: OutputMode.MIXED,
            METHOD: BinarizationMethod.SAUVOLA,
            ORIGINAL_PICTURES: True,
            ISOLATE_PICTURES: True,
            OUTPUT_DPI: dpi,
            WINDOW: WINDOW_PX,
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

    @pytest.mark.parametrize('dpi', [SCAN_DPI, PRINT_DPI])
    def test_the_blocks_of_layout_are_carried_on_in_the_pixels_of_the_page(self, tmp_path: Path, dpi: int) -> None:
        """Verify the blocks Layout found reach the page Binarize makes, enlarged with it, for Recognition to read.

        :param tmp_path: Processing directory.
        :type tmp_path: Path
        :param dpi: Requested print resolution.
        :type dpi: int
        """
        path = tmp_path / 'blocks.png'
        Image.new('L', SIZE, WHITE).save(path)
        facts = {
            VersionData.DPI.value: SCAN_DPI,
            VersionData.WIDTH_PX.value: SIZE[0],
            VersionData.HEIGHT_PX.value: SIZE[1],
            VersionData.BLOCKS.value: [PICTURE.to_data(1.0)],
        }
        params = {MODE: OutputMode.MIXED, METHOD: BinarizationMethod.SAUVOLA, OUTPUT_DPI: dpi, WINDOW: WINDOW_PX}

        result = run_on(Binarize(), path, tmp_path, params, facts=facts)

        [block] = result.data[VersionData.BLOCKS]
        assert Rect.from_data(block[LayoutRegion.RECT_KEY]) == PICTURE.rect.scaled(dpi / SCAN_DPI)
