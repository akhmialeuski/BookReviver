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

    @pytest.mark.parametrize(
        ('paper', 'bounded'),
        [((251, 211, 123), False), ((235, 187, 90), False), ((230, 202, 155), False), ((255, 180, 120), True)],
    )
    def test_crossing_stains_on_yellow_paper(
        self, fx_binarize: Processor, tmp_path: Path, paper: tuple[int, int, int], *, bounded: bool
    ) -> None:
        """Recover the exact foreground through crossing stains, including dark intersections.

        :param fx_binarize: Processor under test.
        :type fx_binarize: Processor
        :param tmp_path: Processing directory.
        :type tmp_path: Path
        :param bounded: Whether both swatches specify the maximum stain densities.
        :type bounded: bool
        :param paper: Unprinted paper RGB.
        :type paper: tuple[int,int,int]
        """
        rows, cols = np.indices((320, 240))
        ink = (abs(rows % 32 - 16) < 2) & (cols > 15) & (cols < 225)
        layers = np.full((*ink.shape, 3), PAPER + 1, dtype=np.int32)
        layers[ink] //= 2
        inside = (rows >= 15) & (cols >= 15) & (rows < 305) & (cols < 225)
        layers[inside & ((rows + cols) % 90 < 14)] //= [2, 4, 8]
        layers[inside & ((cols - rows) % 90 < 16)] //= [8, 2, 4]
        scan = np.rint((layers - 1) * np.array(paper) / PAPER).astype(np.uint8)
        source = save(image=Image.fromarray(scan), path=tmp_path / 'cross.png')
        samples = np.array([[127, 127, 127], [127, 63, 31], [31, 127, 63], [255, 255, 255]])
        stroke, first, second, base = (
            '#' + row.tobytes().hex() for row in np.rint(samples * np.array(paper) / PAPER).astype(np.uint8)
        )
        output = run_step(
            fx_binarize,
            source,
            tmp_path,
            {
                'method': BinarizationMethod.SAUVOLA,
                'two_stains': True,
                'stain_strength': 1.0,
                'illumination_span': 41,
                'paper_rgb': base,
                'bound_stains': bounded,
                'ink_rgb': stroke,
                'stain_rgb': first,
                'second_stain_rgb': second,
            },
        )
        assert output.image is not None
        np.testing.assert_array_equal(read_gray(output.image) == INK, ink)
