"""Tests for the steps of Proofreading in a run of the stage: suggestions wait, corrections land, the model is asked once."""

import io
from typing import TYPE_CHECKING, ClassVar, override

import pytest
from attrs import evolve
from PIL import Image

from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.geometry import EditorKind, LineCorrection, Rect, TextCorrections
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.page_steps import CarryRequest, CarryScope, NewPageEdit, PageStepAddress
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import ModelChoice, ModelState
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.text import PageText, ReadLine, ReadWord, WordDoubt
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.proofreading.corrections import LINES_KEY, LineCorrections
from bookreviver.plugins.proofreading.suggestion import LineSuggester, Proposal, SuggestionParams
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.services.page_carry import LINES_NOT_CARRIED, CarryOverService
from bookreviver.services.recipes import DefaultRecipes, RecipeTemplate
from tests.harness.builders.processing import DEFAULTS, ProcessingKit, found_stage, open_book
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import CleanupProcessor, FakeProcessor
from tests.harness.fakes.text import FakeReader, FakeSetter

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from bookreviver.domain.processors import ModelProvider
    from bookreviver.domain.provider_keys import ProviderKeys
    from bookreviver.domain.versions import PageVersion
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

SUGGESTING_KEY: str = 'proofreading.suggesting'
# The recipes of the usual fakes, a reading, a model that suggests, the corrections, and a setting of the text
PROOF_DEFAULTS: DefaultRecipes = DefaultRecipes(
    {
        **{stage: DEFAULTS.for_stage(stage) for stage in (Stage.PAGE_SPLIT, Stage.GEOMETRY, Stage.CLEANUP)},
        Stage.RECOGNITION: dict.fromkeys(RecipeKind, RecipeTemplate(processor_keys=('recognition.fake',))),
        Stage.PROOFREADING: dict.fromkeys(RecipeKind, RecipeTemplate(processor_keys=(SUGGESTING_KEY, LINES_KEY))),
        Stage.TYPESETTING: dict.fromkeys(RecipeKind, RecipeTemplate(processor_keys=('typesetting.fake',))),
    }
)
# A line read with a doubt, as the reading misread it, and as the page prints it
MISREAD: str = 'дѣло вь томъ'
PRINTED: str = 'дѣло въ томъ'
READ: PageText = PageText(
    lines=[
        ReadLine(
            block=0,
            box=Rect(left=4, top=4, width=40, height=10),
            words=[
                ReadWord(text='дѣло', confidence=1.0, doubt=WordDoubt.SURE),
                ReadWord(text='вь', confidence=0.3, doubt=WordDoubt.LIKELY_WRONG),
                ReadWord(text='томъ', confidence=1.0, doubt=WordDoubt.SURE),
            ],
        )
    ]
)
PAGE_SIZE: tuple[int, int] = (64, 32)
WHITE: int = 255


class SuggestingStep(LineSuggester):
    """A step of Proofreading whose model writes every line it is asked about as the page prints it.

    :cvar asked: How many blocks the model was asked about.
    """

    asked: ClassVar[int] = 0
    params_model = SuggestionParams
    spec = evolve(LineCorrections.spec, key=SUGGESTING_KEY, title='Suggesting', editor=EditorKind.NONE)

    @override
    def propose(self, block: bytes, numbered: str, params: SuggestionParams, keys: ProviderKeys) -> Proposal:
        """Answer the one line of the block as printed.

        :param block: The part of the page.
        :type block: bytes
        :param numbered: The lines as read, each after its number.
        :type numbered: str
        :param params: Parameters of the step.
        :type params: SuggestionParams
        :param keys: The keys of the providers, which the step needs none of.
        :type keys: ProviderKeys
        :returns: The printed line for the first number.
        :rtype: Proposal
        """
        del block, numbered, params, keys
        type(self).asked += 1
        return Proposal(lines={1: PRINTED}, tokens=1)

    @override
    def models(self, keyed: frozenset[ModelProvider]) -> Sequence[ModelChoice]:
        """List no model.

        :param keyed: The providers the asking account saved a key for, which the step needs none of.
        :type keyed: frozenset[ModelProvider]
        :returns: None.
        :rtype: Sequence[ModelChoice]
        """
        return [ModelChoice(name='fake', title='Fake', state=ModelState.READY)]

    @override
    def install_model(self, name: str, progress: Callable[[int, int], None]) -> None:
        """Install nothing.

        :param name: Name of the model.
        :type name: str
        :param progress: Not called.
        :type progress: Callable[[int, int], None]
        """
        del name, progress


def png_page() -> bytes:
    """Draw a white page, which the steps of Proofreading open and pass on.

    :returns: The page as a PNG.
    :rtype: bytes
    """
    buffer = io.BytesIO()
    Image.new('L', PAGE_SIZE, WHITE).save(buffer, format='PNG')
    return buffer.getvalue()


@pytest.fixture
def fx_proof_kit(fx_database: SqlDatabase, fx_open_book: BookOpener) -> ProcessingKit:
    """Build the processing kit with the fake reader, the suggesting step, the corrections and the fake setter.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The kit.
    :rtype: ProcessingKit
    """
    FakeSetter.given.clear()
    FakeReader.read = READ
    SuggestingStep.asked = 0

    processors = [
        SplitNone(),
        FakeProcessor(),
        CleanupProcessor(),
        FakeReader(),
        SuggestingStep(),
        LineCorrections(),
        FakeSetter(),
    ]

    return ProcessingKit(fx_database, fx_open_book, processors=processors, defaults=PROOF_DEFAULTS)


async def read_book(kit: ProcessingKit) -> tuple[Actor, BookId, Page]:
    """Seed a book of one page and read it, then run Proofreading on it.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The owner, the book and the page.
    :rtype: tuple[Actor, BookId, Page]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id, image=png_page())
    await kit.seed_base_version(book_id, page, image=png_page())
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.RECOGNITION))
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.PROOFREADING))
    return actor, book_id, page


async def correct(kit: ProcessingKit, book_id: BookId, page: Page, correction: LineCorrection) -> None:
    """Save a correction of a person as the edit of the step of corrections.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :param correction: The correction.
    :type correction: LineCorrection
    """
    key = await kit.edit_key(book_id, page, Stage.PROOFREADING, LINES_KEY)
    edit = NewPageEdit(kind=EditorKind.PROOF, geometry=TextCorrections(corrections=(correction,)))
    await kit.edits().save(await open_book(kit, book_id), PageStepAddress(page.id, key.step_id), edit, None)


async def proofread(kit: ProcessingKit, book_id: BookId, page: Page) -> PageVersion:
    """Find the version Proofreading made of the page last.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :returns: The head of the stage on the page.
    :rtype: PageVersion
    """
    record = await found_stage(book_id, page, Stage.PROOFREADING, databases=kit.databases)
    assert record is not None
    assert record.head_version_id is not None
    return await kit.stored_version(book_id, record.head_version_id)


class TestProofreading:
    """Tests for LineSuggester.run and LineCorrections.run in the run of a stage."""

    async def test_a_suggestion_waits_for_a_person_and_the_text_stays_as_read(
        self, fx_proof_kit: ProcessingKit
    ) -> None:
        """Mark the page for a person and set the line as read, the suggestion of the model beside it.

        :param fx_proof_kit: What the processing services of the test share.
        :type fx_proof_kit: ProcessingKit
        """
        actor, book_id, page = await read_book(fx_proof_kit)
        await run_stage(fx_proof_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))

        [given] = FakeSetter.given
        assert given is not None
        [line] = given.lines
        head = await proofread(fx_proof_kit, book_id, page)
        assert (
            line.text,
            line.suggestion,
            line.checked,
            head.review,
            head.data[VersionData.UNCHECKED_LINES],
            head.data[VersionData.READ_LINES],
        ) == (MISREAD, PRINTED, False, ReviewReason.UNCHECKED_LINES, 1, 1)

    async def test_a_correction_runs_the_corrections_again_and_not_the_model(self, fx_proof_kit: ProcessingKit) -> None:
        """Set the line the person took, check it, and find the answer of the model in the cache.

        :param fx_proof_kit: What the processing services of the test share.
        :type fx_proof_kit: ProcessingKit
        """
        actor, book_id, page = await read_book(fx_proof_kit)
        await correct(fx_proof_kit, book_id, page, LineCorrection(line=0, read=MISREAD, text=PRINTED))
        await run_stage(fx_proof_kit, actor, book_id, StageRun(stage=Stage.PROOFREADING))
        await run_stage(fx_proof_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))

        [given] = FakeSetter.given
        assert given is not None
        [line] = given.lines
        head = await proofread(fx_proof_kit, book_id, page)
        assert (line.text, line.checked, head.review, SuggestingStep.asked) == (PRINTED, True, None, 1)

    async def test_a_correction_no_line_reads_as_any_more_marks_the_page(self, fx_proof_kit: ProcessingKit) -> None:
        """Leave out a correction whose line was read otherwise since, and mark the page for its loss.

        :param fx_proof_kit: What the processing services of the test share.
        :type fx_proof_kit: ProcessingKit
        """
        actor, book_id, page = await read_book(fx_proof_kit)
        await correct(fx_proof_kit, book_id, page, LineCorrection(line=0, read='another line', text=PRINTED))
        await run_stage(fx_proof_kit, actor, book_id, StageRun(stage=Stage.PROOFREADING))

        head = await proofread(fx_proof_kit, book_id, page)
        assert (head.review, head.data[VersionData.STALE_CORRECTIONS]) == (ReviewReason.STALE_CORRECTIONS, 1)

    async def test_the_corrections_of_a_page_are_never_carried_to_another(self, fx_proof_kit: ProcessingKit) -> None:
        """Refuse to carry the corrections of the lines of one page over to the pages after it.

        :param fx_proof_kit: What the processing services of the test share.
        :type fx_proof_kit: ProcessingKit
        """
        _, book_id, page = await read_book(fx_proof_kit)
        await correct(fx_proof_kit, book_id, page, LineCorrection(line=0, read=MISREAD, text=PRINTED))
        key = await fx_proof_kit.edit_key(book_id, page, Stage.PROOFREADING, LINES_KEY)

        with pytest.raises(InvalidParametersError, match=LINES_NOT_CARRIED):
            await CarryOverService().carry(
                await open_book(fx_proof_kit, book_id),
                CarryRequest(step=PageStepAddress(page.id, key.step_id), scope=CarryScope.FOLLOWING),
            )
