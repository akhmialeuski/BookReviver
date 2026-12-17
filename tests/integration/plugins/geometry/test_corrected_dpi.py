"""Use explicit physical calibration alongside OCR reference matching."""

from pathlib import Path
from uuid import uuid4

import pytest
from attrs import evolve
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.geometry import Rect
from bookreviver.domain.ids import PageId
from bookreviver.domain.margins import MM_PER_INCH
from bookreviver.domain.versions import VersionData, physical_dpi
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.builders.domain import make_page_version
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

MODELS = ProcessingSettings().models_dir.resolve()
MODEL = MODELS / 'tessdata/rus.traineddata'
FRAME = Rect(left=61, top=81, width=518, height=728)
REFERENCE_DPI = 300
SCANNER_TAG = 72
REFERENCE_HEIGHT = 9
ORIGINAL = 1
DOUBLED = 2
NO_OVERRIDE = 0
MM_PER_METRE = 1000
# PNG stores integral pixels per metre. Rounding loses at most half a unit.
DPI_TOLERANCE = MM_PER_INCH / MM_PER_METRE / 2


@pytest.mark.parametrize('tag', [None, True, False, -REFERENCE_DPI, NO_OVERRIDE, float('nan'), float('inf')])
def test_invalid_tag_is_uncalibrated(tag: object) -> None:
    """Reject nonphysical scanner tags before scaling or encoding.

    :param tag: Invalid metadata.
    :type tag: object
    """
    assert physical_dpi(tag) is None


@pytest.mark.skipif(not MODEL.exists(), reason='Russian tessdata is not installed')
def test_corrected_scan_anchors_book(tmp_path: Path) -> None:
    """Match two copies with incorrect scanner tags using one explicit physical reference.

    :param tmp_path: Page versions and rendered output.
    :type tmp_path: Path
    """
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    pages = []
    measures = []
    for factor, override in ((ORIGINAL, REFERENCE_DPI), (DOUBLED, NO_OVERRIDE)):
        path = tmp_path / f'scan-{factor}.png'
        with Image.open(SCANS_DIR / 'book_clean_page.jpg') as page:
            page.resize((page.width * factor, page.height * factor), Image.Resampling.NEAREST).save(path)
        measured = run_on(
            processor,
            path,
            tmp_path,
            {'source_dpi': override, 'trust_letter': True},
            facts={VersionData.CONTENT_FRAME: FRAME.scaled(factor).to_data(), VersionData.DPI: SCANNER_TAG},
        )
        pages.append((path, measured.data))
        result = run_on(Normalize(), path, tmp_path, facts=measured.data)
        version = evolve(make_page_version(page_id=PageId(uuid4())), data=result.data)
        block = BlockMeasure.of(version)
        assert block is not None
        assert block.match
        assert block.calibrated_dpi == (override or None)
        measures.append(block)
    settings = BookSize(measures).by_the_book({})
    assert settings['book_dpi'] == REFERENCE_DPI
    assert settings['letter_height'] == REFERENCE_HEIGHT
    outputs = []
    for path, facts in pages:
        placed = run_on(Normalize(), path, tmp_path, settings, facts=facts)
        assert placed.image is not None
        with Image.open(placed.image) as image:
            for dpi in image.info['dpi']:
                assert dpi == pytest.approx(REFERENCE_DPI, abs=DPI_TOLERANCE)
            outputs.append((image.size, image.tobytes(), placed.data[VersionData.CONTENT_FRAME]))
    assert outputs[0] == outputs[1]
