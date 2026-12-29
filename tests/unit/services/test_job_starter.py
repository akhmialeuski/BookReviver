"""Tests for the rules of JobStarter, over a book whose job queue is an autospec mock of its port.

The queue answers ``put`` with the job it was given and ``active`` with a fixed list, so these tests check which jobs
the starter puts, with which arguments, and which it cancels. Running the queue, its order and the cancel of a running
preview are scenarios of the queue and stay in ``tests/integration/services/test_job_starter.py``.
"""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import Mock, call, patch

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import JobFinishedError, NotFoundError
from bookreviver.domain.ids import PageVersionId
from bookreviver.domain.jobs import JobKind, JobState, StageRun, TileCut, VersionCollection
from bookreviver.domain.stages import Stage
from bookreviver.services.job_starter import JobStarter, ProcessingConfig
from tests.harness.builders.book_mocks import MockedBook
from tests.harness.builders.domain import make_job

if TYPE_CHECKING:
    from collections.abc import Sequence
    from unittest.mock import _Call

    from bookreviver.domain.jobs import Job

pytestmark = pytest.mark.anyio

RETENTION: timedelta = timedelta(hours=1)
# The clock of the starter, which a test fixes at ``MOMENT``
CLOCK: str = 'bookreviver.services.job_starter.datetime'
MOMENT: datetime = datetime(2026, 1, 1, tzinfo=UTC)
# The kinds that cancel the previews of the book, as CLAUDE.md names them: a run, a measure of the book, a clear of a
# step, the choice of a version and a new preview
REPLACING: list[JobKind] = [
    JobKind.RUN_STAGE,
    JobKind.MEASURE_BOOK,
    JobKind.CLEAR_STEP,
    JobKind.CHOOSE_VERSION,
    JobKind.PREVIEW_STEP,
]
LONG_SIDE_PX: int = 1200
VERSION: PageVersionId = PageVersionId('a1b2c3d4')
RUN: StageRun = StageRun(stage=Stage.GEOMETRY)
# The read of the queue the starter makes before it changes anything
ACTIVE: str = 'active'
# The message of a job that left the queue before the starter could cancel it
NO_SUCH_JOB: str = 'The job is not held.'


def _starter() -> JobStarter:
    """Build the starter over a retention of one hour.

    :returns: The starter under test.
    :rtype: JobStarter
    """
    return JobStarter(config=ProcessingConfig(preview_retention=RETENTION, preview_long_side_px=LONG_SIDE_PX))


def _put(job: Job, *, next_up: bool = False) -> Job:
    """Answer a put with the job as the queue holds it, which is the job given.

    :param job: The job put.
    :type job: Job
    :param next_up: Whether the job goes ahead of the queued jobs, which the answer does not change.
    :type next_up: bool
    :returns: The same job.
    :rtype: Job
    """
    del next_up
    return job


def _changes(mocked: MockedBook) -> list[_Call]:
    """List what the starter asked the queue to change, in order, leaving out its reads of the active jobs.

    :param mocked: The book the starter worked on.
    :type mocked: MockedBook
    :returns: The puts and the cancels, in the order they were made.
    :rtype: list[_Call]
    """
    return [made for made in mocked.jobs.method_calls if made[0] != ACTIVE]


def _queue_holding(active: Sequence[Job]) -> MockedBook:
    """Build a book whose queue holds the given active jobs and puts every job it is given.

    :param active: The queued and running jobs of the book, newest first.
    :type active: Sequence[Job]
    :returns: The mocked book.
    :rtype: MockedBook
    """
    mocked = MockedBook()
    mocked.jobs.active.return_value = list(active)
    mocked.jobs.put.side_effect = _put
    return mocked


class TestEnqueue:
    """Tests for JobStarter.enqueue()."""

    @pytest.mark.parametrize('kind', REPLACING, ids=str)
    async def test_a_kind_that_replaces_previews_cancels_every_active_preview(self, kind: JobKind) -> None:
        """Verify the queued and the running preview are cancelled, and the other jobs of the book are left alone.

        :param kind: A kind of job that replaces the previews of the book.
        :type kind: JobKind
        """
        queued = make_job(kind=JobKind.PREVIEW_STEP)
        running = make_job(kind=JobKind.PREVIEW_STEP, state=JobState.RUNNING)
        mocked = _queue_holding([queued, make_job(kind=JobKind.CUT_TILES), running])

        job = await _starter().enqueue(mocked.book, kind)

        assert _changes(mocked) == [call.put(job, next_up=False), call.cancel(queued.id), call.cancel(running.id)]

    @pytest.mark.parametrize('kind', [kind for kind in JobKind if kind not in REPLACING], ids=str)
    async def test_any_other_kind_cancels_no_preview(self, kind: JobKind) -> None:
        """Verify a job of a kind that replaces no preview, put through ``enqueue``, waits its turn behind a preview.

        :param kind: A kind of job that leaves the previews of the book alone.
        :type kind: JobKind
        """
        mocked = _queue_holding([make_job(kind=JobKind.PREVIEW_STEP)])

        await _starter().enqueue(mocked.book, kind)

        assert not mocked.jobs.cancel.called

    async def test_the_job_is_queued_with_its_work_and_its_place(self) -> None:
        """Verify the job put is a new queued job of the kind and the work asked for, next up when asked to be."""
        mocked = _queue_holding([])

        job = await _starter().enqueue(mocked.book, JobKind.RUN_STAGE, RUN, next_up=True)

        mocked.jobs.put.assert_called_once_with(job, next_up=True)
        assert (job.kind, job.work, job.state) == (JobKind.RUN_STAGE, RUN, JobState.QUEUED)

    @pytest.mark.parametrize('error', [JobFinishedError(), NotFoundError(NO_SUCH_JOB)], ids=['ended', 'gone'])
    async def test_a_preview_that_ended_meanwhile_is_passed_over(self, error: Exception) -> None:
        """Verify a preview that ended or left the queue before its cancel stops neither the request nor the next cancel.

        :param error: What the queue answers the cancel of the first preview with.
        :type error: Exception
        """
        first, second = make_job(kind=JobKind.PREVIEW_STEP), make_job(kind=JobKind.PREVIEW_STEP)
        mocked = _queue_holding([first, second])
        mocked.jobs.cancel.side_effect = [error, second]

        await _starter().enqueue(mocked.book, JobKind.RUN_STAGE, RUN)

        assert mocked.jobs.cancel.await_args_list == [call(first.id), call(second.id)]


class TestCollections:
    """Tests for JobStarter.collection(), queue_collection() and enqueue_collection()."""

    @patch(CLOCK, autospec=True)
    def test_a_collection_deletes_the_previews_older_than_the_retention(self, clock: Mock) -> None:
        """Verify the moment of the collection is the retention before now.

        :param clock: The clock of the starter, which answers ``MOMENT``.
        :type clock: Mock
        """
        clock.now.return_value = MOMENT

        collection = _starter().collection()

        assert collection.previews_older_than == MOMENT - RETENTION

    def test_a_book_without_a_queued_collection_gets_a_new_one(self) -> None:
        """Verify a collection is put behind the jobs of the book when none is queued, whatever else is."""
        mocked = _queue_holding([make_job(kind=JobKind.RUN_STAGE)])

        job = _starter().queue_collection(mocked.book)

        mocked.jobs.put.assert_called_once_with(job)
        expect(job.kind is JobKind.COLLECT_VERSIONS)
        expect(isinstance(job.work, VersionCollection))
        assert_expectations()

    def test_a_queued_collection_is_the_answer_to_another(self) -> None:
        """Verify a second collection is not put while one is queued, and the queued one is returned."""
        queued = make_job(kind=JobKind.COLLECT_VERSIONS)
        mocked = _queue_holding([make_job(kind=JobKind.RUN_STAGE), queued])

        job = _starter().queue_collection(mocked.book)

        expect(job == queued)
        expect(not mocked.jobs.put.called)
        assert_expectations()

    def test_a_running_collection_gets_a_new_one_behind_it(self) -> None:
        """Verify a collection that runs has chosen what it deletes, so a new one is put."""
        mocked = _queue_holding([make_job(kind=JobKind.COLLECT_VERSIONS, state=JobState.RUNNING)])

        job = _starter().queue_collection(mocked.book)

        mocked.jobs.put.assert_called_once_with(job)
        assert job.kind is JobKind.COLLECT_VERSIONS

    async def test_a_collection_the_user_asks_for_cancels_the_previews(self) -> None:
        """Verify the collection the user asks for gives up the previews of the book once it is put."""
        preview = make_job(kind=JobKind.PREVIEW_STEP)
        mocked = _queue_holding([preview])

        job = await _starter().enqueue_collection(mocked.book)

        assert _changes(mocked) == [call.put(job), call.cancel(preview.id)]

    async def test_a_collection_the_user_asks_for_while_one_is_queued_still_cancels_the_previews(self) -> None:
        """Verify the queued collection is the answer, and the previews of the book are given up all the same."""
        preview, queued = make_job(kind=JobKind.PREVIEW_STEP), make_job(kind=JobKind.COLLECT_VERSIONS)
        mocked = _queue_holding([preview, queued])

        job = await _starter().enqueue_collection(mocked.book)

        expect(job == queued)
        expect(_changes(mocked) == [call.cancel(preview.id)])
        assert_expectations()


class TestTiles:
    """Tests for JobStarter.enqueue_tiles()."""

    async def test_no_version_puts_nothing(self) -> None:
        """Verify there is nothing to put when no version needs its pyramid."""
        mocked = _queue_holding([])

        job = await _starter().enqueue_tiles(mocked.book, [])

        expect(job is None)
        expect(not mocked.jobs.put.called)
        assert_expectations()

    async def test_the_cutting_is_put_next_up_with_its_versions(self) -> None:
        """Verify the cutting follows the job that made its versions, so it goes ahead of the queued jobs."""
        mocked = _queue_holding([make_job(kind=JobKind.PREVIEW_STEP)])

        job = await _starter().enqueue_tiles(mocked.book, [VERSION])

        mocked.jobs.put.assert_called_once_with(job, next_up=True)
        assert job is not None
        expect(job.asked(TileCut) == TileCut(version_ids=(VERSION,)))
        expect(not mocked.jobs.cancel.called)
        assert_expectations()
