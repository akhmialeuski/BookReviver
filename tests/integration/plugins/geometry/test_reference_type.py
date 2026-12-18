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
from bookreviver.plugins.kit.cv_image import WHITE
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


@pytest.mark.skipif(not MODEL.exists(), reason=MODEL_MISSING)
def test_rare_letter_requires_sufficient_evidence(tmp_path: Path) -> None:
    """Check samples, review and repeated letters against the real OCR engine.

    :param tmp_path: Processing directory.
    :type tmp_path: Path
    """
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    src = SCANS_DIR / 'book_clean_page.jpg'
    minimum = 15
    params = {'letter': 'э', 'minimum_confidence': 80, 'minimum_count': minimum, 'trust_letter': True}
    facts = {VersionData.CONTENT_FRAME.value: Rect(left=61, top=81, width=518, height=728).to_data()}
    rare = run_on(processor, src, tmp_path, params, facts=facts)
    assert 0 < rare.data[VersionData.REFERENCE_COUNT] < minimum
    assert rare.review is not None
    assert not rare.data[VersionData.MATCH_TYPE]
    assert not rare.data[VersionData.REFERENCE_HEIGHT]
    group = run_on(processor, src, tmp_path, {**params, 'additional_letters': 'оесооэ'}, facts=facts)
    stats = group.data[VersionData.REFERENCE_GLYPHS]
    assert set(stats) == set('эоес')
    assert stats['э'] == rare.data[VersionData.REFERENCE_GLYPHS]['э']
    assert group.data[VersionData.REFERENCE_COUNT] == sum(v['count'] for v in stats.values())
    assert group.data[VersionData.MATCH_TYPE]
    assert group.review is None
    assert {v['height'] for v in stats.values()} == {group.data[VersionData.REFERENCE_HEIGHT]}


@pytest.mark.parametrize('tag', [None, 72, 600])
def test_unreliable_resolution_cannot_change_the_book_pitch(tag: int | None) -> None:
    """Ignore raw line spacing when a trusted physical measurement is available.

    :param tag: Absent or superseded DPI.
    :type tag: int | None
    """
    reference = BlockMeasure(width=518, height=728, letters=9, dpi=300, line_height=20)
    other = BlockMeasure(width=1036, height=1456, letters=18, dpi=tag, match=True, line_height=40)
    original = BookSize([reference])
    mixed = BookSize([reference, other])
    assert mixed.by_the_book({}) == original.by_the_book({})
    assert mixed.measured({}) == original.measured({})


def test_pitch_uses_the_glyph_ratio_when_only_the_short_page_has_dpi() -> None:
    """The measured reference letter remains usable when its page has a single line."""
    title = BlockMeasure(width=518, height=100, letters=9, dpi=300, line_height=None)
    other = BlockMeasure(width=1036, height=1456, letters=18, dpi=72, match=True, line_height=40)
    target = BookSize([title, other])
    assert target.by_the_book({})['line_height'] == 20
    assert target.measured({})['line_height'] == 20


@pytest.mark.skipif(not MODEL.exists(), reason=MODEL_MISSING)
def test_fractional_frame_matches_placement_pixels(tmp_path: Path) -> None:
    """Measure the same pixels as Margins and abstain for empty intersections."""
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    fractional, integral, outside = (
        run_on(
            processor,
            SCANS_DIR / 'book_clean_page.jpg',
            tmp_path,
            {'additional_letters': 'есэ', 'trust_letter': True},
            facts={VersionData.CONTENT_FRAME: frame.to_data()},
        )
        for frame in (
            Rect(left=61.6, top=81.6, width=516.8, height=726.8),
            Rect(left=61, top=81, width=518, height=728),
            Rect(left=-10, top=0, width=10, height=200),
        )
    )
    assert integral.data[VersionData.REFERENCE_COUNT] > 0
    assert fractional.data[VersionData.REFERENCE_GLYPHS] == integral.data[VersionData.REFERENCE_GLYPHS]
    assert outside.data[VersionData.REFERENCE_COUNT] == 0
    assert not outside.data[VersionData.MATCH_TYPE]
    assert outside.review is not None


@pytest.mark.skipif(not MODEL.exists(), reason=MODEL_MISSING)
def test_minimum_distinct_lines_controls_dpi_override(tmp_path: Path) -> None:
    """Retain statistics for review when too few different lines have the requested characters.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    """
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    source = SCANS_DIR / 'book_clean_page.jpg'
    params: dict[str, object] = {
        'additional_letters': '\N{CYRILLIC SMALL LETTER IE}\N{CYRILLIC SMALL LETTER ES}',
        'trust_letter': True,
        'balance_lines': True,
    }
    sample = run_on(processor, source, tmp_path, params)
    lines = sample.data[VersionData.REFERENCE_LINES]
    assert sample.data[VersionData.REFERENCE_COUNT] > lines > 1
    accepted = run_on(processor, source, tmp_path, {**params, 'minimum_lines': lines})
    rejected = run_on(processor, source, tmp_path, {**params, 'minimum_lines': lines + 1})
    assert accepted.data[VersionData.MATCH_TYPE]
    assert accepted.data[VersionData.REFERENCE_HEIGHT] == sample.data[VersionData.REFERENCE_HEIGHT]
    assert not rejected.data[VersionData.MATCH_TYPE]
    assert rejected.data[VersionData.REFERENCE_HEIGHT] == 0
    assert rejected.data[VersionData.REFERENCE_GLYPHS] == sample.data[VersionData.REFERENCE_GLYPHS]
    assert rejected.review is not None


EMPTY_SCAN = (240, 240)


@pytest.mark.skipif(not MODEL.exists(), reason=MODEL_MISSING)
def test_iterator_without_symbols_is_a_missing_reference(tmp_path: Path) -> None:
    """A blank scan has an iterator on which reading symbol text would raise.

    :param tmp_path: Isolated blank scan.
    :type tmp_path: Path
    """
    source = tmp_path / 'blank.png'
    Image.new('L', EMPTY_SCAN, WHITE).save(source)
    processor = TextSize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    result = run_on(processor, source, tmp_path, {'trust_letter': True})
    assert result.review is ReviewReason.LOW_CONFIDENCE
    assert result.data[VersionData.REFERENCE_COUNT] == 0
    assert not result.data[VersionData.MATCH_TYPE]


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
