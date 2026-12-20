"""Tests for the suppression of show-through that Binarize runs, on a drawn sheet and on a real scan."""

from typing import TYPE_CHECKING

import cv2
import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.step_settings import BinarizationMethod, OcrLanguage, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.stroke_topology import INK_CONNECTIVITY
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

if TYPE_CHECKING:
    from pathlib import Path

# A sheet with a black stroke of the front, a faint stroke of the back and a picture in the faint tone
SHEET = (240, 240)
FRONT = (40, 40, 46, 160)
BACK = (116, 40, 122, 160)
BACK_TONE = 168
PICTURE = Block(kind=BlockKind.PICTURE, rect=Rect(left=145, top=30, width=65, height=160), score=None)
FADED_PRINT = LayoutRegion(kind=BlockKind.TEXT, rect=Rect(left=100, top=30, width=40, height=160))
FRONT_POINT = (43, 70)
BACK_POINT = (119, 70)
PICTURE_POINT = (175, 70)
SCAN_DPI = 300
PRINT_DPI = 600
# A page photographed on its binding, which shows the print of its other side
BINDING_SCAN: Path = SCANS_DIR / 'book_scan_on_binding.jpg'
# The parameters of Binarize and the keys of the report of the reconstruction
SHOW_THROUGH: str = 'suppress_showthrough'
PROTECTION: str = 'protect_faint_symbols'
METHOD: str = 'method'
MODE: str = 'mode'
LANGUAGE: str = 'language'
ISOLATE_PICTURES: str = 'isolate_pictures'
ORIGINAL_PICTURES: str = 'original_pictures'
OUTPUT_DPI: str = 'output_dpi'
RESCUED: str = 'rescued_components'
EXCLUDED: str = 'excluded_components'


class TestBinarizeShowthrough:
    """Tests for Binarize.run with the show-through of the back suppressed."""

    @pytest.mark.parametrize('dpi', [SCAN_DPI, PRINT_DPI])
    def test_mixed_picture_and_faded_block(self, tmp_path: Path, dpi: int) -> None:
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
                MODE: OutputMode.MIXED,
                METHOD: BinarizationMethod.SAUVOLA,
                ISOLATE_PICTURES: True,
                ORIGINAL_PICTURES: True,
                OUTPUT_DPI: dpi,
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

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_symbol_recovery_on_a_bound_scan(self, tmp_path: Path) -> None:
        """Check actual restored component identities independently of the OCR transcription.

        :param tmp_path: Isolated classifier outputs.
        :type tmp_path: Path
        """
        processor = Binarize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        masks = []
        reports = []

        for suppress, protect in ((False, False), (True, False), (True, True)):
            params = {
                METHOD: BinarizationMethod.SAUVOLA,
                LANGUAGE: OcrLanguage.RUS,
                SHOW_THROUGH: suppress,
                PROTECTION: protect,
            }
            result = run_on(processor, BINDING_SCAN, tmp_path, params)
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
