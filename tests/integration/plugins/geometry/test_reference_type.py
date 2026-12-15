"""Reference glyph and scanner metadata tests for the book format."""

from pathlib import Path

import pytest
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.geometry import Rect
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

MODELS = ProcessingSettings().models_dir.resolve()
MODEL = MODELS / 'tessdata/rus.traineddata'


def test_uncalibrated_scans_cannot_move_a_known_physical_reference() -> None:
    """Verify only calibrated pages establish the type and DPI when one is available."""
    known = BlockMeasure(width=300, height=400, letters=20, dpi=300, line_height=None)
    wrong = BlockMeasure(width=600, height=800, letters=40, dpi=72, match=True, line_height=None)
    unknown = BlockMeasure(width=600, height=800, letters=40, dpi=None, match=True, line_height=None)
    assert BookSize([known, wrong, unknown]).by_the_book({}) == BookSize([known]).by_the_book({})


@pytest.mark.skipif(not MODEL.exists(), reason='Russian tessdata is not installed')
@pytest.mark.parametrize('tag', [0, 72])
def test_same_character_recovers_the_book_scale_with_bad_tags(tag: int, tmp_path: Path) -> None:
    """Verify a doubled scan with a missing or incorrect tag produces the same page as its source.

    :param tag: Absent or incorrect DPI.
    :type tag: int
    :param tmp_path: Test files.
    :type tmp_path: Path
    """
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    frame = Rect(left=61, top=81, width=518, height=728)
    rasters = []
    for factor, dpi in ((1, 300), (2, tag)):
        path = tmp_path / 'scan.png'
        with Image.open(SCANS_DIR / 'book_clean_page.jpg') as page:
            page.resize((page.width * factor, page.height * factor), Image.Resampling.NEAREST).save(path)
        measured = run_on(
            processor,
            path,
            tmp_path,
            {'trust_letter': True},
            facts={VersionData.CONTENT_FRAME: frame.scaled(factor).to_data(), VersionData.DPI: dpi},
        )
        assert measured.data[VersionData.REFERENCE_COUNT] > 0
        result = run_on(
            Normalize(),
            path,
            tmp_path,
            {'book_dpi': 300, 'letter_height': 9, 'page_width': 900, 'page_height': 1200},
            facts=measured.data,
        )
        assert result.image is not None
        with Image.open(result.image) as output:
            rasters.append(output.tobytes())
    assert rasters[0] == rasters[1]
