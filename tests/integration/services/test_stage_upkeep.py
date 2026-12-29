"""Tests for the upkeep of the stage records: which results are up to date once a change of the book commits."""

from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import patch

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.jobs import StageRun
from bookreviver.domain.recipes import RecipeDraft
from bookreviver.domain.stages import PageStageKey, Stage, StageState, StaleReason, WrittenInputs
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.services.stage_upkeep import StageUpkeep
from tests.harness.builders.domain import open_for
from tests.harness.builders.page_batches import PageValues
from tests.harness.builders.processing import ProcessingKit, open_book
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import STRENGTH_PARAMETER, CleanupProcessor, FakeProcessor

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.core.plugins import Processor
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from bookreviver.domain.stages import PageStage
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.page_stage_writes import PageStageWrites
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

# The stages that have a record once a page has its base version and both stages of the kit ran on it
RAN_STAGES: tuple[Stage, ...] = (Stage.PAGE_SPLIT, Stage.GEOMETRY, Stage.CLEANUP)
STRONGER: int = 3
# A strength of the recipe that differs from the default of the fake processor and from the value of a page
RECIPE_STRENGTH: int = 2
# A character that puts an order key after the key it follows, as the key of a page appended to the book does
LATER_KEY_SUFFIX: str = 'V'


class NewerFakeProcessor(FakeProcessor):
    """The fake processor of the geometry stage as a later release of its plugin, which has another version."""

    spec = evolve(FakeProcessor.spec, version='2')


class RanBook(NamedTuple):
    """A book whose geometry and cleanup stages ran on every page.

    :ivar actor: Account owning the book.
    :ivar book_id: The book.
    :ivar pages: Its pages, in book order.
    """

    actor: Actor
    book_id: BookId
    pages: list[Page]


async def ran_book(kit: ProcessingKit, *, count: int = 1) -> RanBook:
    """Seed a book of text pages that have their base versions, and run the geometry and the cleanup stage on them.

    :param kit: What the processing services of the test share, whose upkeep judges the records of the book.
    :type kit: ProcessingKit
    :param count: How many pages the book has.
    :type count: int
    :returns: The book.
    :rtype: RanBook
    """
    actor, book_id = await kit.seed_book()
    pages = [(await kit.seed_scan_page(book_id, order_key=f'a{number}'))[0] for number in range(count)]
    for page in pages:
        await kit.seed_base_version(book_id, page)
    for stage in (Stage.GEOMETRY, Stage.CLEANUP):
        await run_stage(kit, actor, book_id, StageRun(stage=stage))
    return RanBook(actor, book_id, pages)


async def records_of(kit: ProcessingKit, book: RanBook) -> dict[Stage, PageStage]:
    """Read the committed stage records of the first page of a book.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book: The book.
    :type book: RanBook
    :returns: The records by stage.
    :rtype: dict[Stage, PageStage]
    """
    records = await kit.databases.open(book.book_id).read(
        lambda repos: repos.page_stages.list_for_page(book.pages[0].id)
    )
    return {record.stage: record for record in records}


async def check_against(kit: ProcessingKit, book: RanBook) -> None:
    """Record the processors of a kit as those the book was checked against, as the opening of a book does.

    :param kit: The kit that stands for the process that opens the book, whose upkeep judges the records of the book.
    :type kit: ProcessingKit
    :param book: The book.
    :type book: RanBook
    """
    installed = frozenset(spec.ref for spec in kit.processors.specs())

    def record_checked(repos: BookRepositories, book_record: BookRecord) -> None:
        """Give the record of the book the processors installed.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param book_record: The record of the book as the change finds it.
        :type book_record: BookRecord
        """
        repos.book_record.update(evolve(book_record, checked_processors=installed))

    await kit.databases.open(book.book_id).change(record_checked)


class RestartedKit:
    """Builds the kit of a process that starts over the books of the test with other plugins installed."""

    def __init__(self, database: SqlDatabase, stores: BookOpener) -> None:
        """Hold what every kit of the test is built over.

        :param database: Catalogue of the test.
        :type database: SqlDatabase
        :param stores: Opens the books of the test with their databases.
        :type stores: BookOpener
        """
        self._database = database
        self._stores = stores

    def __call__(self, processors: Sequence[Processor]) -> ProcessingKit:
        """Build the kit of the process that has the given processors.

        :param processors: The processors installed.
        :type processors: Sequence[Processor]
        :returns: The kit, whose upkeep judges the records of the books of the test from now on.
        :rtype: ProcessingKit
        """
        return ProcessingKit(self._database, self._stores, processors=processors)


@pytest.fixture
def fx_restarted(fx_database: SqlDatabase, fx_open_book: BookOpener) -> RestartedKit:
    """Return the builder of the kit of a process started after the one of ``fx_kit``.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The builder.
    :rtype: RestartedKit
    """
    return RestartedKit(fx_database, fx_open_book)


class TestAcceptedVersion:
    """Tests for the basis a record takes when its stage gets a version."""

    async def test_a_version_a_run_accepts_is_up_to_date_with_what_its_stage_reads(self, fx_kit: ProcessingKit) -> None:
        """Verify every record a run leaves is fresh and keeps what the inputs of its stage gave, which a run reaches.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book = await ran_book(fx_kit)
        records = await records_of(fx_kit, book)
        for stage in (Stage.GEOMETRY, Stage.CLEANUP):
            expect(records[stage].state is StageState.FRESH, stage)
            # A run names its version by what it read, so the basis of a version a run made is that version
            expect(records[stage].basis_id == records[stage].head_version_id, stage)
        assert_expectations()

    async def test_only_the_stage_that_reads_a_changed_setting_goes_stale(self, fx_kit: ProcessingKit) -> None:
        """Verify a value of a page for a step of the geometry stage leaves the stages that do not read it as they are.

        The cleanup stage reads the version the geometry stage stands on, which the value does not change until the
        geometry stage is run again.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book = await ran_book(fx_kit)
        key = await fx_kit.edit_key(book.book_id, book.pages[0], Stage.GEOMETRY, FakeProcessor.spec.key)
        await PageValues(fx_kit, book.actor, book.book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        records = await records_of(fx_kit, book)
        assert records[Stage.GEOMETRY].stale_reason is StaleReason.EDIT
        assert [records[stage].state for stage in RAN_STAGES] == [
            StageState.FRESH,
            StageState.STALE,
            StageState.FRESH,
        ]

    async def test_the_later_stage_goes_stale_when_the_earlier_one_gets_another_version(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify a run of the geometry stage that makes another version leaves the cleanup stage out of date.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book = await ran_book(fx_kit)
        key = await fx_kit.edit_key(book.book_id, book.pages[0], Stage.GEOMETRY, FakeProcessor.spec.key)
        await PageValues(fx_kit, book.actor, book.book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        await run_stage(fx_kit, book.actor, book.book_id, StageRun(stage=Stage.GEOMETRY))

        records = await records_of(fx_kit, book)

        assert records[Stage.CLEANUP].stale_reason is StaleReason.UPSTREAM
        assert [records[stage].state for stage in RAN_STAGES] == [
            StageState.FRESH,
            StageState.FRESH,
            StageState.STALE,
        ]

    async def test_a_record_that_failed_stays_failed_whatever_its_stage_reads(self, fx_kit: ProcessingKit) -> None:
        """Verify a change of a setting neither makes a failed record stale nor up to date.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book = await ran_book(fx_kit)
        page = book.pages[0]
        recipe = await fx_kit.recipe_of(book.actor, book.book_id, Stage.GEOMETRY)
        await fx_kit.databases.open(book.book_id).change(
            lambda repos, _book_record: fx_kit.records.mark_failed(repos, page.id, Stage.GEOMETRY, recipe_id=recipe.id),
        )
        key = await fx_kit.edit_key(book.book_id, page, Stage.GEOMETRY, FakeProcessor.spec.key)
        await PageValues(fx_kit, book.actor, book.book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        assert (await records_of(fx_kit, book))[Stage.GEOMETRY].state is StageState.FAILED


class TestCauses:
    """Tests for the cause a stale record names when a second change reaches it and one of the two is taken back."""

    async def test_a_recipe_taken_back_after_an_edit_leaves_no_cause(self, fx_kit: ProcessingKit) -> None:
        """Verify a page stale by its recipe and then by its own setting names no cause once the recipe is back.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book = await ran_book(fx_kit)
        recipe = await fx_kit.recipe_of(book.actor, book.book_id, Stage.GEOMETRY)
        changed = [evolve(step, params={**step.params, STRENGTH_PARAMETER: RECIPE_STRENGTH}) for step in recipe.steps]
        await fx_kit.edit_recipe(book.actor, book.book_id, Stage.GEOMETRY, RecipeDraft(steps=changed))
        expect((await records_of(fx_kit, book))[Stage.GEOMETRY].stale_reason is StaleReason.RECIPE)

        key = await fx_kit.edit_key(book.book_id, book.pages[0], Stage.GEOMETRY, FakeProcessor.spec.key)
        await PageValues(fx_kit, book.actor, book.book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        await fx_kit.edit_recipe(book.actor, book.book_id, Stage.GEOMETRY, RecipeDraft(steps=recipe.steps))

        record = (await records_of(fx_kit, book))[Stage.GEOMETRY]

        expect((record.state, record.stale_reason) == (StageState.STALE, None))
        assert_expectations()

    async def test_an_edit_undone_after_a_recipe_change_leaves_no_cause(self, fx_kit: ProcessingKit) -> None:
        """Verify a page stale by its own setting and then by its recipe names no cause once the setting is undone.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book = await ran_book(fx_kit)
        key = await fx_kit.edit_key(book.book_id, book.pages[0], Stage.GEOMETRY, FakeProcessor.spec.key)
        await PageValues(fx_kit, book.actor, book.book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        expect((await records_of(fx_kit, book))[Stage.GEOMETRY].stale_reason is StaleReason.EDIT)

        recipe = await fx_kit.recipe_of(book.actor, book.book_id, Stage.GEOMETRY)
        changed = [evolve(step, params={**step.params, STRENGTH_PARAMETER: RECIPE_STRENGTH}) for step in recipe.steps]
        await fx_kit.edit_recipe(book.actor, book.book_id, Stage.GEOMETRY, RecipeDraft(steps=changed))
        await fx_kit.page_history().undo(open_for(book.actor, book.book_id), key, None)

        record = (await records_of(fx_kit, book))[Stage.GEOMETRY]

        expect((record.state, record.stale_reason) == (StageState.STALE, None))
        assert_expectations()


class TestCheckedProcessors:
    """Tests for the records of a book that is checked against the processors of the process that opens it."""

    async def test_the_result_of_a_replaced_version_of_a_processor_is_stale(
        self, fx_kit: ProcessingKit, fx_restarted: RestartedKit
    ) -> None:
        """Verify the stage whose processor has another version is stale, and the stages that do not run it are not.

        The cleanup stage reads the version the geometry stage stands on, so it goes stale when that stage is run
        again and makes another, and not before.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_restarted: Builds the kit of the process that starts with other plugins.
        :type fx_restarted: RestartedKit
        """
        book = await ran_book(fx_kit)
        restarted = fx_restarted([SplitNone(), NewerFakeProcessor(), CleanupProcessor()])
        await check_against(restarted, book)
        records = await records_of(restarted, book)
        assert records[Stage.GEOMETRY].stale_reason is StaleReason.PROCESSOR
        assert [records[stage].state for stage in RAN_STAGES] == [
            StageState.FRESH,
            StageState.STALE,
            StageState.FRESH,
        ]

    async def test_the_result_is_up_to_date_again_when_the_version_that_made_it_is_back(
        self, fx_kit: ProcessingKit, fx_restarted: RestartedKit
    ) -> None:
        """Verify a book checked against the version that made its results again reads as that version left it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_restarted: Builds the kit of the process that starts with other plugins.
        :type fx_restarted: RestartedKit
        """
        book = await ran_book(fx_kit)
        await check_against(fx_restarted([SplitNone(), NewerFakeProcessor(), CleanupProcessor()]), book)
        back = fx_restarted([SplitNone(), FakeProcessor(), CleanupProcessor()])
        await check_against(back, book)
        restored = (await records_of(back, book))[Stage.GEOMETRY]
        assert (restored.state, restored.stale_reason) == (StageState.FRESH, None)

    async def test_a_record_whose_processor_is_not_installed_stays_as_it_is(
        self, fx_kit: ProcessingKit, fx_restarted: RestartedKit
    ) -> None:
        """Verify a stage whose plugin is gone cannot be worked out, so its record is left as the last process had it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_restarted: Builds the kit of the process that starts with other plugins.
        :type fx_restarted: RestartedKit
        """
        book = await ran_book(fx_kit)
        before = (await records_of(fx_kit, book))[Stage.GEOMETRY]
        restarted = fx_restarted([SplitNone(), CleanupProcessor()])
        await check_against(restarted, book)
        assert (await records_of(restarted, book))[Stage.GEOMETRY] == before

    async def test_the_records_a_check_finds_stale_are_written_by_one_save_many_and_never_by_save(
        self, fx_kit: ProcessingKit, fx_restarted: RestartedKit, fx_page_stage_writes: PageStageWrites
    ) -> None:
        """Verify the stale records of two pages are written by one ``save_many`` holding both, and never by ``save``.

        The end state of the records is the same when each one is written on its own, so only a record of the calls
        tells a batch of one statement from a statement for each record.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_restarted: Builds the kit of the process that starts with other plugins.
        :type fx_restarted: RestartedKit
        :param fx_page_stage_writes: Record of the writes of the page stage repository, not yet started.
        :type fx_page_stage_writes: PageStageWrites
        """
        book = await ran_book(fx_kit, count=2)
        restarted = fx_restarted([SplitNone(), NewerFakeProcessor(), CleanupProcessor()])
        fx_page_stage_writes.start()
        await check_against(restarted, book)
        [batch] = fx_page_stage_writes.batches
        expect({record.key for record in batch} == {PageStageKey(page.id, Stage.GEOMETRY) for page in book.pages})
        expect({record.state for record in batch} == {StageState.STALE})
        expect(fx_page_stage_writes.saves == [])
        assert_expectations()

    async def test_a_check_that_finds_every_record_in_step_writes_none(
        self, fx_kit: ProcessingKit, fx_page_stage_writes: PageStageWrites
    ) -> None:
        """Verify a book whose results the processors installed made is checked without a write of a stage record.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_page_stage_writes: Record of the writes of the page stage repository, not yet started.
        :type fx_page_stage_writes: PageStageWrites
        """
        book = await ran_book(fx_kit)
        fx_page_stage_writes.start()
        await check_against(fx_kit, book)
        assert (fx_page_stage_writes.batches, fx_page_stage_writes.saves) == ([], [])


class TestKeep:
    """Tests for the pages StageUpkeep.keep() reads when a change moves pages."""

    async def test_a_change_past_the_last_page_does_not_read_the_order_of_the_book(self, fx_kit: ProcessingKit) -> None:
        """Verify the pages from a key on are found without a read of the order of the whole book.

        An import appends the pages of every source past the last page, so a read of the whole order for each source
        reads the key of every page of the book again.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book = await ran_book(fx_kit, count=3)

        def work(repos: BookRepositories) -> int:
            """Keep the records after a change past the last page while the reads of the order are counted.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The reads of the order of the book.
            :rtype: int
            """
            written = WrittenInputs(moved_from=f'{repos.pages.last_order_key()}{LATER_KEY_SUFFIX}')
            with patch.object(repos.pages, 'order', wraps=repos.pages.order) as order:
                StageUpkeep(processors=fx_kit.processors).keep(repos, written)

            return order.call_count

        assert await (await open_book(fx_kit, book.book_id)).read(work) == 0
