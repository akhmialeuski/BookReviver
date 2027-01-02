"""Tests for the jobs that run a stage and preview a step: the cache of versions, the current version and staleness."""

from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import ANY, call, patch
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.changes import PageChanges
from bookreviver.domain.errors import ConflictError, InvalidParametersError, NotFoundError
from bookreviver.domain.events import PageVersionReady
from bookreviver.domain.geometry import EditorKind, Rotation
from bookreviver.domain.ids import PageVersionId, StepId
from bookreviver.domain.images import ColorMode, ImagePolicy, Rendition
from bookreviver.domain.jobs import JobKind, JobState, StageRun, StepPreview, TileCut
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.page_steps import NewPageEdit, PageStepKey
from bookreviver.domain.pages import ContentType, PageKind, RecipeKind
from bookreviver.domain.recipes import RecipeDraft, RecipeKey, Step
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import PageStageKey, Stage, StageState
from bookreviver.domain.step_values import ValueField, ValueScope, ValueTarget
from bookreviver.domain.versions import ResultMark, ResultNote, VersionData, VersionFilter, VersionScale, VersionState
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.ports.persistence import BookDatabase
from bookreviver.services.recipes import DefaultRecipes, RecipeTemplate
from bookreviver.services.result_marks import ResultMarksService
from tests.harness.adapters.counting import CountingBookDatabase
from tests.harness.adapters.imaging import watched_writes
from tests.harness.builders.domain import make_job, make_page, open_for
from tests.harness.builders.geometry_books import ran_steps
from tests.harness.builders.page_batches import PageValues
from tests.harness.builders.page_services import make_page_service
from tests.harness.builders.page_steps import address_of
from tests.harness.builders.processing import (
    IMAGE_CONTENT,
    ProcessingKit,
    change_versions,
    found_stage,
    open_book,
    stage_versions,
    stored_job,
)
from tests.harness.builders.spreads import head_of, run_stage, stage_of
from tests.harness.builders.stage_heads import HeadSeed, seed_head
from tests.harness.concurrency.held_steps import steps_held
from tests.harness.fakes.processors import (
    FAILING_PARAMETER,
    RAN_KEY,
    STRENGTH_PARAMETER,
    AutoSplitProcessor,
    FakeProcessor,
)
from tests.harness.images.documents import JPEG_FORMAT, image_format

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId, PageId
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.pages import Page
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.imaging import WriterSpies
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

FAKE_KEY: str = FakeProcessor.spec.key
EVERYTHING: SliceRequest = SliceRequest(limit=100)
# What another request sets while a job runs: a strength, the identifier of a version, and a comment
STRENGTH_BY_HAND: int = 7
# Pages a run of the test processes at the same time, fewer than the pages of its book
PAGES_RUN_TOGETHER: int = 3
OTHER_INPUT_ID: str = '00112233445566ff'
# A version a job of another kind names, which a run is not asked for
NOT_A_RUN: PageVersionId = PageVersionId('0123456789abcdef')
COMMENT_BY_HAND: str = 'Check the margin.'
# A group the page joins while a job runs, whose pages get a strength of their own
GROUP_LABEL: str = 'Index'
# The order key of the second page of a book
SECOND_PAGE_KEY: str = 'a1'
# The pages of a book a run is interrupted in, the last of which is the one whose step is under way
INTERRUPTED_BOOK_PAGES: int = 3


async def prepared_page(kit: ProcessingKit, **book_options: ImagePolicy) -> tuple[Actor, BookId, Page]:
    """Seed a book with one scan page whose base version is stored, the input of the geometry stage.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_options: Options of the book, such as its image policy.
    :type book_options: ImagePolicy
    :returns: The actor, the book and the page.
    :rtype: tuple[Actor, BookRecord, Page]
    """
    actor, book_id = await kit.seed_book(**book_options)
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)
    return actor, book_id, page


class TestRunPagesTogether:
    """Tests for a ``run-stage`` job that processes several pages at the same time."""

    async def test_pages_run_together_come_out_as_pages_run_one_by_one(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a run that processes several pages at the same time makes every page current and counts each once.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        pages = []
        for number in range(PAGES_RUN_TOGETHER + 1):
            page, _ = await fx_kit.seed_scan_page(book_id, order_key=f'a{number}')
            await fx_kit.seed_base_version(book_id, page)
            pages.append(page)

        fx_kit.parallel_pages = PAGES_RUN_TOGETHER
        job = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)
        records = [await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases) for page in pages]

        expect(
            (stored.state, stored.progress.done, stored.progress.total) == (JobState.SUCCEEDED, len(pages), len(pages))
        )
        expect([record.state for record in records] == [StageState.FRESH] * len(pages))
        expect(all(record.head_version_id is not None for record in records))
        expect(fx_kit.fake.runs == len(pages))
        assert_expectations()


class TestRunStage:
    """Tests for the ``run-stage`` job."""

    async def test_page_gets_a_ready_version_that_is_the_current_one_of_the_stage(self, fx_kit: ProcessingKit) -> None:
        """Verify a run makes the version, stores its files and pyramid, and records it as current and fresh.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        version = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        async with fx_kit.files.assets(book_id).readable(
            BookKeys.version_rendition(version, Rendition.FULL_JPEG)
        ) as full:
            content = full.read_bytes()
        expect((version.state, version.scale) == (VersionState.READY, VersionScale.FULL))
        expect((version.renditions is not None and version.renditions.ready, version.tiles_ready) == (True, True))
        expect(content == IMAGE_CONTENT)
        expect(record.state is StageState.FRESH)
        expect(version.data == {RAN_KEY: 1})
        assert_expectations()

    async def test_job_succeeds_and_counts_its_pages(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Verify the job ends succeeded with one step of progress for each page, and queues a collection after it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _ = await prepared_page(fx_kit)

        job = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)

        expect((stored.state, stored.progress.done, stored.progress.total) == (JobState.SUCCEEDED, 1, 1))
        expect([queued.kind.value for queued in fx_kit.board.put_jobs] == ['run-stage', 'collect-versions'])
        assert_expectations()

    async def test_progress_counts_a_task_for_each_step_of_each_page(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a run of two pages by a recipe of three steps plans six tasks and has done all six when it ends.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _ = await prepared_page(fx_kit)
        second, _ = await fx_kit.seed_scan_page(book_id, order_key=SECOND_PAGE_KEY)
        await fx_kit.seed_base_version(book_id, second)
        await save_three_steps(fx_kit, actor, book_id)

        job = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)

        expect((stored.state, stored.progress.done, stored.progress.total) == (JobState.SUCCEEDED, 6, 6))
        assert_expectations()

    async def test_rerun_with_the_same_parameters_finds_the_version_it_made(self, fx_kit: ProcessingKit) -> None:
        """Verify a repeated run of the page is a lookup: the processor does not run again and no version is added.

        The run names the page, which a run of the whole book would leave out as fresh, so the versions that were made
        are what answers the steps.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        run = StageRun(stage=Stage.GEOMETRY, page_ids=(page.id,))
        await run_stage(fx_kit, actor, book_id, run)
        await run_stage(fx_kit, actor, book_id, run)
        versions = await stage_versions(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        expect((fx_kit.fake.runs, versions.total) == (1, 1))
        assert_expectations()

    async def test_rerun_with_other_parameters_makes_a_new_version_and_going_back_makes_the_first_again(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify other parameters give another identifier, and going back makes the first version again.

        The run of the second version deletes the first, since it is no longer current and nothing reads it, so going
        back runs the processor once more and makes the version under the same identifier. The run that goes back
        deletes the second version in its turn.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        first = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        strong = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2})])
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, strong)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        second = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        replaced = await fx_kit.databases.open(book_id).read(lambda repos: repos.page_versions.find(first.id))
        back_draft = RecipeDraft(steps=[Step(processor_key=FAKE_KEY)])
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, back_draft)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        back = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        total = (await stage_versions(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)).total
        expect((first.id != second.id, back.id == first.id, total) == (True, True, 1))
        expect(replaced is None)
        expect((fx_kit.fake.runs, second.data) == (3, {RAN_KEY: 2}))
        assert_expectations()

    async def test_the_new_version_is_announced_ready(self, fx_kit: ProcessingKit) -> None:
        """Verify the viewer is told of the new version, which is the head of the stage.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        head = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        ready = [event.version.id for event in fx_kit.events.published if isinstance(event, PageVersionReady)]
        assert ready == [head.id]

    async def test_new_current_version_marks_the_later_stages_stale_and_keeps_their_versions(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify a changed geometry makes the cleanup stale without deleting its versions, and a rerun gives new ones.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))
        cleanup_before = await head_of(fx_kit, book_id, page, Stage.CLEANUP)
        strong = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2})])
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, strong)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        stale = await stage_of(book_id, page, Stage.CLEANUP, databases=fx_kit.databases)
        expect((stale.state, stale.head_version_id) == (StageState.STALE, cleanup_before.id))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))
        cleanup_after = await head_of(fx_kit, book_id, page, Stage.CLEANUP)
        fresh = await stage_of(book_id, page, Stage.CLEANUP, databases=fx_kit.databases)
        expect((cleanup_after.id != cleanup_before.id, fresh.state) == (True, StageState.FRESH))
        expect(cleanup_after.input_id == (await head_of(fx_kit, book_id, page, Stage.GEOMETRY)).id)
        assert_expectations()

    async def test_stale_earlier_stage_is_run_again_before_the_stage_after_it(self, fx_kit: ProcessingKit) -> None:
        """Verify a run of the cleanup brings a stale geometry up to date first, and reads its new version.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        strong = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2})])
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, strong)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))
        geometry = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        cleanup = await head_of(fx_kit, book_id, page, Stage.CLEANUP)
        expect(geometry.state is StageState.FRESH)
        expect(cleanup.input_id == geometry.head_version_id)
        assert_expectations()

    async def test_stale_earlier_stage_that_cannot_be_run_again_fails_the_stage_after_it(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify a stage is not made from a stale input it could not bring up to date, and it is not marked fresh.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))
        cleanup_before = await head_of(fx_kit, book_id, page, Stage.CLEANUP)
        failing = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={FAILING_PARAMETER: True})])
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, failing)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))
        geometry = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        cleanup = await stage_of(book_id, page, Stage.CLEANUP, databases=fx_kit.databases)
        versions = await stage_versions(book_id, page, Stage.CLEANUP, databases=fx_kit.databases)
        expect((geometry.state, cleanup.state) == (StageState.FAILED, StageState.FAILED))
        expect((cleanup.head_version_id, versions.total) == (cleanup_before.id, 1))
        assert_expectations()

    async def test_run_skips_an_earlier_stage_whose_current_version_has_no_image_and_reads_the_one_before(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify a run does not read a current version that has no published image, but the version a stage back.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        base = await fx_kit.seed_base_version(book_id, page)
        await seed_head(
            book_id,
            PageStageKey(page.id, Stage.GEOMETRY),
            after=base,
            seed=HeadSeed(ready=False),
            databases=fx_kit.databases,
        )
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))
        assert (await head_of(fx_kit, book_id, page, Stage.CLEANUP)).input_id == base.id

    async def test_failing_step_fails_its_version_and_stage_and_the_job_goes_on(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a step that fails is stored as failed with its reason, and the next page is still processed.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, first = await prepared_page(fx_kit)
        second, _ = await fx_kit.seed_scan_page(book_id, order_key=SECOND_PAGE_KEY)
        await fx_kit.seed_base_version(book_id, second)
        failing = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={FAILING_PARAMETER: True})])
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, failing)

        job = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()

        versions = await stage_versions(book_id, first, Stage.GEOMETRY, databases=fx_open_book.databases)
        stage = await stage_of(book_id, first, Stage.GEOMETRY, databases=fx_open_book.databases)
        other = await stage_of(book_id, second, Stage.GEOMETRY, databases=fx_open_book.databases)
        stored = stored_job(fx_kit, job.id)

        expect(
            [(version.state, version.data) for version in versions.items]
            == [(VersionState.FAILED, {VersionData.ERROR: 'The fake step was told to fail.'})]
        )
        expect((stage.state, other.state) == (StageState.FAILED, StageState.FAILED))
        expect((stored.state, stored.progress.total) == (JobState.FAILED, 2))
        assert_expectations()

    async def test_failed_version_is_made_again_by_the_next_run(self, fx_kit: ProcessingKit) -> None:
        """Verify a version that failed is computed again under the same identifier when its cause is gone.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        good = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        await fx_kit.databases.open(book_id).change(
            lambda repos, _book_record: repos.page_versions.update(
                evolve(good, state=VersionState.FAILED, data={VersionData.ERROR: 'x'})
            ),
        )
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        again = await fx_kit.stored_version(book_id, good.id)
        expect((again.state, again.data) == (VersionState.READY, {RAN_KEY: 1}))
        assert_expectations()

    async def test_placeholder_is_skipped(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Verify a page without an image is not processed, and does not fail the job.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        placeholder = make_page()
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.pages.add(placeholder))

        job = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)

        assert (stored.state, stored.progress.total, fx_kit.fake.runs) == (JobState.SUCCEEDED, 0, 0)

    async def test_page_split_runs_the_split_none_plugin_on_the_scan(self, fx_kit: ProcessingKit) -> None:
        """Verify the page split reads the scan, stores a copy as the base version and records its size.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id = await fx_kit.seed_book()
        page, scan = await fx_kit.seed_scan_page(book_id)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.PAGE_SPLIT))
        version = await head_of(fx_kit, book_id, page, Stage.PAGE_SPLIT)
        expect((version.processor.key, version.input_id) == ('split.none', None))
        expect(version.data == {'width_px': scan.facts.width_px, 'height_px': scan.facts.height_px})
        assert_expectations()

    @pytest.mark.parametrize(
        ('policy', 'expected'),
        [(ImagePolicy.COMPACT, Rendition.FULL_JPEG), (ImagePolicy.LOSSLESS, Rendition.FULL_PNG)],
        ids=['compact', 'lossless'],
    )
    async def test_format_of_full_follows_the_image_policy_of_the_book(
        self, fx_kit: ProcessingKit, policy: ImagePolicy, expected: Rendition
    ) -> None:
        """Verify the gray result of a step is stored as a JPEG under ``compact`` and as a PNG under ``lossless``.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param policy: Image policy of the book.
        :type policy: ImagePolicy
        :param expected: Format of ``full`` the policy asks for a gray page.
        :type expected: Rendition
        """
        actor, book_id, page = await prepared_page(fx_kit, image_policy=policy)

        with watched_writes(fx_kit.writer) as write:
            await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        version = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)

        expect(write.call_args_list == [call(ANY, ANY, full=expected, color_mode=ColorMode.GRAY)])
        expect(version.renditions is not None and version.renditions.full is expected)
        assert_expectations()

    async def test_only_the_last_version_of_a_recipe_gets_its_pyramid(self, fx_kit: ProcessingKit) -> None:
        """Verify the version before the last is not tiled, since a viewer opens the current version.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        twice = RecipeDraft(
            steps=[Step(processor_key=FAKE_KEY), Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2})]
        )
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, twice)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        last = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        assert last.input_id is not None
        first = await fx_kit.stored_version(book_id, last.input_id)
        assert (first.tiles_ready, last.tiles_ready) == (False, True)

    async def test_step_switched_off_is_not_run(self, fx_kit: ProcessingKit) -> None:
        """Verify a run makes the versions of the steps that are on alone, as if the other were not in the recipe.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        steps = [
            Step(processor_key=FAKE_KEY),
            Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 7}, enabled=False),
        ]
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        versions = await stage_versions(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        head = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        expect((fx_kit.fake.runs, versions.total) == (1, 1))
        expect(head.params[STRENGTH_PARAMETER] == 1)
        assert_expectations()

    async def test_job_cancelled_while_queued_is_dropped_and_runs_nothing(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a job cancelled before the board takes it never runs, and no page is processed.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)

        job = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.board.cancel(job.id)
        await fx_kit.work_queue()

        expect(stored_job(fx_kit, job.id).state is JobState.CANCELLED)
        expect(
            (
                fx_kit.fake.runs,
                await found_stage(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases),
            )
            == (0, None)
        )
        assert_expectations()

    async def test_job_with_the_work_of_another_kind_fails_with_the_reason(self, fx_kit: ProcessingKit) -> None:
        """Verify a job that was not asked for a run fails and says so.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, _ = await prepared_page(fx_kit)
        job = fx_kit.board.put(book_id, make_job(kind=JobKind.RUN_STAGE, work=TileCut(version_ids=(NOT_A_RUN,))))
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)
        assert (stored.state, 'was not asked for a StageRun' in stored.error) == (JobState.FAILED, True)


async def save_three_steps(kit: ProcessingKit, actor: Actor, book_id: BookId) -> tuple[StepId, ...]:
    """Save a geometry recipe of three steps of the fake processor, which differ by their strength.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: Identifier of the book to save the recipe in.
    :type book_id: BookId
    :returns: The identifiers of the three steps, in their order.
    :rtype: tuple[StepId, ...]
    """
    steps = [Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: strength}) for strength in range(1, 4)]
    recipe = await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
    return tuple(step.step_id for step in recipe.steps)


class TestRunOfTheWholeBook:
    """Tests for the pages a ``run-stage`` job of every page leaves out."""

    async def test_run_of_the_whole_book_leaves_out_the_page_whose_result_is_fresh(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a second run of the whole book plans no task for a page that is fresh, and still ends as succeeded.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _ = await prepared_page(fx_kit)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        again = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, again.id)

        expect((stored.state, stored.progress.done, stored.progress.total) == (JobState.SUCCEEDED, 0, 0))
        expect(fx_kit.fake.runs == 1)
        assert_expectations()

    async def test_run_of_the_whole_book_gives_an_equal_step_added_again_the_version_of_the_removed_one(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a page fresh under the name of a removed step is run, so the equal step added after it names its result.

        The identifier of a version does not hold its step, so the page is fresh again once the equal step is added. The
        run finds the version made and takes it over, so no step is computed again.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, made = await ran_steps(fx_kit)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        first, _ = recipe.steps

        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[first]))
        added = Step(processor_key=FakeProcessor.spec.key)
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[first, added]))

        runs = fx_kit.fake.runs

        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        found = await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_versions.find(made[1].id))
        expect(found is not None and found.step_id == added.step_id)
        expect(fx_kit.fake.runs == runs)
        assert_expectations()

    async def test_run_of_the_whole_book_keeps_the_version_the_user_chose(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a version chosen after the recipe changed stays current through a run of every page.

        The version is marked good, so the collection after the run under the changed recipe keeps it to choose.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _, made = await ran_steps(fx_kit)
        good = ResultNote(mark=ResultMark.GOOD, comment='')
        await ResultMarksService().set(fx_open_book(actor, book_id), page.id, made[1].id, good)

        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        first, second = recipe.steps
        await fx_kit.edit_recipe(
            actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[evolve(first, enabled=False), second])
        )
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        await fx_kit.service().choose_version(fx_open_book(actor, book_id), page.id, Stage.GEOMETRY, made[1].id)
        await fx_kit.work_queue()

        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        assert record.head_version_id == made[1].id


class TestRunThroughStep:
    """Tests for a run of a stage that stops at one of the steps of its recipe."""

    async def test_run_makes_the_steps_up_to_the_one_asked_and_leaves_the_rest(self, fx_kit: ProcessingKit) -> None:
        """Verify a run through the second step makes two versions, and the stage head is the result of the second.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, through_step_id=step_ids[1]))
        head = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        versions = await stage_versions(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        expect((fx_kit.fake.runs, versions.total) == (2, 2))
        expect(head.params[STRENGTH_PARAMETER] == 2)
        expect((record.through_step_id, record.state) == (step_ids[1], StageState.FRESH))
        expect(head.tiles_ready)
        assert_expectations()

    async def test_the_record_names_the_same_step_after_the_steps_are_reordered(self, fx_kit: ProcessingKit) -> None:
        """Verify the step a page stopped at stays that step when the steps of the recipe are moved.

        The record named the step by its index once, which pointed at another step after a reorder. A page run through
        the second step names that step, wherever it stands after the first and the last steps swap places.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, through_step_id=step_ids[1]))
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        first, second, third = recipe.steps
        reordered = await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[third, first, second]))
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        expect([step.step_id for step in reordered.steps] == [step_ids[2], step_ids[0], step_ids[1]])
        expect(record.through_step_id == step_ids[1])
        expect(reordered.steps[reordered.index_of(step_ids[1]) or 0].params[STRENGTH_PARAMETER] == 2)
        assert_expectations()

    async def test_run_through_the_next_step_finds_the_steps_before_it_in_the_cache(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify going on from step one to step two and then to the last step runs each processor once.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        calls = []
        for through_step_id in (step_ids[0], step_ids[1], None):
            run = StageRun(stage=Stage.GEOMETRY, through_step_id=through_step_id)
            await run_stage(fx_kit, actor, book_id, run)
            calls.append(fx_kit.fake.runs)
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        versions = await stage_versions(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        expect(calls == [1, 2, 3])
        expect(versions.total == 3)
        expect(record.through_step_id is None)
        assert_expectations()

    async def test_run_through_the_last_step_that_is_on_is_a_complete_run(self, fx_kit: ProcessingKit) -> None:
        """Verify a run through a step that is the last one on leaves no step to finish, though a step is off after it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        steps = [
            Step(processor_key=FAKE_KEY),
            Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2}, enabled=False),
        ]
        recipe = await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
        run = StageRun(stage=Stage.GEOMETRY, through_step_id=recipe.steps[0].step_id)
        await run_stage(fx_kit, actor, book_id, run)
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        assert record.through_step_id is None

    async def test_page_stopped_before_the_last_step_is_run_through_the_rest_before_the_next_stage(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify the cleanup does not read a geometry that stopped at step one, and finishes it first from its cache.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, through_step_id=step_ids[0]))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))
        geometry = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        cleanup = await head_of(fx_kit, book_id, page, Stage.CLEANUP)
        expect((geometry.through_step_id, geometry.state) == (None, StageState.FRESH))
        expect(cleanup.input_id == geometry.head_version_id)
        expect((await head_of(fx_kit, book_id, page, Stage.GEOMETRY)).params[STRENGTH_PARAMETER] == 3)
        # The first geometry step is not computed twice, and the cleanup has a processor of its own
        expect(fx_kit.fake.runs == 3)
        assert_expectations()

    async def test_edit_made_after_the_first_step_reaches_the_steps_run_after_it(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a manual edit saved while the page is stopped at step one is read by the steps made on the next run.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, through_step_id=step_ids[0]))
        first = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        edit = NewPageEdit(kind=EditorKind.ROTATION, geometry=Rotation(degrees=1.5))
        recipe = await fx_kit.recipes.of_kind(await open_book(fx_kit, book_id), Stage.GEOMETRY, RecipeKind.TEXT)
        key = PageStepKey(page.id, Stage.GEOMETRY, recipe.steps[-1].step_id)
        await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), edit, None)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        last = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        expect(last.edit_hash != '')
        expect(first.id not in {last.id, last.input_id})
        assert_expectations()

    async def test_failing_step_fails_the_stage_and_keeps_the_page_where_it_was(self, fx_kit: ProcessingKit) -> None:
        """Verify a step that fails on a run through it marks the stage failed and keeps the earlier stop.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await prepared_page(fx_kit)
        steps = [Step(processor_key=FAKE_KEY), Step(processor_key=FAKE_KEY, params={FAILING_PARAMETER: True})]
        recipe = await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
        first, second = (step.step_id for step in recipe.steps)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, through_step_id=first))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, through_step_id=second))
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        expect((record.state, record.through_step_id) == (StageState.FAILED, first))
        assert_expectations()

    async def test_a_page_whose_recipe_lacks_the_step_runs_its_whole_recipe(self, fx_kit: ProcessingKit) -> None:
        """Verify a run through a step of the recipe of text runs a plate, whose recipe lacks the step, through it all.

        The step is named once for the pages of every kind, and the recipe of the plate has no step at its place.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, text = await prepared_page(fx_kit)
        plate, _ = await fx_kit.seed_scan_page(book_id, order_key='b0')
        await fx_kit.seed_base_version(book_id, plate)
        plate = evolve(plate, kind=PageKind.PLATE)
        await fx_kit.databases.open(book_id).change(lambda repos, _book_record: repos.pages.update(plate))
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        two = [Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: strength}) for strength in (5, 6)]
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=two), RecipeKind.COLOR_PICTURE)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, through_step_id=step_ids[0]))
        records = [await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases) for page in (text, plate)]
        heads = [await head_of(fx_kit, book_id, page, Stage.GEOMETRY) for page in (text, plate)]
        expect([record.through_step_id for record in records] == [step_ids[0], None])
        expect([head.params[STRENGTH_PARAMETER] for head in heads] == [1, 6])
        assert_expectations()

    @pytest.mark.parametrize('removed', [0, 1], ids=['unknown', 'removed'])
    async def test_run_through_a_step_the_recipe_does_not_have_is_refused(
        self, fx_kit: ProcessingKit, removed: int, fx_open_book: BookOpener
    ) -> None:
        """Verify the request is refused at once, and no job is queued.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param removed: How many steps the recipe loses from its end, the last of which the run names, or none for a
                        step the recipe never had.
        :type removed: int
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _ = await prepared_page(fx_kit)
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        step_id = StepId(uuid4())

        if removed:
            recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
            await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=recipe.steps[:-1]))
            step_id = step_ids[-1]

        run = StageRun(stage=Stage.GEOMETRY, through_step_id=step_id)
        with pytest.raises(ConflictError):
            await fx_kit.service().start_run(fx_open_book(actor, book_id), Stage.GEOMETRY, run, asker=actor)
        assert fx_kit.board.put_jobs == []

    async def test_run_through_a_step_with_every_step_up_to_it_off_is_refused(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify there is nothing to run when the steps up to the one asked are all switched off.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _ = await prepared_page(fx_kit)
        steps = [Step(processor_key=FAKE_KEY, enabled=False), Step(processor_key=FAKE_KEY)]
        recipe = await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
        run = StageRun(stage=Stage.GEOMETRY, through_step_id=recipe.steps[0].step_id)
        with pytest.raises(ConflictError):
            await fx_kit.service().start_run(fx_open_book(actor, book_id), Stage.GEOMETRY, run, asker=actor)

    async def test_run_through_a_step_is_stored_with_the_job_and_read_back(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the step travels in the parameters of the job.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _ = await prepared_page(fx_kit)
        step_ids = await save_three_steps(fx_kit, actor, book_id)
        run = StageRun(stage=Stage.GEOMETRY, through_step_id=step_ids[1])
        job = await fx_kit.service().start_run(fx_open_book(actor, book_id), Stage.GEOMETRY, run, asker=actor)
        assert job.asked(StageRun) == run


class TestPreviewStep:
    """Tests for the ``preview-step`` job."""

    async def test_preview_is_a_version_with_a_preview_file_that_never_becomes_current(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a preview makes a preview-scale version with its preview file only, and records no stage.

        The tiler of the kit is watched, since a thumbnail is a JPEG too and the image of the kit is smaller than
        either, so only the call tells a preview from a thumbnail.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        preview = StepPreview(
            page_id=page.id, stage=Stage.GEOMETRY, steps=(Step(processor_key=FAKE_KEY),), step_index=0
        )

        await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)
        tiler = fx_kit.tiler
        with patch.object(tiler, 'preview', autospec=True, side_effect=tiler.preview) as shrinking:
            await fx_kit.work_queue()

        versions = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_versions.list_matching(
                page.id, VersionFilter(stage=Stage.GEOMETRY, scale=VersionScale.PREVIEW), EVERYTHING
            ),
        )
        [version] = versions.items

        async with fx_kit.files.assets(book_id).readable(
            BookKeys.version_rendition(version, Rendition.PREVIEW)
        ) as file:
            preview_format = image_format(file)
        record = await found_stage(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)

        expect((version.state, fx_kit.fake.previews, fx_kit.fake.runs) == (VersionState.READY, 1, 0))
        expect(shrinking.await_args_list == [call(ANY, ANY)])
        expect(preview_format == JPEG_FORMAT)
        expect(record is None)
        assert_expectations()

    async def test_preview_of_the_same_steps_is_found_in_the_cache(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify moving a parameter back finds the preview that was made, so only changed steps are computed.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        preview = StepPreview(
            page_id=page.id, stage=Stage.GEOMETRY, steps=(Step(processor_key=FAKE_KEY),), step_index=0
        )
        for _ in range(2):
            await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)
            await fx_kit.work_queue()
        assert fx_kit.fake.previews == 1

    async def test_only_the_steps_after_a_changed_one_are_computed_again(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify changing the second step of a form leaves the preview of the first in the cache.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        first = Step(processor_key=FAKE_KEY)
        for strength in (1, 2):
            steps = (first, Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: strength + 1}))
            preview = StepPreview(page_id=page.id, stage=Stage.GEOMETRY, steps=steps, step_index=1)
            await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)
            await fx_kit.work_queue()
        assert fx_kit.fake.previews == 3

    async def test_a_preview_of_a_draft_step_leaves_the_preview_of_the_kept_step_it_equals_to_that_step(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a preview of a step the book does not keep finds the preview of an equal kept step and leaves its step.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _, _ = await ran_steps(fx_kit)
        kept = (await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)).steps[0]

        for step in (kept, evolve(kept, step_id=StepId(uuid4()))):
            preview = StepPreview(page_id=page.id, stage=Stage.GEOMETRY, steps=(step,), step_index=0)
            await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)
            await fx_kit.work_queue()

        versions = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_versions.list_matching(
                page.id, VersionFilter(stage=Stage.GEOMETRY, scale=VersionScale.PREVIEW), EVERYTHING
            ),
        )

        expect([version.step_id for version in versions.items] == [kept.step_id])
        expect(fx_kit.fake.previews == 1)
        assert_expectations()

    async def test_step_switched_off_is_left_out_of_the_preview(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a preview up to the last step runs the steps that are on alone, which here is the first.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        steps = (
            Step(processor_key=FAKE_KEY),
            Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2}, enabled=False),
        )
        preview = StepPreview(page_id=page.id, stage=Stage.GEOMETRY, steps=steps, step_index=1)

        job = await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)

        expect((stored.state, fx_kit.fake.previews) == (JobState.SUCCEEDED, 1))
        assert_expectations()

    async def test_preview_with_every_step_up_to_the_index_off_fails_its_job(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify there is nothing to show when the steps up to the one asked for are all off, and the job says so.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        steps = (
            Step(processor_key=FAKE_KEY, enabled=False),
            Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2}),
        )
        preview = StepPreview(page_id=page.id, stage=Stage.GEOMETRY, steps=steps, step_index=0)

        job = await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)

        expect((stored.state, fx_kit.fake.previews) == (JobState.FAILED, 0))
        expect('switched off' in stored.error)
        assert_expectations()

    async def test_step_of_a_form_that_does_not_fit_its_processor_is_rejected_at_the_request(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a preview whose parameters are wrong before any job is recorded.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        preview = StepPreview(
            page_id=page.id,
            stage=Stage.GEOMETRY,
            steps=(Step(processor_key=FAKE_KEY, params={'unknown': 1}),),
            step_index=0,
        )
        with pytest.raises(InvalidParametersError):
            await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)

    async def test_preview_of_a_page_without_an_image_fails_its_job(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a preview on a placeholder ends the job failed with the reason.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        placeholder = make_page()
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.pages.add(placeholder))
        preview = StepPreview(
            page_id=placeholder.id, stage=Stage.GEOMETRY, steps=(Step(processor_key=FAKE_KEY),), step_index=0
        )

        job = await fx_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)
        await fx_kit.work_queue()
        stored = stored_job(fx_kit, job.id)

        assert (stored.state, stored.error) == (JobState.FAILED, 'The page has no image to preview a step on.')


class SeededPage(NamedTuple):
    """The account, the book and the page a change made while a job runs is made on.

    :ivar actor: Account owning the book.
    :ivar book_id: The identifier of the book.
    :ivar page: The page the job runs.
    """

    actor: Actor
    book_id: BookId
    page: Page


async def delete_the_page(_kit: ProcessingKit, seeded: SeededPage) -> None:
    """Delete the page, as a request of the user does while a job of the stage runs.

    :param _kit: What the processing services of the test share, which this change does not need.
    :type _kit: ProcessingKit
    :param seeded: The record of the book and the page.
    :type seeded: SeededPage
    """
    await _kit.databases.open(seeded.book_id).change(lambda repos, _book_record: repos.pages.delete(seeded.page.id))


async def set_a_setting_by_hand(kit: ProcessingKit, seeded: SeededPage) -> None:
    """Give the page its own strength for the geometry step, through the service the interface uses.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param seeded: The account, the record of the book and the page.
    :type seeded: SeededPage
    """
    key = await kit.edit_key(seeded.book_id, seeded.page, Stage.GEOMETRY, FAKE_KEY)
    await PageValues(kit, seeded.actor, seeded.book_id).set(key, STRENGTH_PARAMETER, STRENGTH_BY_HAND)


async def replace_the_input(_kit: ProcessingKit, seeded: SeededPage) -> None:
    """Make another ready version the current one of the page split, which the geometry stage reads.

    :param _kit: What the processing services of the test share, which this change does not need.
    :type _kit: ProcessingKit
    :param seeded: The record of the book and the page.
    :type seeded: SeededPage
    """

    def replace(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Add a copy of the base version under another identifier, and make it the head of the page split.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        [base] = repos.page_versions.list_base_versions([seeded.page.id])
        other = evolve(base, id=PageVersionId(OTHER_INPUT_ID))
        record = repos.page_stages.get(PageStageKey(seeded.page.id, Stage.PAGE_SPLIT))
        repos.page_versions.add(other)
        repos.page_stages.save(evolve(record, head_version_id=other.id))

    await _kit.databases.open(seeded.book_id).change(replace)


async def save_the_recipe(kit: ProcessingKit, seeded: SeededPage) -> None:
    """Save the geometry recipe with another strength, as the form of the recipe does.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param seeded: The account and the record of the book owning the recipe.
    :type seeded: SeededPage
    """
    recipe = await kit.recipe_of(seeded.actor, seeded.book_id, Stage.GEOMETRY)
    draft = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: STRENGTH_BY_HAND})])
    await kit.service().save_recipe(
        open_for(seeded.actor, seeded.book_id),
        RecipeKey(Stage.GEOMETRY, recipe.id),
        draft,
    )


async def set_a_value_for_the_odd_pages(kit: ProcessingKit, seeded: SeededPage) -> None:
    """Give the odd pages, the first of which is the page, their own strength for the geometry step.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param seeded: The page and its book.
    :type seeded: SeededPage
    """
    recipe = await kit.recipe_of(seeded.actor, seeded.book_id, Stage.GEOMETRY)
    target = ValueTarget(scope=ValueScope.ODD, page_ids=(), group_label='')
    field = ValueField(step_id=recipe.steps[0].step_id, name=STRENGTH_PARAMETER, target=target)
    await kit.page_settings().change(open_for(seeded.actor, seeded.book_id), field, STRENGTH_BY_HAND)


async def set_a_value_for_the_group(kit: ProcessingKit, seeded: SeededPage) -> None:
    """Put the page in a group, and give the pages of the group their own strength for the geometry step.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param seeded: The page and its book.
    :type seeded: SeededPage
    """
    await kit.databases.open(seeded.book_id).change(
        lambda repos, _book_record: repos.pages.update(evolve(repos.pages.get(seeded.page.id), group_label=GROUP_LABEL))
    )

    recipe = await kit.recipe_of(seeded.actor, seeded.book_id, Stage.GEOMETRY)
    target = ValueTarget(scope=ValueScope.GROUP, page_ids=(), group_label=GROUP_LABEL)
    field = ValueField(step_id=recipe.steps[0].step_id, name=STRENGTH_PARAMETER, target=target)
    await kit.page_settings().change(open_for(seeded.actor, seeded.book_id), field, STRENGTH_BY_HAND)


async def change_the_kind_of_the_page(kit: ProcessingKit, seeded: SeededPage) -> None:
    """Give the recipe of black-and-white pictures another strength, and tell that the page shows such a picture.

    The page moves to the recipe of its new kind, whose step runs with other parameters than the one the job followed.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param seeded: The page and its book.
    :type seeded: SeededPage
    """
    stronger = Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: STRENGTH_BY_HAND})
    await kit.edit_recipe(
        seeded.actor, seeded.book_id, Stage.GEOMETRY, RecipeDraft(steps=[stronger]), kind=RecipeKind.BW_PICTURE
    )

    pages = make_page_service((kit.events, kit.board))
    await pages.update(
        open_for(seeded.actor, seeded.book_id), seeded.page.id, PageChanges(content_type=ContentType.BW_PICTURE)
    )


class TestRunApplyStep:
    """Tests for the change that makes the result of a run current, which reads again what the run went by."""

    @pytest.mark.parametrize(
        'change',
        [
            pytest.param(delete_the_page, id='page-deleted'),
            pytest.param(set_a_setting_by_hand, id='setting-set-by-hand'),
            pytest.param(replace_the_input, id='input-replaced'),
            pytest.param(save_the_recipe, id='recipe-saved'),
            pytest.param(set_a_value_for_the_odd_pages, id='value-of-the-side-set'),
            pytest.param(set_a_value_for_the_group, id='value-of-the-group-set'),
            pytest.param(change_the_kind_of_the_page, id='kind-changed'),
        ],
    )
    async def test_a_run_whose_basis_changed_meanwhile_is_skipped_and_makes_nothing_current(
        self,
        fx_kit: ProcessingKit,
        fx_writers: WriterSpies,
        change: Callable[[ProcessingKit, SeededPage], Awaitable[None]],
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a change that lands while the steps run leaves the stage without a head.

        The change lands after the step is computed and before the change that stores its version, which is where a
        request made while the job runs lands. The job ends as succeeded with no page made, since a page that was
        skipped is not a failure, and the stage keeps the mark the change gave it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_writers: Lets a change land while the kit's writer writes the files of the first version.
        :type fx_writers: WriterSpies
        :param change: The change another request makes while the job runs.
        :type change: Callable[[ProcessingKit, SeededPage], Awaitable[None]]
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = SeededPage(*await prepared_page(fx_kit))
        job = await fx_kit.service().start_run(
            fx_open_book(seeded.actor, seeded.book_id),
            Stage.GEOMETRY,
            StageRun(stage=Stage.GEOMETRY),
            asker=seeded.actor,
        )

        async def change_the_basis(_: PageId) -> None:
            """Make the change of the case while the version of the page is written.

            :param _: Page whose version is written, which is the seeded page.
            :type _: PageId
            """
            await change(fx_kit, seeded)

        fx_writers.acting_on_first(change_the_basis, writer=fx_kit.writer)
        await fx_kit.work_queue()

        stored = stored_job(fx_kit, job.id)
        record = await found_stage(seeded.book_id, seeded.page, Stage.GEOMETRY, databases=fx_open_book.databases)

        expect((stored.state, stored.progress.total, stored.error) == (JobState.SUCCEEDED, 1, ''))
        expect(record is None)
        assert_expectations()

    async def test_the_files_of_a_page_deleted_while_its_steps_ran_are_discarded(
        self, fx_kit: ProcessingKit, fx_writers: WriterSpies, fx_open_book: BookOpener
    ) -> None:
        """Verify the run leaves no file under the directory of the page that went away while it computed.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_writers: Lets a change land while the kit's writer writes the files of the first version.
        :type fx_writers: WriterSpies
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = SeededPage(*await prepared_page(fx_kit))
        await fx_kit.service().start_run(
            fx_open_book(seeded.actor, seeded.book_id),
            Stage.GEOMETRY,
            StageRun(stage=Stage.GEOMETRY),
            asker=seeded.actor,
        )

        async def delete_it(_: PageId) -> None:
            """Delete the page while its version is written.

            :param _: Page whose version is written, which is the seeded page.
            :type _: PageId
            """
            await delete_the_page(fx_kit, seeded)

        fx_writers.acting_on_first(delete_it, writer=fx_kit.writer)
        await fx_kit.work_queue()
        left = await fx_kit.files.assets(seeded.book_id).size_of(BookKeys.page(seeded.page.id))
        assert left == 0

    async def test_a_mark_and_a_comment_put_on_the_version_while_it_ran_are_kept(
        self, fx_kit: ProcessingKit, fx_writers: WriterSpies
    ) -> None:
        """Verify the change that stores the result of a step does not write the mark of the version it read before.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_writers: Lets a change land while the kit's writer writes the files of the first version.
        :type fx_writers: WriterSpies
        """
        actor, book_id, page = await prepared_page(fx_kit)

        async def mark_the_running_version(_: PageId) -> None:
            """Mark and comment the version of the stage that is being made, through a catalogue database of its own.

            :param _: Page whose version is written, which is the page of the run.
            :type _: PageId
            """
            listed = await stage_versions(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
            [running] = [version for version in listed.items if version.state is VersionState.RUNNING]
            await fx_kit.databases.open(book_id).change(
                lambda repos, _book_record: repos.page_versions.update(
                    evolve(running, mark=ResultMark.BAD, comment=COMMENT_BY_HAND)
                ),
            )

        fx_writers.acting_on_first(mark_the_running_version, writer=fx_kit.writer)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        head = await head_of(fx_kit, book_id, page, Stage.GEOMETRY)
        expect((head.state, head.mark, head.comment) == (VersionState.READY, ResultMark.BAD, COMMENT_BY_HAND))
        assert_expectations()


async def interrupted_book(kit: ProcessingKit) -> tuple[Actor, BookId, list[Page], Job]:
    """Seed a book of three pages and cancel a run of its geometry stage while the step of the third page is under way.

    The step is let go after the cancel, so it finishes and stores its version, and the job stops at the boundary of
    the task, before it makes the page current.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The actor, the book, the pages in book order, and the job as it was cancelled.
    :rtype: tuple[Actor, BookRecord, list[Page], Job]
    """
    actor, book_id = await kit.seed_book()
    pages = []
    for number in range(INTERRUPTED_BOOK_PAGES):
        page, _ = await kit.seed_scan_page(book_id, order_key=f'a{number}')
        await kit.seed_base_version(book_id, page)
        pages.append(page)

    job = await kit.service().start_run(
        open_for(actor, book_id),
        Stage.GEOMETRY,
        StageRun(stage=Stage.GEOMETRY),
        asker=actor,
    )
    async with steps_held(kit, after=INTERRUPTED_BOOK_PAGES - 1):
        await kit.board.cancel(job.id)

    return actor, book_id, pages, job


class TestCancelledRun:
    """Tests for a run that is cancelled while a task is under way, which stops between two tasks."""

    async def test_cancel_between_tasks_keeps_the_finished_versions_and_fails_no_page(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify the pages the run finished stay fresh, the task under way keeps its version, and no page is failed.

        The third step finishes after the cancel, so its version is stored as ready, and the cancellation raised after
        it passes the handlers that record a failed page, which leaves the third page without a record of the stage.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, pages, job = await interrupted_book(fx_kit)
        records = [await found_stage(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases) for page in pages]
        versions = [await stage_versions(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases) for page in pages]
        expect(stored_job(fx_kit, job.id).state is JobState.CANCELLED)
        expect(
            [None if record is None else record.state for record in records]
            == [StageState.FRESH, StageState.FRESH, None]
        )
        expect(
            [[version.state for version in listed.items] for listed in versions]
            == [[VersionState.READY]] * INTERRUPTED_BOOK_PAGES
        )
        expect(fx_kit.fake.runs == INTERRUPTED_BOOK_PAGES)
        assert_expectations()


class TestRestart:
    """Tests for a run asked for after the process restarted, whose board holds none of the jobs of the one before."""

    async def test_whole_book_run_after_a_restart_goes_over_the_page_that_was_left_and_makes_its_running_version_again(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify only the third page gets tasks, and its version that a crash left running is made again.

        The run is interrupted after its second page, and the version of the third page is put back in the state a
        crash in the middle of its step leaves, which is running and without its files. The new board stands for the
        process after the restart: it holds no job, and the database and the files are the ones the first left.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, pages, interrupted = await interrupted_book(fx_kit)
        [left] = (await stage_versions(book_id, pages[-1], Stage.GEOMETRY, databases=fx_open_book.databases)).items
        await change_versions(
            book_id,
            lambda versions: versions.update(
                evolve(left, state=VersionState.RUNNING, renditions=None, tiles_ready=False)
            ),
            databases=fx_open_book.databases,
        )

        restarted = ProcessingKit(fx_kit.database, fx_open_book)
        job = await restarted.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await restarted.work_queue()
        stored = stored_job(restarted, job.id)
        made_again = await restarted.stored_version(book_id, left.id)
        record = await found_stage(book_id, pages[-1], Stage.GEOMETRY, databases=fx_open_book.databases)

        with pytest.raises(NotFoundError):
            restarted.board.get(interrupted.id)

        expect((stored.state, stored.progress.done, stored.progress.total) == (JobState.SUCCEEDED, 1, 1))
        expect(restarted.fake.runs == 1)
        expect((made_again.state, made_again.renditions is not None) == (VersionState.READY, True))
        expect(record is not None and (record.state, record.head_version_id) == (StageState.FRESH, left.id))
        assert_expectations()


class TestStartRun:
    """Tests for the reads that ``ProcessingService.start_run`` makes before it queues the job."""

    async def test_run_over_chosen_pages_with_stored_recipes_takes_one_read(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the pages and the recipes are read in one transaction of the book, not one for each.

        The recipes are stored by a first read of them, the mode is ``keep`` and no step is named, so the request needs
        no plan beyond the check. The job is stored by a change, which is no read.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page = await prepared_page(fx_kit)
        await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        database = CountingBookDatabase(fx_open_book.databases.open(book_id))
        BookDatabase.register(lambda _dir_name: database)
        book = fx_open_book(actor, book_id)
        run = StageRun(stage=Stage.GEOMETRY, page_ids=(page.id,))

        await fx_kit.service().start_run(book, Stage.GEOMETRY, run, asker=actor)

        assert database.reads == 1


class TestSplitImported:
    """Tests for ProcessingService.split_imported()."""

    @staticmethod
    def _splitting_kit(kit: ProcessingKit, opener: BookOpener) -> ProcessingKit:
        """Build a kit over the books of another whose recipes of the page split split the pages without the user.

        :param kit: The kit of the test, whose catalogue and books the new kit shares.
        :type kit: ProcessingKit
        :param opener: Opens the books of the test with their databases.
        :type opener: BookOpener
        :returns: The kit whose page split is ``split.auto``.
        :rtype: ProcessingKit
        """
        template = RecipeTemplate(processor_keys=(AutoSplitProcessor.spec.key,))
        return ProcessingKit(
            kit.database,
            opener,
            processors=[SplitNone(), AutoSplitProcessor()],
            defaults=DefaultRecipes({Stage.PAGE_SPLIT: dict.fromkeys(RecipeKind, template)}),
        )

    async def test_pages_of_the_sources_get_a_run_of_the_split_ahead_of_the_queued_jobs(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the pages of the sources are split by a run put next up when the recipe needs no user.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        kit = self._splitting_kit(fx_kit, fx_open_book)
        actor, book_id = await kit.seed_book()
        page, scan = await kit.seed_scan_page(book_id)
        job = await kit.service().split_imported(fx_open_book(actor, book_id), [scan.source_id])
        assert job is not None
        expect(job.kind is JobKind.RUN_STAGE)
        expect(job.work == StageRun(stage=Stage.PAGE_SPLIT, page_ids=(page.id,)))
        expect([queued.id for queued in kit.board.put_jobs] == [job.id])
        assert_expectations()

    async def test_sources_without_pages_queue_nothing(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Verify sources that gave no page queue no run, even when the recipe splits without the user.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        kit = self._splitting_kit(fx_kit, fx_open_book)
        actor, book_id = await kit.seed_book()
        job = await kit.service().split_imported(fx_open_book(actor, book_id), [])
        expect(job is None)
        expect(kit.board.put_jobs == [])
        assert_expectations()

    async def test_a_recipe_that_waits_for_the_user_queues_nothing(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the pages are left as they are when the first step of the page split is one the user runs.

        :param fx_kit: What the processing services of the test share, whose page split is ``split.none``.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        _, scan = await fx_kit.seed_scan_page(book_id)
        job = await fx_kit.service().split_imported(fx_open_book(actor, book_id), [scan.source_id])
        expect(job is None)
        expect(fx_kit.board.put_jobs == [])
        assert_expectations()
