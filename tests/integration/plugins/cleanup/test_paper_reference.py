"""Check calibration of the original swatches during binarization."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.step_settings import BinarizationMethod
from tests.harness.images.cleanup_pages import INK, PAPER, read_gray, run_step
from tests.harness.images.samples import save

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.core.plugins import Processor


class TestPaperReference:
    """Run both validation and the complete thresholding pipeline."""

    @pytest.mark.parametrize('paper', ['#00ff80', '#7F3F1F'])
    def test_invalid_paper(self, fx_binarize: Processor, paper: str) -> None:
        """Reject zero channels and stains indistinguishable from the substrate before processing.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param paper: Unusable substrate.
        :type paper: str
        """
        with pytest.raises(InvalidParametersError):
            fx_binarize.validate_params({'paper_rgb': paper, 'stain_rgb': '#7F3F1F'})

    def test_yellow_paper(self, fx_binarize: Processor, tmp_path: Path) -> None:
        """Recover ink on an ochre page from uncorrected colour samples.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Work directory.
        :type tmp_path: Path
        """
        scan = Image.new('RGB', (240, 320), '#e6ca9b')
        scan.paste('#733213', (80, 60, 90, 250))
        scan.paste('#1c6526', (30, 100, 210, 110))
        scan.paste('#73654d', (116, 70, 120, 90))
        source = save(image=scan, path=tmp_path / 'page.png')
        output = run_step(
            fx_binarize,
            source,
            tmp_path,
            {
                'method': BinarizationMethod.SAUVOLA,
                'stain_strength': 1.0,
                'two_stains': True,
                'paper_rgb': '#e6ca9b',
                'ink_rgb': '#73654d',
                'stain_rgb': '#733213',
                'second_stain_rgb': '#1c6526',
                'illumination_span': 41,
            },
        )
        assert output.image is not None
        expected = np.full((320, 240), PAPER, dtype=np.uint8)
        expected[70:90, 116:120] = INK
        np.testing.assert_array_equal(read_gray(output.image), expected)
