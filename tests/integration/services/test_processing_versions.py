"""Tests for the current version of a stage, the list of versions, tiles on request, collection and coordinates."""

from contextlib import asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError, InvalidParametersError, NotFoundError
from bookreviver.domain.events import JobChanged, PageVersionReady
from bookreviver.domain.geometry import Point, Quad, Transform, TransformKind
from bookreviver.domain.ids import PageVersionId, StepId
from bookreviver.domain.images import Rendition
from bookreviver.domain.jobs import JobKind, JobState, StageRun, StepPreview, TileCut
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.versions import (
    CollectionReport,
    ResultMark,
    VersionData,
    VersionFilter,
    VersionScale,
    VersionState,
)
from bookreviver.services.processing_jobs import VERSIONS_LEFT, ProcessingJobs
from bookreviver.services.version_clearing import BEING_COLLECTED
from tests.harness.builders.domain import EPOCH, make_page_stage, open_for
from tests.harness.builders.processing import (
    IMAGE_CONTENT,
    change_versions,
    found_stage,
    found_version,
    open_book,
    stage_versions,
    started_after,
    stored_job,
)
from tests.harness.builders.spreads import run_stage, stage_of
from tests.harness.concurrency.held_steps import steps_held
from tests.harness.fakes.processors import STRENGTH_PARAMETER, FakeProcessor

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId, StorageKey
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.pages import Page
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.database import LocatedBookDatabases
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

EVERYTHING: SliceRequest = SliceRequest(limit=100)
BATCH_ARG: str = 'batch_size'
# The attribute of the jobs that holds how many versions a collection deletes before it commits
BATCH_SIZE_ATTRIBUTE: str = 'COLLECTION_BATCH_SIZE'
STATE_ARGUMENT: str = 'state'
OTHER_STAGE_REASON: str = 'another stage'
PREVIEW_REASON: str = 'preview'
# A version of the geometry stage a test adds beside the one the run made, with a strength of its own
CHOSEN_VERSION_ID: str = '0123456789abcdef'
# A second version of the page beside the old one, and a preview of it
OTHER_VERSION_ID: PageVersionId = PageVersionId('0f0f0f0f0f0f0f0f')
PREVIEW_VERSION_ID: PageVersionId = PageVersionId('fedcbafedcbafedc')
# The method of the asset store that removes the directory of a version, which the tests make fail
DELETE_PREFIX: str = 'delete_prefix'
READ_ONLY_DISK: str = 'The disk is read only.'
REFUSED_DIRECTORY: str = 'The disk refuses this directory.'
NO_FILTER: VersionFilter = VersionFilter()
HALF: Quad = Quad(
    top_left=Point(x=1100, y=0),
    top_right=Point(x=2200, y=0),
    bottom_right=Point(x=2200, y=1561),
    bottom_left=Point(x=1100, y=1561),
)


async def ran_geometry(kit: ProcessingKit) -> tuple[Actor, BookId, Page, PageVersion]:
    """Seed a page and run the geometry stage on it once.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The actor, the book, the page and the version the run made.
    :rtype: tuple[Actor, BookRecord, Page, PageVersion]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
    record = await stage_of(book_id, page, Stage.GEOMETRY, databases=kit.databases)
    assert record.head_version_id is not None
    return actor, book_id, page, await kit.stored_version(book_id, record.head_version_id)


async def ran_two_steps(
    kit: ProcessingKit, *, first_on: bool = True
) -> tuple[Actor, BookId, Page, list[StepId], list[PageVersion]]:
    """Seed a page, save a geometry recipe of two steps of one processor, and run it.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param first_on: Whether the first step is switched on.
    :type first_on: bool
    :returns: The actor, the book, the page, the identifiers of the two steps, and the versions the run made in the
              order of their steps.
    :rtype: tuple[Actor, BookRecord, Page, list[StepId], list[PageVersion]]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)
    steps = [Step(processor_key=FakeProcessor.spec.key, enabled=first_on), Step(processor_key=FakeProcessor.spec.key)]
    recipe = await kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
    await run_stage(kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
    found = await kit.databases.open(book_id).read(lambda repos: repos.page_versions.list_for_page(page.id))
    in_stage = [version for version in found if version.stage is Stage.GEOMETRY]
    # The order is the one of the chain, not of the creation times: each step reads the version of the step before
    # it, and the first reads the image of an earlier stage
    read = {version.input_id: version for version in in_stage}
    made: list[PageVersion] = []
    next_version = next((version for version in in_stage if version.input_id not in {v.id for v in in_stage}), None)
    while next_version is not None:
        made.append(next_version)
        next_version = read.get(next_version.id)
    return actor, book_id, page, [step.step_id for step in recipe.steps], made


async def mark_version(
    book_id: BookId, version: PageVersion, mark: ResultMark, *, databases: LocatedBookDatabases
) -> None:
    """Set the mark of a stored version.

    :param book_id: Book that holds the version.
    :type book_id: BookId
    :param version: The version.
    :type version: PageVersion
    :param mark: The mark to set.
    :type mark: ResultMark
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    """
    await change_versions(book_id, lambda versions: versions.update(evolve(version, mark=mark)), databases=databases)


@asynccontextmanager
async def previewed(
    kit: ProcessingKit, actor: Actor, book_id: BookId, page: Page, state: JobState
) -> AsyncGenerator[Job]:
    """Ask for a preview of a page, which stays queued, or runs until its step is held inside the processor.

    Leaving the block lets a held step go and the board run what it holds.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: The identifier of the book.
    :type book_id: BookId
    :param page: The page to preview a geometry step on.
    :type page: Page
    :param state: Whether the preview is left queued, or is running while its step is held.
    :type state: JobState
    :returns: Generator yielding the preview job.
    :rtype: AsyncGenerator[Job]
    """
    steps = (Step(processor_key=FakeProcessor.spec.key),)
    preview = await kit.service().start_preview(
        open_for(actor, book_id),
        StepPreview(page_id=page.id, stage=Stage.GEOMETRY, steps=steps, step_index=0),
    )
    if state is JobState.RUNNING:
        async with steps_held(kit):
            yield preview
    else:
        yield preview


async def queued_choice(
    kit: ProcessingKit, actor: Actor, book_id: BookId, page: Page, version_id: PageVersionId
) -> Job:
    """Ask for a version of the geometry stage of a page to be made current, which puts a job and runs nothing.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: The identifier of the book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :param version_id: The version to make current.
    :type version_id: PageVersionId
    :returns: The queued job.
    :rtype: Job
    """
    return await kit.service().choose_version(open_for(actor, book_id), page.id, Stage.GEOMETRY, version_id)


async def add_second_version(kit: ProcessingKit, book_id: BookId, first: PageVersion) -> PageVersion:
    """Store a second ready version of the geometry of the page of a version, with a strength of its own.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The identifier of the book.
    :type book_id: BookId
    :param first: The version the run made, which the second copies.
    :type first: PageVersion
    :returns: The second version, which is not current.
    :rtype: PageVersion
    """
    second = evolve(first, id=PageVersionId(CHOSEN_VERSION_ID), params={STRENGTH_PARAMETER: 7})
    await kit.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(second))
    return second


class TestChooseVersion:
    """Tests for ProcessingService.choose_version."""

    async def test_old_version_becomes_current_and_the_later_stages_become_stale(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify choosing an earlier version of the geometry makes it current and marks the cleanup stale.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        # The cleanup stage is judged by its recipe, which the book gets when the recipes of the stage are first read
        await fx_kit.recipe_of(actor, book_id, Stage.CLEANUP)
        second = evolve(first, id=PageVersionId(CHOSEN_VERSION_ID), params={STRENGTH_PARAMETER: 7})

        def add_second(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Add the second version, and a record of the cleanup stage that reads the first.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.page_versions.add(second)
            repos.page_stages.save(make_page_stage(page_id=page.id, stage=Stage.CLEANUP, head_version_id=first.id))

        await fx_open_book.databases.open(book_id).change(add_second)
        job = await queued_choice(fx_kit, actor, book_id, page, second.id)
        await fx_kit.work_queue()
        chosen = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)
        later = await stage_of(book_id, page, Stage.CLEANUP, databases=fx_open_book.databases)
        expect((job.kind, stored_job(fx_kit, job.id).state) == (JobKind.CHOOSE_VERSION, JobState.SUCCEEDED))
        expect((chosen.head_version_id, chosen.state) == (second.id, StageState.FRESH))
        expect(later.state is StageState.STALE)
        assert_expectations()

    async def test_a_choice_asked_for_during_a_collection_fails_when_the_collection_deleted_its_version(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a choice waits behind a collection, and fails with nothing written when its version went meanwhile.

        The version is one nothing needs, so the collection that runs first deletes it, and the choice that is checked
        again when its turn comes finds no such version.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        second = await add_second_version(fx_kit, book_id, first)
        collection = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        job = await queued_choice(fx_kit, actor, book_id, page, second.id)
        await fx_kit.work_queue()
        ended = stored_job(fx_kit, job.id)
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)
        expect(job.state is JobState.QUEUED)
        expect((ended.state, str(second.id) in ended.error) == (JobState.FAILED, True))
        expect(started_after(fx_kit, job.id, collection.id))
        expect(record.head_version_id == first.id)
        assert_expectations()

    @pytest.mark.parametrize(STATE_ARGUMENT, [JobState.QUEUED, JobState.RUNNING])
    async def test_a_preview_of_the_book_is_cancelled_and_the_choice_goes_on(
        self, fx_kit: ProcessingKit, state: JobState, fx_open_book: BookOpener
    ) -> None:
        """Verify choosing a version takes the book from a preview, queued or running, instead of waiting behind it.

        The editor of a step asks for a preview by itself, so a choice made a moment later finds one.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param state: Whether the preview is queued, or the board has taken it and a task of it is under way.
        :type state: JobState
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        second = await add_second_version(fx_kit, book_id, first)
        async with previewed(fx_kit, actor, book_id, page, state) as preview:
            job = await queued_choice(fx_kit, actor, book_id, page, second.id)
        await fx_kit.work_queue()
        announced = [
            (event.job.id, event.job.state) for event in fx_kit.events.published if isinstance(event, JobChanged)
        ]
        chosen = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)
        expect(stored_job(fx_kit, job.id).state is JobState.SUCCEEDED)
        expect(chosen.head_version_id == second.id)
        expect(stored_job(fx_kit, preview.id).state is JobState.CANCELLED)
        expect((preview.id, JobState.CANCELLED) in announced)
        assert_expectations()

    @pytest.mark.parametrize('active', [JobKind.RUN_STAGE, JobKind.MEASURE_BOOK])
    async def test_a_choice_waits_behind_a_run_or_a_measure_and_is_made_once_it_ended(
        self, fx_kit: ProcessingKit, active: JobKind, fx_open_book: BookOpener
    ) -> None:
        """Verify a choice asked for while a run or a measure of the book is queued is a job that waits behind it.

        The stage keeps its version while the earlier job is queued, and the chosen one is current once it ended.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param active: The kind of the job that is queued.
        :type active: JobKind
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        second = await add_second_version(fx_kit, book_id, first)
        before = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)
        earlier = await fx_kit.starter.enqueue(await open_book(fx_kit, book_id), active, StageRun(stage=Stage.GEOMETRY))
        job = await queued_choice(fx_kit, actor, book_id, page, second.id)
        waiting = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)
        await fx_kit.work_queue()
        after = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)
        expect((job.state, waiting) == (JobState.QUEUED, before))
        expect(stored_job(fx_kit, job.id).state is JobState.SUCCEEDED)
        expect(started_after(fx_kit, job.id, earlier.id))
        expect(after.head_version_id == second.id)
        assert_expectations()

    async def test_a_version_that_cannot_be_current_does_not_cancel_the_preview(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a version of another stage before anything is queued, and keep the preview queued.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        preview = await fx_kit.starter.enqueue(await open_book(fx_kit, book_id), JobKind.PREVIEW_STEP)
        queued = len(fx_kit.board.put_jobs)
        with pytest.raises(ConflictError, match=OTHER_STAGE_REASON):
            await fx_kit.service().choose_version(fx_open_book(actor, book_id), page.id, Stage.CLEANUP, first.id)
        expect(stored_job(fx_kit, preview.id).state is JobState.QUEUED)
        expect(fx_kit.board.put_jobs[queued:] == [])
        assert_expectations()

    async def test_old_versions_are_kept_when_a_later_one_is_chosen(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify choosing a version deletes no other version of the page.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        await queued_choice(fx_kit, actor, book_id, page, first.id)
        await fx_kit.work_queue()
        versions = await stage_versions(book_id, page, None, databases=fx_open_book.databases)
        assert versions.total == 2

    @pytest.mark.parametrize(
        ('make_unfit', 'match'),
        [
            (lambda version: evolve(version, state=VersionState.FAILED), 'not ready'),
            (lambda version: evolve(version, scale=VersionScale.PREVIEW), PREVIEW_REASON),
            (lambda version: evolve(version, stage=Stage.CLEANUP), OTHER_STAGE_REASON),
        ],
        ids=['failed', 'preview', 'other-stage'],
    )
    async def test_version_that_cannot_be_current_is_a_conflict(
        self,
        fx_kit: ProcessingKit,
        make_unfit: Callable[[PageVersion], PageVersion],
        match: str,
        fx_open_book: BookOpener,
    ) -> None:
        """Reject a version that is failed, a preview, or of another stage.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param make_unfit: Function making the version unfit.
        :type make_unfit: Callable[[PageVersion], PageVersion]
        :param match: Text the error says.
        :type match: str
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        unfit = evolve(make_unfit(first), id=PageVersionId('fedcba9876543210'))
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(unfit))
        with pytest.raises(ConflictError, match=match):
            await fx_kit.service().choose_version(fx_open_book(actor, book_id), page.id, Stage.GEOMETRY, unfit.id)

    async def test_version_of_another_page_is_not_found(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Reject a version that belongs to another page, as if it did not exist.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, first = await ran_geometry(fx_kit)
        other, _ = await fx_kit.seed_scan_page(book_id, order_key='a1')
        with pytest.raises(NotFoundError):
            await fx_kit.service().choose_version(fx_open_book(actor, book_id), other.id, Stage.GEOMETRY, first.id)

    async def test_version_without_a_pyramid_gets_a_job_that_cuts_it(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a chosen version whose pyramid is not cut has a ``cut-tiles`` job follow the choice, ahead of the queue.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        untiled = evolve(first, id=PageVersionId('0011223344556677'), tiles_ready=False)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(untiled))
        job = await queued_choice(fx_kit, actor, book_id, page, untiled.id)
        later = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        [cutting] = [
            put for put in fx_kit.board.put_jobs if put.kind is JobKind.CUT_TILES and put.created_at > job.created_at
        ]
        expect(cutting.asked(TileCut).version_ids == (untiled.id,))
        expect(started_after(fx_kit, cutting.id, job.id))
        expect(started_after(fx_kit, later.id, cutting.id))
        assert_expectations()


class TestVersions:
    """Tests for listing and reading the versions of a page."""

    async def test_versions_are_listed_by_stage_and_scale(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the filter narrows the list, and a version is read by its identifier.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        everything = await fx_kit.service().versions(fx_open_book(actor, book_id), page.id, NO_FILTER, EVERYTHING)
        geometry = await fx_kit.service().versions(
            fx_open_book(actor, book_id),
            page.id,
            VersionFilter(stage=Stage.GEOMETRY, scale=VersionScale.FULL),
            EVERYTHING,
        )
        previews = await fx_kit.service().versions(
            fx_open_book(actor, book_id), page.id, VersionFilter(scale=VersionScale.PREVIEW), EVERYTHING
        )
        read = await fx_kit.service().version(fx_open_book(actor, book_id), page.id, first.id)
        expect((everything.total, geometry.total, previews.total) == (2, 1, 0))
        expect(read == first)
        assert_expectations()


class TestVersionsOfAStep:
    """Tests for the step and mark filters of ProcessingService.versions."""

    async def test_each_step_lists_the_version_its_place_in_the_chain_gives(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify two steps of one processor are told apart by their place, and each lists its own version only.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, [first, second], [made_first, made_second] = await ran_two_steps(fx_kit)
        service = fx_kit.service()
        by_first = await service.versions(
            fx_open_book(actor, book_id), page.id, VersionFilter(stage=Stage.GEOMETRY, step_id=first), EVERYTHING
        )
        by_second = await service.versions(
            fx_open_book(actor, book_id),
            page.id,
            VersionFilter(stage=Stage.GEOMETRY, step_id=second),
            EVERYTHING,
        )
        expect(list(by_first.items) == [made_first])
        expect(list(by_second.items) == [made_second])
        expect((by_first.total, by_second.total) == (1, 1))
        assert_expectations()

    async def test_a_step_switched_off_has_no_versions_and_the_next_one_takes_its_place(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a step that is off lists nothing, and the step after it stands first in the chain.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, [off, on], [made] = await ran_two_steps(fx_kit, first_on=False)
        service = fx_kit.service()
        of_off = await service.versions(
            fx_open_book(actor, book_id), page.id, VersionFilter(stage=Stage.GEOMETRY, step_id=off), EVERYTHING
        )
        of_on = await service.versions(
            fx_open_book(actor, book_id), page.id, VersionFilter(stage=Stage.GEOMETRY, step_id=on), EVERYTHING
        )
        expect(of_off.total == 0)
        expect(list(of_on.items) == [made])
        assert_expectations()

    async def test_the_mark_narrows_the_list_of_a_step_and_of_a_stage(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify only the versions that carry the mark are listed, with the step and without it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, [first, _], [made_first, _] = await ran_two_steps(fx_kit)
        await mark_version(book_id, made_first, ResultMark.BAD, databases=fx_open_book.databases)
        service = fx_kit.service()
        bad_of_step = await service.versions(
            fx_open_book(actor, book_id),
            page.id,
            VersionFilter(stage=Stage.GEOMETRY, step_id=first, mark=ResultMark.BAD),
            EVERYTHING,
        )
        good_of_step = await service.versions(
            fx_open_book(actor, book_id),
            page.id,
            VersionFilter(stage=Stage.GEOMETRY, step_id=first, mark=ResultMark.GOOD),
            EVERYTHING,
        )
        bad_of_stage = await service.versions(
            fx_open_book(actor, book_id),
            page.id,
            VersionFilter(stage=Stage.GEOMETRY, mark=ResultMark.BAD),
            EVERYTHING,
        )
        expect([version.id for version in bad_of_step.items] == [made_first.id])
        expect(good_of_step.total == 0)
        expect([version.id for version in bad_of_stage.items] == [made_first.id])
        assert_expectations()

    async def test_the_window_of_a_step_list_is_cut_and_its_total_is_the_whole(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the offset and the limit apply to the versions of the step and the total counts every one.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, [first, _], _ = await ran_two_steps(fx_kit)
        window = await fx_kit.service().versions(
            fx_open_book(actor, book_id),
            page.id,
            VersionFilter(stage=Stage.GEOMETRY, step_id=first),
            SliceRequest(offset=1, limit=1),
        )
        assert (list(window.items), window.total) == ([], 1)

    async def test_a_step_no_recipe_has_is_not_found_and_a_step_without_its_stage_is_refused(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an unknown step is not an empty list, and a step needs the stage it belongs to.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, [first, _], _ = await ran_two_steps(fx_kit)
        with pytest.raises(NotFoundError):
            await fx_kit.service().versions(
                fx_open_book(actor, book_id),
                page.id,
                VersionFilter(stage=Stage.GEOMETRY, step_id=StepId(uuid4())),
                EVERYTHING,
            )
        with pytest.raises(InvalidParametersError):
            await fx_kit.service().versions(
                fx_open_book(actor, book_id), page.id, VersionFilter(step_id=first), EVERYTHING
            )


class TestStartTiles:
    """Tests for the pyramids a viewer asks for."""

    async def test_job_cuts_the_pyramid_of_a_version_and_announces_it(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a version without a pyramid gets one from the job, and the viewer is told.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        untiled = evolve(first, id=PageVersionId('8899aabbccddeeff'), tiles_ready=False)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(untiled))
        await fx_kit.store_files(untiled, book_id)
        job = await fx_kit.service().start_tiles(fx_open_book(actor, book_id), page.id, untiled.id)
        await fx_kit.work_queue()
        cut = await fx_kit.stored_version(book_id, untiled.id)
        tiles = BookKeys.version_rendition(cut, Rendition.TILES)
        async with fx_kit.files.assets(book_id).readable(tiles) as directory:
            exists = directory.is_dir()
        expect((cut.tiles_ready, exists) == (True, True))
        expect(stored_job(fx_kit, job.id).state is JobState.SUCCEEDED)
        expect(
            any(
                isinstance(event, PageVersionReady) and event.version.id == untiled.id
                for event in fx_kit.events.published
            )
        )
        assert_expectations()

    async def test_version_that_is_not_ready_is_a_conflict(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject cutting the pyramid of a version that failed.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        failed = evolve(first, id=PageVersionId('1122334455667788'), state=VersionState.FAILED)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(failed))
        with pytest.raises(ConflictError):
            await fx_kit.service().start_tiles(fx_open_book(actor, book_id), page.id, failed.id)

    async def test_job_parameters_name_the_versions(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Verify the job stores the versions it must cut in its parameters.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        job = await fx_kit.service().start_tiles(fx_open_book(actor, book_id), page.id, first.id)
        assert job.asked(TileCut) == TileCut(version_ids=(first.id,))


class TestCollection:
    """Tests for the job that deletes the old versions."""

    async def collectable_book(self, kit: ProcessingKit) -> tuple[Actor, BookId, Page, PageVersion, PageVersion]:
        """Seed a book with a current version and an old one that nothing needs, both with files.

        :param kit: What the processing services of the test share.
        :type kit: ProcessingKit
        :returns: The actor, the book, the page, the current version and the old version.
        :rtype: tuple[Actor, BookRecord, Page, PageVersion, PageVersion]
        """
        actor, book_id, page, current = await ran_geometry(kit)
        old = evolve(
            current,
            id=PageVersionId('abcdefabcdefabcd'),
            created_at=EPOCH - timedelta(days=90),
            tiles_ready=False,
        )
        async with kit.files.assets(book_id).writable(BookKeys.version_rendition(old, Rendition.FULL_JPEG)) as target:
            target.write_bytes(IMAGE_CONTENT)
        await kit.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(old))
        return actor, book_id, page, current, old

    @pytest.mark.parametrize(STATE_ARGUMENT, [JobState.QUEUED, JobState.RUNNING])
    async def test_a_preview_of_the_book_is_cancelled_and_the_collection_is_queued(
        self, fx_kit: ProcessingKit, state: JobState, fx_open_book: BookOpener
    ) -> None:
        """Verify a collection takes the book from a preview, queued or running, instead of being refused by it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param state: Whether the preview is queued, or the board has taken it and a task of it is under way.
        :type state: JobState
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        async with previewed(fx_kit, actor, book_id, page, state) as preview:
            job = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        expect(job.kind is JobKind.COLLECT_VERSIONS)
        expect(fx_kit.board.put_jobs[-2:] == [preview, job])
        expect(stored_job(fx_kit, preview.id).state is JobState.CANCELLED)
        assert_expectations()

    async def test_old_version_nothing_needs_is_deleted_with_its_files_its_row_and_the_log_of_its_marks(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the collection deletes an old version with its directory and its row.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, current, old = await self.collectable_book(fx_kit)

        def mark_old(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Mark the old version bad.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.page_versions.update(evolve(old, mark=ResultMark.BAD))

        await fx_open_book.databases.open(book_id).change(mark_old)
        job = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        remaining = (await stage_versions(book_id, page, None, databases=fx_open_book.databases)).items
        with pytest.raises(NotFoundError):
            async with fx_kit.files.assets(book_id).readable(BookKeys.version_directory(old)):
                pass
        expect(old.id not in {version.id for version in remaining})
        expect(len(remaining) == 2)
        expect(await found_version(book_id, current.id, databases=fx_open_book.databases) is not None)
        stored = stored_job(fx_kit, job.id)
        expect((stored.state, stored.error) == (JobState.SUCCEEDED, ''))
        assert_expectations()

    async def test_run_removes_the_files_of_a_version_it_left_behind_without_a_request(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify the collection a run queues when it ends deletes a version that is no longer current at once.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page, current, old = await self.collectable_book(fx_kit)
        # The version was made a moment ago, so only the end of a run, and not its age, can clear it
        await fx_kit.databases.open(book_id).change(
            lambda repos, _book_record: repos.page_versions.update(evolve(old, created_at=EPOCH))
        )
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=(page.id,)))
        jobs = fx_kit.board.jobs(book_id, active=False)
        gone = await found_version(book_id, old.id, databases=fx_kit.databases)
        kept = await fx_kit.stored_version(book_id, current.id)
        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        with pytest.raises(NotFoundError):
            async with fx_kit.files.assets(book_id).readable(BookKeys.version_directory(old)):
                pass
        async with fx_kit.files.assets(book_id).readable(BookKeys.version_rendition(current, Rendition.FULL_JPEG)):
            pass
        collections = [job for job in jobs if job.kind is JobKind.COLLECT_VERSIONS]
        expect(all(job.state is JobState.SUCCEEDED for job in collections) and bool(collections))
        expect(gone is None)
        expect(kept.state is VersionState.READY)
        expect(record.head_version_id == current.id)
        expect(
            current.input_id is not None
            and await found_version(book_id, current.input_id, databases=fx_kit.databases) is not None
        )
        assert_expectations()

    async def test_a_preview_is_deleted_with_its_row_like_any_other_version(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an old preview loses its row and its directory, as a version of a full run does.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, old = await self.collectable_book(fx_kit)
        preview = evolve(
            old,
            id=PREVIEW_VERSION_ID,
            scale=VersionScale.PREVIEW,
            created_at=EPOCH - timedelta(days=2),
        )
        async with fx_kit.files.assets(book_id).writable(
            BookKeys.version_rendition(preview, Rendition.PREVIEW)
        ) as target:
            target.write_bytes(IMAGE_CONTENT)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(preview))
        await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        with pytest.raises(NotFoundError):
            async with fx_kit.files.assets(book_id).readable(BookKeys.version_directory(preview)):
                pass
        expect(await found_version(book_id, preview.id, databases=fx_open_book.databases) is None)
        # The version of the full run that nothing reads goes in the same collection, so the preview is no exception
        expect(await found_version(book_id, old.id, databases=fx_open_book.databases) is None)
        assert_expectations()

    async def test_a_second_request_while_one_is_active_gets_the_active_job(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a book has one collection at a time.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, _ = await self.collectable_book(fx_kit)
        first = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        second = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        assert second.id == first.id

    async def test_collection_marks_the_versions_failed_before_it_removes_their_files(
        self, fx_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch, fx_open_book: BookOpener
    ) -> None:
        """Verify a collection that cannot remove a directory leaves its version marked and its row, and fails.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param monkeypatch: Replaces the removal of directories with one that fails.
        :type monkeypatch: pytest.MonkeyPatch
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, current, old = await self.collectable_book(fx_kit)

        monkeypatch.setattr(fx_kit.files.assets(book_id), DELETE_PREFIX, AsyncMock(side_effect=OSError(READ_ONLY_DISK)))
        job = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        marked = await fx_kit.stored_version(book_id, old.id)
        stored = stored_job(fx_kit, job.id)
        expect((stored.state, stored.error) == (JobState.FAILED, VERSIONS_LEFT.format(count=1)))
        expect((marked.state, marked.data[VersionData.ERROR]) == (VersionState.FAILED, BEING_COLLECTED))
        expect((await fx_kit.stored_version(book_id, current.id)).state is VersionState.READY)
        assert_expectations()

    async def test_the_next_collection_finishes_what_a_failed_one_left(
        self, fx_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch, fx_open_book: BookOpener
    ) -> None:
        """Verify the versions a failed collection marked are chosen again and deleted with their files.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param monkeypatch: Replaces the removal of directories with one that fails, and then puts it back.
        :type monkeypatch: pytest.MonkeyPatch
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, old = await self.collectable_book(fx_kit)
        with monkeypatch.context() as broken:
            broken.setattr(fx_kit.files.assets(book_id), DELETE_PREFIX, AsyncMock(side_effect=OSError(READ_ONLY_DISK)))
            await fx_kit.service().start_collection(fx_open_book(actor, book_id))
            await fx_kit.work_queue()
        again = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        with pytest.raises(NotFoundError):
            async with fx_kit.files.assets(book_id).readable(BookKeys.version_directory(old)):
                pass
        expect(await found_version(book_id, old.id, databases=fx_open_book.databases) is None)
        expect(stored_job(fx_kit, again.id).state is JobState.SUCCEEDED)
        assert_expectations()

    @pytest.mark.parametrize(BATCH_ARG, [1, ProcessingJobs.COLLECTION_BATCH_SIZE], ids=['one-by-one', 'one-batch'])
    async def test_a_version_whose_files_stay_keeps_its_row_and_the_deletions_of_the_others_stand(
        self, fx_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch, batch_size: int, fx_open_book: BookOpener
    ) -> None:
        """Verify one version whose directory cannot be removed neither loses its row nor takes back the others.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param monkeypatch: Sets the size of a batch, and replaces the removal of directories with one that refuses one.
        :type monkeypatch: pytest.MonkeyPatch
        :param batch_size: How many versions a collection deletes before it commits.
        :type batch_size: int
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, old = await self.collectable_book(fx_kit)
        other = evolve(old, id=OTHER_VERSION_ID, created_at=EPOCH - timedelta(days=80))
        async with fx_kit.files.assets(book_id).writable(
            BookKeys.version_rendition(other, Rendition.FULL_JPEG)
        ) as target:
            target.write_bytes(IMAGE_CONTENT)

        def add_other(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Add the second old version.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.page_versions.add(other)

        await fx_open_book.databases.open(book_id).change(add_other)
        refused = BookKeys.version_directory(old)
        removing = fx_kit.files.assets(book_id).delete_prefix

        async def refuse_one(prefix: StorageKey) -> None:
            """Remove a directory, except the one of the version that must stay.

            :param prefix: Directory to remove.
            :type prefix: StorageKey
            :raises OSError: If the directory is the refused one.
            """
            if prefix == refused:
                err_msg = REFUSED_DIRECTORY
                raise OSError(err_msg)
            await removing(prefix)

        monkeypatch.setattr(ProcessingJobs, BATCH_SIZE_ATTRIBUTE, batch_size)
        monkeypatch.setattr(fx_kit.files.assets(book_id), DELETE_PREFIX, refuse_one)
        job = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()

        stayed = await fx_kit.stored_version(book_id, old.id)
        stored = stored_job(fx_kit, job.id)
        async with fx_kit.files.assets(book_id).readable(BookKeys.version_rendition(old, Rendition.FULL_JPEG)):
            pass
        expect(await found_version(book_id, other.id, databases=fx_open_book.databases) is None)
        expect((stayed.state, stayed.data[VersionData.ERROR]) == (VersionState.FAILED, BEING_COLLECTED))
        expect((stored.state, stored.error) == (JobState.FAILED, VERSIONS_LEFT.format(count=1)))
        assert_expectations()

    async def test_the_input_of_a_version_whose_files_stay_is_kept_with_its_files(
        self, fx_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch, fx_open_book: BookOpener
    ) -> None:
        """Verify an input is not deleted before the version that reads it, which stays when its files cannot go.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param monkeypatch: Replaces the removal of directories with one that refuses the reader's.
        :type monkeypatch: pytest.MonkeyPatch
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, old = await self.collectable_book(fx_kit)
        reader = evolve(old, id=OTHER_VERSION_ID, input_id=old.id)
        async with fx_kit.files.assets(book_id).writable(
            BookKeys.version_rendition(reader, Rendition.FULL_JPEG)
        ) as target:
            target.write_bytes(IMAGE_CONTENT)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(reader))
        refused = BookKeys.version_directory(reader)
        removing = fx_kit.files.assets(book_id).delete_prefix

        async def refuse_the_reader(prefix: StorageKey) -> None:
            """Remove a directory, except the one of the reader.

            :param prefix: Directory to remove.
            :type prefix: StorageKey
            :raises OSError: If the directory is the reader's.
            """
            if prefix == refused:
                err_msg = REFUSED_DIRECTORY
                raise OSError(err_msg)
            await removing(prefix)

        monkeypatch.setattr(fx_kit.files.assets(book_id), DELETE_PREFIX, refuse_the_reader)
        job = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()

        stored = await fx_kit.stored_version(book_id, reader.id)
        async with fx_kit.files.assets(book_id).readable(BookKeys.version_rendition(old, Rendition.FULL_JPEG)):
            pass
        expect(stored.input_id == old.id)
        expect(stored_job(fx_kit, job.id).error == VERSIONS_LEFT.format(count=2))
        assert_expectations()

    async def test_a_version_marked_good_or_commented_keeps_its_files_and_its_row(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a collection deletes neither the version the user judged Good nor the one with a comment.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, old = await self.collectable_book(fx_kit)
        commented = evolve(old, id=OTHER_VERSION_ID, mark=None, comment='Check the margin.')
        good = evolve(old, mark=ResultMark.GOOD)
        async with fx_kit.files.assets(book_id).writable(
            BookKeys.version_rendition(commented, Rendition.FULL_JPEG)
        ) as target:
            target.write_bytes(IMAGE_CONTENT)

        def judge(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Mark the old version good and add the commented one.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.page_versions.update(good)
            repos.page_versions.add(commented)

        await fx_open_book.databases.open(book_id).change(judge)
        await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        for kept in (good, commented):
            async with fx_kit.files.assets(book_id).readable(BookKeys.version_rendition(kept, Rendition.FULL_JPEG)):
                pass
        expect(await found_version(book_id, good.id, databases=fx_open_book.databases) is not None)
        expect(await found_version(book_id, commented.id, databases=fx_open_book.databases) is not None)
        assert_expectations()

    async def test_the_versions_of_an_old_chain_go_together(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a version that only an old version reads goes with it, so no version is left without its input.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, old = await self.collectable_book(fx_kit)
        reader = evolve(old, id=OTHER_VERSION_ID, input_id=old.id)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(reader))
        await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        expect(await found_version(book_id, old.id, databases=fx_open_book.databases) is None)
        expect(await found_version(book_id, reader.id, databases=fx_open_book.databases) is None)
        assert_expectations()

    async def test_the_report_counts_the_versions_a_collection_would_delete_and_their_bytes(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the report names the versions and the size of the files of those a collection deletes, and deletes none.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _, old = await self.collectable_book(fx_kit)
        # The run that made the book queued a collection of its own, so the report is judged by the jobs it adds
        before = fx_kit.board.jobs(book_id, active=False)
        report = await fx_kit.service().collection_report(fx_open_book(actor, book_id))
        listed = (await stage_versions(book_id, page, None, databases=fx_open_book.databases)).items
        jobs = fx_kit.board.jobs(book_id, active=False)
        async with fx_kit.files.assets(book_id).readable(BookKeys.version_rendition(old, Rendition.FULL_JPEG)):
            pass
        expect(report == CollectionReport(versions=1, size_bytes=len(IMAGE_CONTENT)))
        expect(old.id in {version.id for version in listed})
        expect({job.id for job in jobs} == {job.id for job in before})
        assert_expectations()

    async def test_the_report_of_a_book_with_nothing_to_clear_is_empty(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a book whose versions are all current or needed reports no version and no bytes.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _ = await ran_geometry(fx_kit)
        assert await fx_kit.service().collection_report(fx_open_book(actor, book_id)) == CollectionReport(
            versions=0, size_bytes=0
        )

    async def test_a_collection_cancelled_while_it_deletes_a_batch_deletes_no_other_batch(
        self, fx_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch, fx_open_book: BookOpener
    ) -> None:
        """Verify a job cancelled during a batch finishes that batch, since a task is never cut short, and stops there.

        Each of the two old versions is a batch of its own, and the cancel lands while the first is being removed, so
        the control raises when the batch is counted and the second is left with its row and its files.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param monkeypatch: Sets the size of a batch, and wraps the removal of directories with one that cancels the job.
        :type monkeypatch: pytest.MonkeyPatch
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, _, old = await self.collectable_book(fx_kit)
        other = evolve(old, id=OTHER_VERSION_ID, created_at=EPOCH - timedelta(days=80))
        async with fx_kit.files.assets(book_id).writable(
            BookKeys.version_rendition(other, Rendition.FULL_JPEG)
        ) as target:
            target.write_bytes(IMAGE_CONTENT)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_versions.add(other))
        job = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        removing = fx_kit.files.assets(book_id).delete_prefix

        async def remove_and_cancel(prefix: StorageKey) -> None:
            """Remove a directory, and cancel the collection while the batch that holds it is under way.

            :param prefix: Directory to remove.
            :type prefix: StorageKey
            """
            await removing(prefix)
            await fx_kit.board.cancel(job.id)

        monkeypatch.setattr(ProcessingJobs, BATCH_SIZE_ATTRIBUTE, 1)
        monkeypatch.setattr(fx_kit.files.assets(book_id), DELETE_PREFIX, remove_and_cancel)
        await fx_kit.work_queue()
        found = [await found_version(book_id, version.id, databases=fx_open_book.databases) for version in (old, other)]
        expect(stored_job(fx_kit, job.id).state is JobState.CANCELLED)
        expect(sum(version is None for version in found) == 1)
        assert_expectations()

    async def test_an_old_input_of_a_version_that_stays_is_kept(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a collection does not clear the input of a current version, so its files stay and it keeps its input.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, current, old = await self.collectable_book(fx_kit)
        reader = evolve(
            current, id=PageVersionId('1234123412341234'), input_id=old.id, created_at=EPOCH, stage=Stage.CLEANUP
        )

        def add_reader(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Add a version of the cleanup stage that reads the old version, and make it the current one.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.page_versions.add(reader)
            repos.page_stages.save(
                make_page_stage(page_id=reader.page_id, stage=Stage.CLEANUP, head_version_id=reader.id)
            )

        await fx_open_book.databases.open(book_id).change(add_reader)
        await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        await fx_kit.work_queue()
        stored = await fx_kit.stored_version(book_id, reader.id)
        untouched = await fx_kit.stored_version(book_id, old.id)
        async with fx_kit.files.assets(book_id).readable(BookKeys.version_rendition(old, Rendition.FULL_JPEG)):
            pass
        expect(untouched.id == old.id)
        expect(stored.input_id == old.id)
        assert_expectations()


class TestMapToScan:
    """Tests for mapping points of a version back to the scan."""

    async def test_point_of_a_cropped_and_shifted_version_returns_to_the_scan(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the chain of transforms leads a point of the last version back to the scan, whatever the steps.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, geometry = await ran_geometry(fx_kit)
        assert geometry.input_id is not None
        base = await fx_kit.stored_version(book_id, geometry.input_id)
        cropped = evolve(
            base, transform=Transform(kind=TransformKind.CROP, quad=HALF, matrix=(1, 0, -1100, 0, 1, 0, 0, 0, 1))
        )
        shifted = evolve(
            geometry, transform=Transform(kind=TransformKind.CROP, quad=HALF, matrix=(1, 0, -10, 0, 1, -20, 0, 0, 1))
        )

        def move(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Give the two versions their transforms.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.page_versions.update(cropped)
            repos.page_versions.update(shifted)

        await fx_open_book.databases.open(book_id).change(move)
        [mapped] = await fx_kit.service().map_to_scan(
            fx_open_book(actor, book_id), page.id, shifted.id, [Point(x=5, y=7)]
        )
        assert mapped == Point(x=1115, y=27)


async def fail_the_chosen_version(book_id: BookId, version: PageVersion, databases: LocatedBookDatabases) -> None:
    """Store the version as failed, as a run that made it again and failed would.

    :param book_id: Book that holds the version.
    :type book_id: BookId
    :param version: The version a user chose.
    :type version: PageVersion
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    """
    await change_versions(
        book_id, lambda versions: versions.update(evolve(version, state=VersionState.FAILED)), databases=databases
    )


async def delete_the_page_of_the_version(
    book_id: BookId, version: PageVersion, databases: LocatedBookDatabases
) -> None:
    """Delete the page the version belongs to, as a request of the user does.

    :param book_id: Book that holds the version.
    :type book_id: BookId
    :param version: The version a user chose, which goes with its page.
    :type version: PageVersion
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    """
    await databases.open(book_id).change(lambda repos, _book_record: repos.pages.delete(version.page_id))


class TestChooseVersionApplyStep:
    """Tests for the change that makes a chosen version current, which checks the version again inside it."""

    @pytest.mark.parametrize(
        ('change', 'reason'),
        [
            pytest.param(fail_the_chosen_version, 'not ready', id='version-failed-meanwhile'),
            pytest.param(delete_the_page_of_the_version, '', id='page-deleted-meanwhile'),
        ],
    )
    async def test_a_choice_whose_version_changed_before_its_turn_fails_and_changes_nothing(
        self,
        fx_kit: ProcessingKit,
        change: Callable[[BookId, PageVersion, LocatedBookDatabases], Awaitable[None]],
        reason: str,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the version is checked again when the job runs, and one that stopped being choosable fails the job.

        The job waits behind the jobs of the book, so the version may have failed, or the page may have gone, between
        the request and the turn of the job. The stage is not given the version.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param change: The change another request or job makes while the choice is queued.
        :type change: Callable[[BookId, PageVersion, LocatedBookDatabases], Awaitable[None]]
        :param reason: Text the reason of the failure says.
        :type reason: str
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, first = await ran_geometry(fx_kit)
        second = await add_second_version(fx_kit, book_id, first)
        job = await queued_choice(fx_kit, actor, book_id, page, second.id)
        await change(book_id, second, fx_kit.databases)
        await fx_kit.work_queue()
        ended = stored_job(fx_kit, job.id)
        record = await found_stage(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)
        expect(ended.state is JobState.FAILED)
        expect(bool(ended.error) and reason in ended.error)
        expect(record is None or record.head_version_id != second.id)
        assert_expectations()
