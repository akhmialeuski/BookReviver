"""Tests for the rules of JobService, over a book whose job queue and source store are autospec mocks of their ports.

The queue answers with fixed jobs, so these tests check the window a list gives and when a cancel removes the upload of
an import. A job that runs and is cancelled under way, and a finished job the board refuses to cancel, are scenarios of
the board and stay in ``tests/integration/services/test_jobs.py``.
"""

from datetime import timedelta

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.jobs import JobKind, JobState
from bookreviver.domain.slices import SliceRequest
from bookreviver.services.jobs import JobService
from tests.harness.builders.book_mocks import MockedBook
from tests.harness.builders.domain import EPOCH, make_job

pytestmark = pytest.mark.anyio

ACTIVE_ARGUMENT: str = 'active'
KIND_ARGUMENT: str = 'kind'
# The jobs of the book, newest first, of which the queue holds the first three as active
JOBS = tuple(make_job(minutes=minutes) for minutes in range(5, 0, -1))
ACTIVE_JOBS: int = 3
# A window past the first job, which holds the next two
WINDOW: SliceRequest = SliceRequest(offset=1, limit=2)
# When a job that began was started
STARTED_AT = EPOCH + timedelta(minutes=10)


def _queue_holding() -> MockedBook:
    """Build a book whose queue holds the five jobs, the first three of them active.

    :returns: The mocked book.
    :rtype: MockedBook
    """
    mocked = MockedBook()
    mocked.jobs.jobs.return_value = list(JOBS)
    mocked.jobs.active.return_value = list(JOBS[:ACTIVE_JOBS])
    return mocked


class TestList:
    """Tests for JobService.list_for_book()."""

    @pytest.mark.parametrize(
        (ACTIVE_ARGUMENT, 'held'), [(False, len(JOBS)), (True, ACTIVE_JOBS)], ids=['every-job', 'active-jobs']
    )
    async def test_the_window_counts_every_job_the_filter_matches(self, *, active: bool, held: int) -> None:
        """Verify the window holds the jobs after its offset, and the total counts every job of the filter.

        :param active: Whether only the queued and running jobs are listed.
        :type active: bool
        :param held: How many jobs the filter matches.
        :type held: int
        """
        listed = await JobService().list_for_book(_queue_holding().book, WINDOW, active=active)

        expect(listed.items == list(JOBS[WINDOW.offset : WINDOW.offset + WINDOW.limit]))
        expect(listed.total == held)
        assert_expectations()


class TestCancel:
    """Tests for JobService.cancel()."""

    async def test_an_import_cancelled_before_it_began_loses_its_upload(self) -> None:
        """Verify the upload of an import that never ran is removed, since no run of it will remove it."""
        mocked = _queue_holding()
        cancelled = make_job(kind=JobKind.IMPORT_SOURCE, state=JobState.CANCELLED)
        mocked.jobs.cancel.return_value = cancelled

        answer = await JobService().cancel(mocked.book, cancelled.id)

        expect(answer == cancelled)
        expect(mocked.sources.discard.await_args_list == [((cancelled.id,),)])
        assert_expectations()

    @pytest.mark.parametrize(KIND_ARGUMENT, [JobKind.IMPORT_SOURCE, JobKind.RUN_STAGE], ids=str)
    async def test_a_job_that_began_or_has_no_upload_keeps_the_store_as_it_is(self, kind: JobKind) -> None:
        """Verify a started import, which removes its own upload when its run ends, and any other job discard nothing.

        :param kind: The kind of the cancelled job, which began unless it is another kind than an import.
        :type kind: JobKind
        """
        mocked = _queue_holding()
        job = make_job(kind=kind, state=JobState.CANCELLED)
        began = kind is JobKind.IMPORT_SOURCE
        mocked.jobs.cancel.return_value = evolve(job, started_at=STARTED_AT) if began else job

        await JobService().cancel(mocked.book, job.id)

        assert not mocked.sources.discard.called
