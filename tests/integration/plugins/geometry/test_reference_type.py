"""Reference glyph and scanner metadata tests for the book format."""

from pathlib import Path

import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.plugins.kit.heron import MODEL_NAME
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

MODELS = ProcessingSettings().models_dir.resolve()
MODEL = MODELS / 'tessdata/rus.traineddata'
MODEL_MISSING = 'Russian tessdata is not installed'
# A tag the scanner never wrote, which the step records in place of the one the page has
CORRECTED_DPI = 400.0
PAPER_WHITE = 255
BLANK_SIZE = (300, 400)


def test_uncalibrated_scans_cannot_move_a_known_physical_reference() -> None:
    """Verify only calibrated pages establish the type and DPI when one is available."""
    known = BlockMeasure(width=300, height=400, letters=20, dpi=300, line_height=None)
    wrong = BlockMeasure(width=600, height=800, letters=40, dpi=72, match=True, line_height=None)
    unknown = BlockMeasure(width=600, height=800, letters=40, dpi=None, match=True, line_height=None)
    assert BookSize([known, wrong, unknown]).by_the_book({}) == BookSize([known]).by_the_book({})


@pytest.mark.skipif(not MODEL.exists(), reason=MODEL_MISSING)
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


@pytest.mark.skipif(not MODEL.exists() or not (MODELS / MODEL_NAME).exists(), reason='Heron and Russian OCR required')
def test_body_reference_excludes_the_footnote(tmp_path: Path) -> None:
    """Use only paragraphs and list items on the full uncropped reference scan."""
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    source = SCANS_DIR / 'book_clean_page.jpg'
    all_text = run_on(processor, source, tmp_path)
    body = run_on(processor, source, tmp_path, {'body_only': True})
    assert 0 < body.data[VersionData.REFERENCE_COUNT] < all_text.data[VersionData.REFERENCE_COUNT]
    assert body.data[VersionData.REFERENCE_HEIGHT] == all_text.data[VersionData.REFERENCE_HEIGHT]


def test_rejected_scan_tags_cannot_change_the_margin_scale(tmp_path: Path) -> None:
    """Share the physical frame when none of the original DPI tags are reliable."""
    frames = []
    for tag in (0, 72, 600):
        placed = run_on(
            Normalize(),
            SCANS_DIR / 'book_clean_page.jpg',
            tmp_path,
            {'page_width': 900, 'page_height': 1200, 'letter_height': 9},
            facts={
                VersionData.REFERENCE_HEIGHT: 9,
                VersionData.MATCH_TYPE: True,
                VersionData.DPI: tag,
                VersionData.CONTENT_FRAME: Rect(left=61, top=81, width=518, height=728).to_data(),
            },
        )
        frames.append(placed.data[VersionData.CONTENT_FRAME])
        assert not placed.data.get(VersionData.DPI)
        assert placed.data[VersionData.SCAN_DPI] == tag
    assert frames[0] == frames[1] == frames[2]


def test_a_step_without_an_image_is_refused(tmp_path: Path) -> None:
    """Verify the step refuses an input that has no image before it looks for a model.

    :param tmp_path: Test files.
    :type tmp_path: Path
    """
    processor = TextSize()
    with pytest.raises(ConflictError, match=processor.spec.key):
        processor.run(StepInput(image=None, params=processor.validate_params({}), workdir=tmp_path))


@pytest.mark.skipif(not MODEL.exists(), reason=MODEL_MISSING)
def test_a_page_without_the_letter_is_sent_to_review_with_the_corrected_dpi(tmp_path: Path) -> None:
    """Verify a blank page with no content frame measures nothing, asks for review and keeps the corrected tag.

    :param tmp_path: Test files.
    :type tmp_path: Path
    """
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    path = tmp_path / 'blank.png'
    Image.new('L', BLANK_SIZE, PAPER_WHITE).save(path)
    measured = run_on(processor, path, tmp_path, {'source_dpi': CORRECTED_DPI, 'trust_letter': True})
    expect(measured.data[VersionData.DPI] == CORRECTED_DPI)
    expect(measured.data[VersionData.REFERENCE_COUNT] == 0)
    expect(not measured.data[VersionData.REFERENCE_HEIGHT])
    expect(measured.data[VersionData.MATCH_TYPE] is False)
    expect(measured.review == ReviewReason.LOW_CONFIDENCE)
    assert_expectations()
