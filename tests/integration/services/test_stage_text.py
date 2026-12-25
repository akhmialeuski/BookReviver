"""Tests for the text a step of Recognition read, which the steps of the stages after it are given to read."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.domain.geometry import Rect
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.stages import Stage
from bookreviver.domain.text import PageText, ReadLine, ReadWord, WordDoubt
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.services.recipes import DefaultRecipes, RecipeTemplate
from tests.harness.builders.processing import DEFAULTS, ProcessingKit
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import CleanupProcessor, FakeProcessor
from tests.harness.fakes.text import FakeReader, FakeSetter

if TYPE_CHECKING:
    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

# The recipes of the usual fakes, and one step of reading and one of setting in the two stages of the text
TEXT_DEFAULTS: DefaultRecipes = DefaultRecipes(
    {
        **{stage: DEFAULTS.for_stage(stage) for stage in (Stage.PAGE_SPLIT, Stage.GEOMETRY, Stage.CLEANUP)},
        Stage.RECOGNITION: dict.fromkeys(RecipeKind, RecipeTemplate(processor_keys=('recognition.fake',))),
        Stage.TYPESETTING: dict.fromkeys(RecipeKind, RecipeTemplate(processor_keys=('typesetting.fake',))),
    }
)
READ: PageText = PageText(
    lines=[
        ReadLine(
            block=0,
            box=Rect(left=10, top=10, width=100, height=20),
            words=[ReadWord(text='рѣка', confidence=1.0, doubt=WordDoubt.SURE)],
        )
    ]
)


@pytest.fixture
def fx_text_kit(fx_database: SqlDatabase, fx_open_book: BookOpener) -> ProcessingKit:
    """Build the processing kit with the fake reader and the fake setter beside the usual fakes.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The kit.
    :rtype: ProcessingKit
    """
    FakeSetter.given.clear()
    FakeReader.read = READ
    processors = [SplitNone(), FakeProcessor(), CleanupProcessor(), FakeReader(), FakeSetter()]
    return ProcessingKit(fx_database, fx_open_book, processors=processors, defaults=TEXT_DEFAULTS)


async def seeded(kit: ProcessingKit) -> tuple[Actor, BookId]:
    """Seed a book of one page whose image is prepared.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The owner and the book.
    :rtype: tuple[Actor, BookId]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)
    return actor, book_id


class TestStageText:
    """Tests for StepSource.text and StepRunner.execute."""

    async def test_typesetting_reads_the_text_recognition_read(self, fx_text_kit: ProcessingKit) -> None:
        """Give the step of Typesetting the text the step of Recognition kept on the page.

        :param fx_text_kit: What the processing services of the test share.
        :type fx_text_kit: ProcessingKit
        """
        actor, book_id = await seeded(fx_text_kit)

        await run_stage(fx_text_kit, actor, book_id, StageRun(stage=Stage.RECOGNITION))
        await run_stage(fx_text_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))

        assert FakeSetter.given == [READ]

    async def test_a_page_never_read_gives_no_text(self, fx_text_kit: ProcessingKit) -> None:
        """Give no text to a step whose input version was made by a step that reads none.

        :param fx_text_kit: What the processing services of the test share.
        :type fx_text_kit: ProcessingKit
        """
        actor, book_id = await seeded(fx_text_kit)

        await run_stage(fx_text_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))

        assert FakeSetter.given == [None]
