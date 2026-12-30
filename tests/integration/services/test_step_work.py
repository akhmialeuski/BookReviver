"""Tests for the steps of a recipe on the pages of a run, with the real Text size and Margins plugins."""

from typing import TYPE_CHECKING
from unittest.mock import patch

import anyio
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.jobs import StageRun
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.spans import SpanAttribute, SpanName, StepOutcome
from bookreviver.domain.stages import Stage
from bookreviver.plugins.geometry.normalize import NORMALIZE_KEY
from bookreviver.plugins.geometry.text_size import TEXT_SIZE_KEY
from bookreviver.plugins.kit.tess import recognized_symbols
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.builders.geometry_books import SPLIT_NONE
from tests.harness.builders.spreads import run_stage, use_recipe
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, RUSSIAN_MISSING, RUSSIAN_MODEL

if TYPE_CHECKING:
    from pathlib import Path

    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
RECOGNIZE: str = 'bookreviver.plugins.geometry.text_size.recognized_symbols'
PAGES: int = 3
# The runs of Text size on a page in a run of the book: the pass that measures the page, and the pass by the type the
# book gives it
PASSES: int = 2


class TestStepsThatReadTheBook:
    """Tests for a step that runs twice on a page in a run of the book, first without the book and then by it."""

    @pytest.mark.skipif(not RUSSIAN_MODEL.is_file(), reason=RUSSIAN_MISSING)
    async def test_tesseract_reads_each_page_once_in_a_run_of_the_book(self, fx_cv_kit: ProcessingKit) -> None:
        """Verify the pass by the type of the book takes what the first pass measured, and Tesseract reads each page once.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        kit = fx_cv_kit
        kit.processors.get(TEXT_SIZE_KEY).configure(ProcessorSettings(models_dir=MODELS_DIR))

        actor, book_id = await kit.seed_book()
        for index in range(PAGES):
            await kit.seed_scan_page(book_id, order_key=f'a{index}', image=await anyio.Path(CLEAN_PAGE).read_bytes())
        await use_recipe(kit, actor, book_id, Stage.PAGE_SPLIT, SPLIT_NONE)
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))
        draft = RecipeDraft(steps=[Step(processor_key=TEXT_SIZE_KEY), Step(processor_key=NORMALIZE_KEY)])
        await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, draft)

        with patch(RECOGNIZE, side_effect=recognized_symbols) as recognize:
            await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        ran = [
            span
            for span in kit.tracer.named(SpanName.STEP)
            if span.attributes[SpanAttribute.STEP_TYPE] == TEXT_SIZE_KEY
            and span.attributes[SpanAttribute.STEP_OUTCOME] == StepOutcome.RAN
        ]

        expect(len(ran) == PASSES * PAGES)
        expect(recognize.call_count == PAGES)
        assert_expectations()
