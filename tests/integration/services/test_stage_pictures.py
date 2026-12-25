"""Tests for the picture of a row of a stage: the one version the strip and the canvas of a step both draw."""

from typing import TYPE_CHECKING, NamedTuple

import pytest
from attrs import evolve, frozen

from bookreviver.domain.jobs import StageRun
from bookreviver.domain.pages import PageKind, RecipeKind
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import PageStageKey, Stage, StageOrder
from tests.harness.builders.spreads import head_of, run_stage
from tests.harness.builders.stage_heads import seed_head
from tests.harness.builders.stage_reads import stage_rows
from tests.harness.fakes.processors import CleanupProcessor, FakeProcessor

if TYPE_CHECKING:
    from bookreviver.domain.ids import BookId, PageId, PageVersionId, StepId
    from bookreviver.domain.pages import Page
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

CASE_ARG: str = 'case'
STEP_ARG: str = 'step_index'
PAGE_KEYS: tuple[str, str, str, str] = ('a0', 'a1', 'a2', 'a3')
STEP_COUNT: int = 3
# A strength the one-step recipe runs with, which tells its versions from the ones of the recipe of three steps
OTHER_STRENGTH: int = 2
# The order the books of these tests keep, the default one
ORDER: StageOrder = StageOrder()


class StageCase(NamedTuple):
    """A stage the rows are asked for, with the stage its pages read and one after it.

    :ivar stage: The stage whose rows are asked for.
    :ivar processor_key: Key of the processor every step of its recipe of three steps runs.
    :ivar earlier: The stage the pages of it read, whose current version is what the stage reads.
    :ivar later: A stage after it, whose current version a row never shows.
    """

    stage: Stage
    processor_key: str
    earlier: Stage
    later: Stage


CASES: tuple[StageCase, ...] = (
    StageCase(Stage.GEOMETRY, FakeProcessor.spec.key, earlier=Stage.PAGE_SPLIT, later=Stage.CLEANUP),
    StageCase(Stage.CLEANUP, CleanupProcessor.spec.key, earlier=Stage.GEOMETRY, later=Stage.RECOGNITION),
)
CASE_IDS: tuple[str, ...] = tuple(str(case.stage) for case in CASES)
STEP_INDEXES: tuple[int, ...] = tuple(range(STEP_COUNT))


@frozen(kw_only=True)
class StagedBook:
    """A book whose four pages stand differently in a stage with a recipe of three steps.

    :ivar book_id: The identifier of the book.
    :ivar step_ids: The steps of the recipe of text pages of the stage, in order.
    :ivar full: Page run through every step.
    :ivar partial: Page run through the first step only.
    :ivar idle: Page the stage has not run on.
    :ivar other: Page processed by a recipe that has none of the steps of the recipe of text pages.
    :ivar reads: What the stage reads on each page, which the stage before it made.
    :ivar chains: The versions the stage made on each page, the first step first, none for a page it has not run on.
    """

    book_id: BookId
    step_ids: list[StepId]
    full: Page
    partial: Page
    idle: Page
    other: Page
    reads: dict[PageId, PageVersion]
    chains: dict[PageId, list[PageVersion]]

    @property
    def pages(self) -> list[Page]:
        """The pages in book order."""
        return [self.full, self.partial, self.idle, self.other]


async def chain_of(kit: ProcessingKit, book_id: BookId, page: Page, stage: Stage) -> list[PageVersion]:
    """Read the versions a stage made on a page by walking back from its current version.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: Identifier of the book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :param stage: The stage.
    :type stage: Stage
    :returns: The versions of the stage that made its current version, the first step first.
    :rtype: list[PageVersion]
    """
    head = await head_of(kit, book_id, page, stage)

    def walk(repos: BookRepositories) -> list[PageVersion]:
        """Walk back from the current version of the stage while the versions belong to it.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :returns: The versions of the stage, the first step first.
        :rtype: list[PageVersion]
        """
        version = head
        chain = [version]
        while version.input_id is not None:
            version = repos.page_versions.get(version.input_id)
            if version.stage is not stage:
                break
            chain.insert(0, version)
        return chain

    return await kit.databases.open(book_id).read(walk)


async def seed_staged_book(kit: ProcessingKit, case: StageCase) -> StagedBook:
    """Seed four pages and run the stage of the case on three of them, each in another way.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param case: The stage of the rows.
    :type case: StageCase
    :returns: The book with what each page reads and the versions the stage made on it.
    :rtype: StagedBook
    """
    actor, book_id = await kit.seed_book()
    pages: list[Page] = []
    for key in PAGE_KEYS:
        page, _ = await kit.seed_scan_page(book_id, order_key=key)
        await kit.seed_base_version(book_id, page)
        pages.append(page)
    full, partial, idle, other = pages
    other = evolve(other, kind=PageKind.PLATE)
    await kit.databases.open(book_id).change(lambda repos, _book_record: repos.pages.update(other))
    if case.stage is Stage.CLEANUP:
        await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
    steps = [Step(processor_key=case.processor_key) for _ in range(STEP_COUNT)]
    edited = await kit.edit_recipe(actor, book_id, case.stage, RecipeDraft(steps=steps))
    one_step = RecipeDraft(steps=[Step(processor_key=case.processor_key, params={'strength': OTHER_STRENGTH})])
    await kit.edit_recipe(actor, book_id, case.stage, one_step, RecipeKind.COLOR_PICTURE)
    await run_stage(kit, actor, book_id, StageRun(stage=case.stage, page_ids=(full.id,)))
    await run_stage(
        kit, actor, book_id, StageRun(stage=case.stage, page_ids=(partial.id,), through_step_id=edited.steps[0].step_id)
    )
    await run_stage(kit, actor, book_id, StageRun(stage=case.stage, page_ids=(other.id,)))
    recipe = await kit.recipe_of(actor, book_id, case.stage)
    reads = {page.id: await head_of(kit, book_id, page, case.earlier) for page in pages}
    chains = {page.id: await chain_of(kit, book_id, page, case.stage) for page in (full, partial, other)}
    return StagedBook(
        book_id=book_id,
        step_ids=[step.step_id for step in recipe.steps],
        full=full,
        partial=partial,
        idle=idle,
        other=other,
        reads=reads,
        chains={**chains, idle.id: []},
    )


async def pictures_of(
    kit: ProcessingKit, book: StagedBook, case: StageCase, step_index: int | None
) -> dict[PageId, PageVersionId | None]:
    """Ask for the rows of the stage, at a step or for the stage alone, and take the picture of each.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book: The book.
    :type book: StagedBook
    :param case: The stage of the rows.
    :type case: StageCase
    :param step_index: Index of the step in the recipe of text pages to place the pages at, or None for the stage alone.
    :type step_index: int | None
    :returns: The identifier of the picture of each page, or None for a page that has none.
    :rtype: dict[PageId, PageVersionId | None]
    """
    step_id = None if step_index is None else book.step_ids[step_index]
    rows = await stage_rows(kit, book.book_id, case.stage, SliceRequest(), step_id)
    return {row.page_id: None if row.picture is None else row.picture.id for row in rows.items}


class TestPicture:
    """Tests for StageRow.picture, as StageSummaries.rows builds it."""

    @pytest.mark.parametrize(CASE_ARG, CASES, ids=CASE_IDS)
    @pytest.mark.parametrize(STEP_ARG, STEP_INDEXES)
    async def test_a_page_run_through_the_stage_shows_what_the_step_reads(
        self, fx_kit: ProcessingKit, case: StageCase, step_index: int
    ) -> None:
        """Verify the picture is the input of the step: what the stage reads for the first, the step before for others.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param case: The stage of the rows.
        :type case: StageCase
        :param step_index: Index of the step the rows are placed at.
        :type step_index: int
        """
        book = await seed_staged_book(fx_kit, case)
        chain = book.chains[book.full.id]
        before_step = [book.reads[book.full.id], chain[0], chain[1]]
        pictures = await pictures_of(fx_kit, book, case, step_index)
        assert pictures[book.full.id] == before_step[step_index].id

    @pytest.mark.parametrize(CASE_ARG, CASES, ids=CASE_IDS)
    @pytest.mark.parametrize(STEP_ARG, STEP_INDEXES)
    async def test_a_page_that_stopped_earlier_shows_the_last_version_before_the_step(
        self, fx_kit: ProcessingKit, case: StageCase, step_index: int
    ) -> None:
        """Verify a page run through the first step shows its result at every later step, never a version after it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param case: The stage of the rows.
        :type case: StageCase
        :param step_index: Index of the step the rows are placed at.
        :type step_index: int
        """
        book = await seed_staged_book(fx_kit, case)
        [first] = book.chains[book.partial.id]
        last_before_step = [book.reads[book.partial.id], first, first]
        pictures = await pictures_of(fx_kit, book, case, step_index)
        assert pictures[book.partial.id] == last_before_step[step_index].id

    @pytest.mark.parametrize(CASE_ARG, CASES, ids=CASE_IDS)
    @pytest.mark.parametrize(STEP_ARG, STEP_INDEXES)
    async def test_a_page_the_stage_has_not_run_on_shows_what_the_stage_reads(
        self, fx_kit: ProcessingKit, case: StageCase, step_index: int
    ) -> None:
        """Verify a page without a result of the stage is drawn from the version a run of the stage would read.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param case: The stage of the rows.
        :type case: StageCase
        :param step_index: Index of the step the rows are placed at.
        :type step_index: int
        """
        book = await seed_staged_book(fx_kit, case)
        pictures = await pictures_of(fx_kit, book, case, step_index)
        assert pictures[book.idle.id] == book.reads[book.idle.id].id

    @pytest.mark.parametrize(CASE_ARG, CASES, ids=CASE_IDS)
    @pytest.mark.parametrize(STEP_ARG, STEP_INDEXES)
    async def test_a_page_whose_recipe_lacks_the_step_shows_what_the_stage_reads(
        self, fx_kit: ProcessingKit, case: StageCase, step_index: int
    ) -> None:
        """Verify a page another recipe processed is not drawn from its head, which the asked step did not make.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param case: The stage of the rows.
        :type case: StageCase
        :param step_index: Index of the step the rows are placed at.
        :type step_index: int
        """
        book = await seed_staged_book(fx_kit, case)
        pictures = await pictures_of(fx_kit, book, case, step_index)
        assert pictures[book.other.id] == book.reads[book.other.id].id

    @pytest.mark.parametrize(CASE_ARG, CASES, ids=CASE_IDS)
    async def test_a_row_without_a_step_shows_the_current_version_of_the_stage(
        self, fx_kit: ProcessingKit, case: StageCase
    ) -> None:
        """Verify the rows of the stage alone are drawn from the current version of every page that has one.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param case: The stage of the rows.
        :type case: StageCase
        """
        book = await seed_staged_book(fx_kit, case)
        pictures = await pictures_of(fx_kit, book, case, None)
        heads = {page.id: book.chains[page.id][-1].id for page in (book.full, book.partial, book.other)}
        assert {page_id: pictures[page_id] for page_id in heads} == heads

    @pytest.mark.parametrize(CASE_ARG, CASES, ids=CASE_IDS)
    async def test_a_row_without_a_step_and_without_a_head_shows_what_the_stage_reads(
        self, fx_kit: ProcessingKit, case: StageCase
    ) -> None:
        """Verify a page the stage has not run on is drawn from what the stage reads in a list of the stage alone.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param case: The stage of the rows.
        :type case: StageCase
        """
        book = await seed_staged_book(fx_kit, case)
        pictures = await pictures_of(fx_kit, book, case, None)
        assert pictures[book.idle.id] == book.reads[book.idle.id].id

    @pytest.mark.parametrize(CASE_ARG, CASES, ids=CASE_IDS)
    @pytest.mark.parametrize(STEP_ARG, [None, *STEP_INDEXES])
    async def test_a_version_of_a_later_stage_is_never_the_picture(
        self, fx_kit: ProcessingKit, case: StageCase, step_index: int | None
    ) -> None:
        """Verify a stage after the one asked for, which holds a current version on every page, never shows in a row.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param case: The stage of the rows.
        :type case: StageCase
        :param step_index: Index of the step the rows are placed at, or None for the stage alone.
        :type step_index: int | None
        """
        book = await seed_staged_book(fx_kit, case)
        later = [
            await seed_head(
                book.book_id,
                PageStageKey(page.id, case.later),
                after=book.reads[page.id],
                databases=fx_kit.databases,
            )
            for page in book.pages
        ]

        step_id = None if step_index is None else book.step_ids[step_index]
        rows = await stage_rows(fx_kit, book.book_id, case.stage, SliceRequest(), step_id)

        later_ids = {version.id for version in later}
        assert all(
            row.picture is not None
            and row.picture.id not in later_ids
            and ORDER.position(row.picture.stage) <= ORDER.position(case.stage)
            for row in rows.items
        )

    async def test_a_page_with_no_image_has_no_picture(self, fx_kit: ProcessingKit) -> None:
        """Verify a page that has no version at all, such as a placeholder, has none to draw, with or without a step.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id = await fx_kit.seed_book()
        await fx_kit.seed_scan_page(book_id, order_key=PAGE_KEYS[0])
        one_step = RecipeDraft(steps=[Step(processor_key=FakeProcessor.spec.key)])
        recipe = await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, one_step)
        step_id = recipe.steps[0].step_id
        alone = await stage_rows(fx_kit, book_id, Stage.GEOMETRY, SliceRequest())
        at_step = await stage_rows(fx_kit, book_id, Stage.GEOMETRY, SliceRequest(), step_id)
        assert [row.picture for row in (*alone.items, *at_step.items)] == [None, None]
