"""Tests for the text_size processor, which measures the reference letter and the resolution of a scan."""

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import Mock, patch

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect
from PIL import Image
from tesserocr import PT, PyResultIterator

from bookreviver.domain.errors import ConflictError, InvalidParametersError
from bookreviver.domain.geometry import ContentBox, Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.text_scale import PERCENT, TypeMethod, TypeParam
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.normalize_book import BlockMeasure
from bookreviver.plugins.geometry.text_size import GLYPH_COUNT, GLYPH_HEIGHT, TEXT_SIZE_KEY, TextSize
from bookreviver.plugins.geometry.text_size_book import sample_of
from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.tess import ANY_CONFIDENCE, FULL_CONFIDENCE, recognized_symbols
from bookreviver.ports.processing import FULL_SCALE, ProcessorSettings, StepInput
from tests.harness.builders.domain import make_page, make_page_version
from tests.harness.builders.geometry_books import sheet
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import HERON_MISSING, HERON_MODEL, MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap

# A tag the scanner never wrote, which the step records in place of the one the page has
CORRECTED_DPI = 400.0
PAPER_WHITE = 255
BLANK_SIZE = (300, 400)
EMPTY_SCAN = (240, 240)
# The parameters of the step
BODY_ONLY: str = 'body_only'
LETTER: str = 'letter'
MINIMUM_CONFIDENCE: str = 'minimum_confidence'
MINIMUM_COUNT: str = 'minimum_count'
ADDITIONAL_LETTERS: str = 'additional_letters'
TRUST_LETTER: str = 'trust_letter'
BALANCE_LINES: str = 'balance_lines'
MINIMUM_LINES: str = 'minimum_lines'
SOURCE_DPI: str = 'source_dpi'
MAX_NOTE_REDUCTION: str = 'max_note_reduction'
# Doubles of the engine and of the symbols it reads, whose one letter of the body sits on an ordinary baseline
ENGINE: str = 'bookreviver.plugins.geometry.text_size.tesseract'
ITERATE: str = 'bookreviver.plugins.kit.tess.iterate_level'
DETECT: str = 'bookreviver.plugins.geometry.text_size.detect'
REFERENCE: str = '\N{CYRILLIC SMALL LETTER O}'
BODY_BOX: tuple[int, int, int, int] = (32, 40, 42, 54)
CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
MOCKED_PARAMS: dict[str, object] = {LETTER: REFERENCE, MINIMUM_CONFIDENCE: FULL_CONFIDENCE, TRUST_LETTER: True}
RECOGNIZE: str = 'bookreviver.plugins.geometry.text_size.recognized_symbols'
# Targets of a book other than the ones the clean page has
BOOK_TARGETS: dict[str, float] = {TypeParam.BOOK_DPI: 400.0, TypeParam.LETTER_HEIGHT: 14.0, TypeParam.LINE_HEIGHT: 30.0}
# A paragraph of the body with a smaller region nested in its foot
PARAGRAPH: Rect = Rect(left=20, top=20, width=320, height=500)
SMALL_BOX: tuple[int, int, int, int] = (32, 450, 40, 460)
NESTED_NOTE: Rect = Rect(left=20, top=420, width=300, height=80)
# A frame that holds the paragraph and a footnote below it, and how far the footnote may be reduced, in percent
NOTE_REDUCTION: float = 8.0
PREVIEW_SCALE: float = 0.5
SELECTED: Rect = Rect(left=20, top=20, width=320, height=640)
BELOW: Rect = Rect(left=20, top=560, width=300, height=80)
DETECTIONS: list[Block] = [Block(BlockKind.TEXT, PARAGRAPH, None), Block(BlockKind.FOOTNOTE, BELOW, None)]
# The resolution of a scan and of a book twice as fine, and a line height the type of the book is set at
SCAN_DPI: float = 300.0
FINE_DPI: float = 600.0
BOOK_LINE_PX: float = 40.0
# Tags of the scans of one page, none of which a matched letter trusts
UNRELIABLE_TAGS: tuple[int, ...] = (0, 72, 600)
CLEAN_FRAME: Rect = Rect(left=61, top=81, width=518, height=728)
REFERENCE_PX: int = BODY_BOX[3] - BODY_BOX[1]
# A sheet the tests place the clean page on, larger than its block at any of the factors they give
PLACING_PAGE: dict[str, int] = {NormalizeParam.PAGE_WIDTH: 900, NormalizeParam.PAGE_HEIGHT: 1200}
# The height of the stems of one line, which as many dust specks under it must not outvote
STEM_PX: int = 20
# A dark border a scanner leaves round a sheet, the distance between the lines of the sheet and the target of the book
BORDER_PX: int = 80
BORDER_TONE: int = 30
SHEET_LINE_HEIGHT_PX: float = 28.0
BOOK_LINE_HEIGHT_PX: float = 30.0
PITCH_TOLERANCE_PX: float = 0.5
SCALE_TOLERANCE: float = 0.01


def _letter() -> Mock:
    """Create a recognised reference on an ordinary baseline.

    :returns: Symbol iterator for one printed letter.
    :rtype: Mock
    """
    item = Mock(spec=PyResultIterator)

    item.Empty.return_value = False
    item.GetUTF8Text.return_value = REFERENCE
    item.SymbolIsSuperscript.return_value = False
    item.SymbolIsSubscript.return_value = False
    item.SymbolIsDropcap.return_value = False

    item.BlockType.return_value = PT.FLOWING_TEXT
    item.Confidence.return_value = FULL_CONFIDENCE
    item.BoundingBox.return_value = BODY_BOX

    return item


class TestTextSize:
    """Tests for TextSize.run."""

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    @pytest.mark.parametrize('tag', [0, 72])
    def test_same_character_recovers_the_book_scale_with_bad_tags(self, tag: int, tmp_path: Path) -> None:
        """Verify a doubled scan with a missing or incorrect tag produces the same page as its source.

        :param tag: Absent or incorrect DPI.
        :type tag: int
        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        frame = Rect(left=61, top=81, width=518, height=728)
        rasters = []

        for factor, dpi in ((1, 300), (2, tag)):
            path = tmp_path / 'scan.png'
            with Image.open(CLEAN_PAGE) as page:
                page.resize((page.width * factor, page.height * factor), Image.Resampling.NEAREST).save(path)

            measured = run_on(
                processor,
                path,
                tmp_path,
                {TRUST_LETTER: True, TypeParam.BOOK_DPI: 300, TypeParam.LETTER_HEIGHT: 9},
                facts={VersionData.CONTENT_FRAME: frame.scaled(factor).to_data(), VersionData.DPI: dpi},
            )

            assert measured.data[VersionData.REFERENCE_COUNT] > 0

            result = run_on(
                Normalize(),
                path,
                tmp_path,
                {NormalizeParam.PAGE_WIDTH: 900, NormalizeParam.PAGE_HEIGHT: 1200},
                facts=measured.data,
            )

            assert result.image is not None

            with Image.open(result.image) as output:
                rasters.append(output.tobytes())

        assert rasters[0] == rasters[1]

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    @pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
    def test_body_reference_excludes_the_footnote(self, tmp_path: Path) -> None:
        """Use only paragraphs and list items on the full uncropped reference scan.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        source = CLEAN_PAGE

        all_text = run_on(processor, source, tmp_path)
        body = run_on(processor, source, tmp_path, {BODY_ONLY: True})

        assert 0 < body.data[VersionData.REFERENCE_COUNT] < all_text.data[VersionData.REFERENCE_COUNT]
        assert body.data[VersionData.REFERENCE_HEIGHT] == all_text.data[VersionData.REFERENCE_HEIGHT]

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_rare_letter_requires_sufficient_evidence(self, tmp_path: Path) -> None:
        """Check samples, review and repeated letters against the real OCR engine.

        :param tmp_path: Processing directory.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))
        src = CLEAN_PAGE
        minimum = 15
        params = {LETTER: 'э', MINIMUM_CONFIDENCE: 80, MINIMUM_COUNT: minimum, TRUST_LETTER: True}
        facts = {VersionData.CONTENT_FRAME.value: Rect(left=61, top=81, width=518, height=728).to_data()}

        rare = run_on(processor, src, tmp_path, params, facts=facts)
        assert 0 < rare.data[VersionData.REFERENCE_COUNT] < minimum
        assert rare.review is not None
        assert not rare.data[VersionData.MATCH_TYPE]
        assert not rare.data[VersionData.REFERENCE_HEIGHT]

        group = run_on(processor, src, tmp_path, {**params, ADDITIONAL_LETTERS: 'оесооэ'}, facts=facts)
        stats = group.data[VersionData.REFERENCE_GLYPHS]

        assert set(stats) == set('эоес')
        assert stats['э'] == rare.data[VersionData.REFERENCE_GLYPHS]['э']
        assert group.data[VersionData.REFERENCE_COUNT] == sum(v[GLYPH_COUNT] for v in stats.values())
        assert group.data[VersionData.MATCH_TYPE]
        assert group.review is None
        assert {v[GLYPH_HEIGHT] for v in stats.values()} == {group.data[VersionData.REFERENCE_HEIGHT]}

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_fractional_frame_matches_placement_pixels(self, tmp_path: Path) -> None:
        """Measure the same pixels as Margins and abstain for empty intersections.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        fractional, integral, outside = (
            run_on(
                processor,
                CLEAN_PAGE,
                tmp_path,
                {ADDITIONAL_LETTERS: 'есэ', TRUST_LETTER: True},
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

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_minimum_distinct_lines_controls_dpi_override(self, tmp_path: Path) -> None:
        """Retain statistics for review when too few different lines have the requested characters.

        :param tmp_path: Output directory.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))
        source = CLEAN_PAGE

        params: dict[str, object] = {
            ADDITIONAL_LETTERS: '\N{CYRILLIC SMALL LETTER IE}\N{CYRILLIC SMALL LETTER ES}',
            TRUST_LETTER: True,
            BALANCE_LINES: True,
        }

        sample = run_on(processor, source, tmp_path, params)
        lines = sample.data[VersionData.REFERENCE_LINES]
        assert sample.data[VersionData.REFERENCE_COUNT] > lines > 1

        accepted = run_on(processor, source, tmp_path, {**params, MINIMUM_LINES: lines})
        rejected = run_on(processor, source, tmp_path, {**params, MINIMUM_LINES: lines + 1})

        assert accepted.data[VersionData.MATCH_TYPE]
        assert accepted.data[VersionData.REFERENCE_HEIGHT] == sample.data[VersionData.REFERENCE_HEIGHT]
        assert not rejected.data[VersionData.MATCH_TYPE]
        assert rejected.data[VersionData.REFERENCE_HEIGHT] == 0
        assert rejected.data[VersionData.REFERENCE_GLYPHS] == sample.data[VersionData.REFERENCE_GLYPHS]
        assert rejected.review is not None

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_iterator_without_symbols_is_a_missing_reference(self, tmp_path: Path) -> None:
        """A blank scan has an iterator on which reading symbol text would raise.

        :param tmp_path: Isolated blank scan.
        :type tmp_path: Path
        """
        source = tmp_path / 'blank.png'
        Image.new('L', EMPTY_SCAN, WHITE).save(source)

        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        result = run_on(processor, source, tmp_path, {TRUST_LETTER: True})
        assert result.review is ReviewReason.LOW_CONFIDENCE
        assert result.data[VersionData.REFERENCE_COUNT] == 0
        assert not result.data[VersionData.MATCH_TYPE]

    @pytest.mark.parametrize('recorded', [False, True])
    def test_a_rejected_reference_brings_the_page_only_to_the_resolution(
        self, tmp_path: Path, *, recorded: bool
    ) -> None:
        """Verify a page whose letters were rejected keeps the conversion of its resolution and records no line height.

        A page of footnotes alone gives no reference letter, so its line height is not the one of the body either, and
        Margins places it at the resolution of the book alone.

        :param tmp_path: Test files.
        :type tmp_path: Path
        :param recorded: Whether Select content recorded the line height of the frame.
        :type recorded: bool
        """
        facts: dict[str, object] = {VersionData.DPI: SCAN_DPI, VersionData.CONTENT_FRAME: CLEAN_FRAME.to_data()}
        if recorded:
            facts[VersionData.LINE_HEIGHT_PX] = BOOK_LINE_PX / 2
        params = {**MOCKED_PARAMS, TypeParam.BOOK_DPI: FINE_DPI, TypeParam.LINE_HEIGHT: BOOK_LINE_PX}

        with patch(ENGINE), patch(ITERATE, return_value=[]):
            measured = run_on(TextSize(), CLEAN_PAGE, tmp_path, params, facts=facts)
        placed = run_on(Normalize(), CLEAN_PAGE, tmp_path, facts=measured.data)

        expect(measured.review is ReviewReason.LOW_CONFIDENCE)
        expect(measured.data[VersionData.TYPE_SCALE] == pytest.approx(FINE_DPI / SCAN_DPI))
        expect(VersionData.LINE_HEIGHT_PX not in measured.data)
        expect(placed.data[VersionData.BLOCK_SCALE] == pytest.approx(FINE_DPI / SCAN_DPI))
        expect(VersionData.LINE_HEIGHT_PX not in placed.data)
        assert_expectations()

    def test_unreliable_tags_leave_the_page_without_a_resolution(self, tmp_path: Path) -> None:
        """Verify a matched letter places the page alike whatever its scan was tagged, and gives it no resolution.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        frames = []
        params = {**MOCKED_PARAMS, TypeParam.LETTER_HEIGHT: REFERENCE_PX}

        for tag in UNRELIABLE_TAGS:
            facts: MetadataMap = {VersionData.DPI: tag, VersionData.CONTENT_FRAME: CLEAN_FRAME.to_data()}
            with patch(ENGINE), patch(ITERATE, return_value=[_letter()]):
                measured = run_on(TextSize(), CLEAN_PAGE, tmp_path, params, facts=facts)
            placed = run_on(Normalize(), CLEAN_PAGE, tmp_path, PLACING_PAGE, facts=measured.data)

            frames.append(placed.data[VersionData.CONTENT_FRAME])
            expect(measured.data[VersionData.SCAN_DPI] == tag)
            expect(not placed.data.get(VersionData.DPI))

        expect(frames.count(frames[0]) == len(UNRELIABLE_TAGS))
        assert_expectations()

    def test_many_tiny_specks_do_not_outvote_the_ink_of_one_line(self, tmp_path: Path) -> None:
        """Verify the letter height the ink gives is the height of the stems of a line with a row of dust under it.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        page = Image.new('L', (STEM_PX * 15, STEM_PX * 2), PAPER_WHITE)
        for left in range(0, page.width, STEM_PX):
            page.paste(0, (left, 0, left + STEM_PX // 4, STEM_PX))
        for x in range(0, page.width, 3):
            page.putpixel((x, page.height - 1), 0)
        path = tmp_path / 'line.png'
        page.save(path)

        measured = run_on(TextSize(), path, tmp_path, {TypeParam.METHOD: TypeMethod.LINES})

        assert measured.data[VersionData.GLYPH_HEIGHT] == STEM_PX

    def test_a_change_of_size_over_a_hundred_percent_is_refused(self) -> None:
        """Verify the limit of the change of the type cannot exceed the whole of its size."""
        with pytest.raises(InvalidParametersError, match=TEXT_SIZE_KEY):
            TextSize().validate_params({TypeParam.MAX_SCALE_CHANGE: PERCENT + 1})

    def test_a_step_without_an_image_is_refused(self, tmp_path: Path) -> None:
        """Verify the step refuses an input that has no image before it looks for a model.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        processor = TextSize()
        with pytest.raises(ConflictError, match=processor.spec.key):
            processor.run(StepInput(image=None, params=processor.validate_params({}), workdir=tmp_path))

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    def test_a_page_without_the_letter_is_sent_to_review_with_the_corrected_dpi(self, tmp_path: Path) -> None:
        """Verify a blank page with no content frame measures nothing, asks for review and keeps the corrected tag.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        path = tmp_path / 'blank.png'
        Image.new('L', BLANK_SIZE, PAPER_WHITE).save(path)

        measured = run_on(processor, path, tmp_path, {SOURCE_DPI: CORRECTED_DPI, TRUST_LETTER: True})

        expect(measured.data[VersionData.DPI] == CORRECTED_DPI)
        expect(measured.data[VersionData.REFERENCE_COUNT] == 0)
        expect(not measured.data[VersionData.REFERENCE_HEIGHT])
        expect(measured.data[VersionData.MATCH_TYPE] is False)
        expect(measured.review == ReviewReason.LOW_CONFIDENCE)

        assert_expectations()

    @pytest.mark.parametrize('valid', [False, True])
    def test_only_body_type_can_override_the_scan_dpi(self, tmp_path: Path, *, valid: bool) -> None:
        """Discard non-body symbols and trust an exact confidence boundary only for ordinary print.

        :param tmp_path: Working directory for Text size.
        :type tmp_path: Path
        :param valid: Include one eligible letter alongside the rejected ones.
        :type valid: bool
        """
        caption, initial, upper, lower, uncertain, other = (
            _letter(),
            _letter(),
            _letter(),
            _letter(),
            _letter(),
            _letter(),
        )

        caption.BlockType.return_value = PT.CAPTION_TEXT
        initial.SymbolIsDropcap.return_value = True
        upper.SymbolIsSuperscript.return_value = True
        lower.SymbolIsSubscript.return_value = True
        uncertain.Confidence.return_value = ANY_CONFIDENCE
        other.GetUTF8Text.return_value = REFERENCE.upper()

        symbols = [caption, initial, upper, lower, uncertain, other]
        if valid:
            symbols.append(_letter())

        with patch(ENGINE), patch(ITERATE, return_value=symbols):
            output = run_on(TextSize(), CLEAN_PAGE, tmp_path, MOCKED_PARAMS)

        assert output.data[VersionData.REFERENCE_COUNT] == int(valid)
        assert output.data[VersionData.MATCH_TYPE] is valid
        assert output.review is (None if valid else ReviewReason.LOW_CONFIDENCE)

    def test_no_iterator_cannot_override_dpi(self, tmp_path: Path) -> None:
        """An empty recognition result cannot supply a reference height.

        :param tmp_path: Working directory for Text size.
        :type tmp_path: Path
        """
        with patch(ENGINE) as create:
            create.return_value.__enter__.return_value.GetIterator.return_value = None
            output = run_on(TextSize(), CLEAN_PAGE, tmp_path, MOCKED_PARAMS)
        assert output.review is ReviewReason.LOW_CONFIDENCE
        assert not output.data[VersionData.MATCH_TYPE]

    @pytest.mark.parametrize(
        'kind', [BlockKind.FOOTNOTE, BlockKind.CAPTION, BlockKind.SECTION_HEADER, BlockKind.PICTURE]
    )
    @pytest.mark.parametrize('body_first', [False, True])
    def test_nested_region_cannot_outvote_body_type(self, tmp_path: Path, kind: BlockKind, *, body_first: bool) -> None:
        """Reject ambiguous letter centres even when an enclosing text rectangle also contains them.

        :param tmp_path: Working folder for the measured scan.
        :type tmp_path: Path
        :param kind: Non-body class inside the paragraph.
        :type kind: BlockKind
        :param body_first: Order of the model detections.
        :type body_first: bool
        """
        body = Block(BlockKind.TEXT, PARAGRAPH, None)
        note = Block(kind, NESTED_NOTE, None)
        regions = [body, note] if body_first else [note, body]

        small = _letter()
        small.BoundingBox.return_value = SMALL_BOX

        params = {**MOCKED_PARAMS, BODY_ONLY: True}
        with patch(ENGINE), patch(DETECT, return_value=regions), patch(ITERATE, return_value=[_letter(), small, small]):
            result = run_on(TextSize(), CLEAN_PAGE, tmp_path, params)

        assert result.data[VersionData.REFERENCE_HEIGHT] == BODY_BOX[3] - BODY_BOX[1]
        assert result.data[VersionData.REFERENCE_COUNT] == 1
        assert result.data[VersionData.REFERENCE_LINES] == 1
        assert result.data[VersionData.MATCH_TYPE] is True

        with patch(ENGINE), patch(DETECT, return_value=regions), patch(ITERATE, return_value=[small]):
            ambiguous = run_on(TextSize(), CLEAN_PAGE, tmp_path, params)
        assert ambiguous.review is ReviewReason.LOW_CONFIDENCE
        assert not ambiguous.data[VersionData.MATCH_TYPE]

    @pytest.mark.parametrize('scale', [PREVIEW_SCALE, FULL_SCALE])
    @pytest.mark.parametrize('body_only', [False, True])
    def test_height_alone_never_changes_the_crop(self, tmp_path: Path, scale: float, *, body_only: bool) -> None:
        """Share Heron inference and preserve unscaled evidence across both passes.

        :param tmp_path: Geometry output directory.
        :type tmp_path: Path
        :param scale: Preview or full resolution.
        :type scale: float
        :param body_only: Also restrict OCR to body regions.
        :type body_only: bool
        """
        frame = SELECTED.scaled(1 / scale)
        facts = {VersionData.CONTENT_FRAME.value: frame.to_data()}
        params = {**MOCKED_PARAMS, MAX_NOTE_REDUCTION: NOTE_REDUCTION, BODY_ONLY: body_only}

        with patch(ENGINE), patch(DETECT, return_value=DETECTIONS) as detect, patch(ITERATE, return_value=[_letter()]):
            measured = run_on(TextSize(), CLEAN_PAGE, tmp_path, params, facts=facts, scale=scale)

        detect.assert_called_once()
        assert measured.data[VersionData.CONTENT_FRAME] == frame.to_data()
        assert measured.data[VersionData.BODY_HEIGHT_PX] == PARAGRAPH.height / scale

        placed = run_on(Normalize(), CLEAN_PAGE, tmp_path, facts=measured.data, scale=scale)
        assert placed.data[VersionData.CONTENT_BOX] == frame.to_data()

        version = evolve(make_page_version(page_id=make_page().id), data=placed.data)
        block = BlockMeasure.of(version)
        assert block is not None
        assert block.body_height == PARAGRAPH.height / scale
        assert block.height == frame.height
        assert block.note_min_scale == pytest.approx(1 - NOTE_REDUCTION / PERCENT)

        manual = ContentBox(**frame.to_data())
        edited = run_on(Normalize(), CLEAN_PAGE, tmp_path, facts=measured.data, edit=manual, scale=scale)
        assert VersionData.BODY_HEIGHT_PX not in edited.data
        assert VersionData.NOTE_MIN_SCALE not in edited.data

    def test_disabled_height_discards_old_measurement(self, tmp_path: Path) -> None:
        """Prevent stale measurements from surviving a change of settings.

        :param tmp_path: Geometry output directory.
        :type tmp_path: Path
        """
        facts = {
            VersionData.CONTENT_FRAME.value: SELECTED.to_data(),
            VersionData.BODY_HEIGHT_PX.value: PARAGRAPH.height,
        }

        with patch(ENGINE), patch(DETECT) as detect, patch(ITERATE, return_value=[_letter()]):
            result = run_on(TextSize(), CLEAN_PAGE, tmp_path, MOCKED_PARAMS, facts=facts)

        detect.assert_not_called()
        assert VersionData.BODY_HEIGHT_PX not in result.data

    def test_reduction_without_a_selection_runs_no_layout(self, tmp_path: Path) -> None:
        """Verify a page without a content frame keeps its complete height and costs no Heron run.

        :param tmp_path: Geometry output directory.
        :type tmp_path: Path
        """
        params = {**MOCKED_PARAMS, MAX_NOTE_REDUCTION: NOTE_REDUCTION}

        with patch(ENGINE), patch(DETECT) as detect, patch(ITERATE, return_value=[_letter()]):
            result = run_on(TextSize(), CLEAN_PAGE, tmp_path, params)

        detect.assert_not_called()
        assert VersionData.BODY_HEIGHT_PX not in result.data

    def test_ordinary_paragraph_needs_no_note_reserve(self, tmp_path: Path) -> None:
        """A page without detached bands must remain an ordinary reference.

        :param tmp_path: Geometry output directory.
        :type tmp_path: Path
        """
        facts = {VersionData.CONTENT_FRAME.value: SELECTED.to_data()}
        params = {**MOCKED_PARAMS, MAX_NOTE_REDUCTION: NOTE_REDUCTION}

        with patch(ENGINE), patch(DETECT, return_value=[DETECTIONS[0]]), patch(ITERATE, return_value=[_letter()]):
            result = run_on(TextSize(), CLEAN_PAGE, tmp_path, params, facts=facts)

        assert VersionData.BODY_HEIGHT_PX not in result.data
        assert VersionData.NOTE_MIN_SCALE not in result.data


class TestTextSizeInput:
    """Tests for what TextSize.run takes from the steps before it."""

    def test_a_page_an_earlier_step_left_unchanged_still_votes_on_the_type(self, tmp_path: Path) -> None:
        """Verify the step records its own measure over the flag of a step before it that passed the page unchanged.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        facts: MetadataMap = {VersionData.SKIPPED: True, VersionData.CONTENT_FRAME: CLEAN_FRAME.to_data()}

        measured = run_on(TextSize(), CLEAN_PAGE, tmp_path, {TypeParam.METHOD: TypeMethod.LINES}, facts=facts)

        version = evolve(make_page_version(page_id=make_page().id), data=measured.data)
        expect(measured.data[VersionData.SKIPPED] is False)
        expect(sample_of(version) is not None)
        assert_expectations()

    def test_without_select_content_the_lines_are_measured_in_the_frame_the_search_finds(self, tmp_path: Path) -> None:
        """Verify a page inside a dark scanner border is measured in its block, as Margins places it, and not across it.

        :param tmp_path: Test files.
        :type tmp_path: Path
        """
        page = sheet(1)
        bordered = Image.new('L', (page.width + 2 * BORDER_PX, page.height + 2 * BORDER_PX), BORDER_TONE)
        bordered.paste(page, (BORDER_PX, BORDER_PX))
        path = tmp_path / 'bordered.png'
        bordered.save(path)
        params: MetadataMap = {
            TypeParam.METHOD: TypeMethod.LINES,
            TypeParam.LINE_HEIGHT: BOOK_LINE_HEIGHT_PX,
            TypeParam.BOOK_DPI: SCAN_DPI,
        }

        measured = run_on(TextSize(), path, tmp_path, params, facts={VersionData.DPI: SCAN_DPI})

        expect(measured.data[VersionData.LINE_HEIGHT_PX] == pytest.approx(SHEET_LINE_HEIGHT_PX, abs=PITCH_TOLERANCE_PX))
        expect(
            measured.data[VersionData.TYPE_SCALE]
            == pytest.approx(BOOK_LINE_HEIGHT_PX / SHEET_LINE_HEIGHT_PX, abs=SCALE_TOLERANCE)
        )
        expect(measured.review is None)
        assert_expectations()


class TestTextSizeByAnEarlierMeasure:
    """Tests for a run of Text size by other targets of the book, which takes the measure of an earlier run."""

    @pytest.mark.parametrize(
        'method',
        [
            pytest.param(
                TypeMethod.LETTERS, marks=pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
            ),
            TypeMethod.LINES,
        ],
    )
    def test_a_run_by_other_targets_records_what_a_full_run_records_without_reading_the_page(
        self, tmp_path: Path, method: TypeMethod
    ) -> None:
        """Verify the version made from an earlier measure equals the one a full run makes, and Tesseract reads nothing.

        :param tmp_path: Test files.
        :type tmp_path: Path
        :param method: How the step measures the type.
        :type method: TypeMethod
        """
        processor = TextSize()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))
        facts: MetadataMap = {VersionData.DPI: SCAN_DPI}
        first = run_on(processor, CLEAN_PAGE, tmp_path, {TypeParam.METHOD: method}, facts=facts)
        targets = {TypeParam.METHOD: method, **BOOK_TARGETS}
        full = run_on(processor, CLEAN_PAGE, tmp_path, targets, facts=facts)

        with patch(RECOGNIZE, side_effect=recognized_symbols) as recognize:
            again = run_on(processor, CLEAN_PAGE, tmp_path, targets, facts=facts, measured=first.data)

        expect(again.data == full.data)
        expect(again.review == full.review)
        expect(again.data[VersionData.TYPE_SCALE] != first.data[VersionData.TYPE_SCALE])
        expect(recognize.call_count == 0)
        assert_expectations()
