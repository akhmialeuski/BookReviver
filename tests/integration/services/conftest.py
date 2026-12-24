"""Fixtures of the service tests: the local stores over a temporary directory, on top of the shared database."""

from contextlib import ExitStack
from typing import TYPE_CHECKING

import pytest

from bookreviver.core.book import Book
from bookreviver.domain.accounts import Actor
from bookreviver.domain.jobs import JobEnd, JobKind, JobState
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.despeckle import Despeckle
from bookreviver.plugins.cleanup.eraser import Eraser
from bookreviver.plugins.cleanup.thickness import Thickness
from bookreviver.plugins.geometry.crop import Crop
from bookreviver.plugins.geometry.deskew import Deskew
from bookreviver.plugins.geometry.dewarp import Dewarp
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.perspective import Perspective
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.plugins.split.split_auto import SplitAuto
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.plugins.split.split_spread import SplitSpread
from bookreviver.services.pagination import PaginationService
from tests.harness.adapters.imaging import WriterSpies
from tests.harness.adapters.manual_board import ManualJobBoard
from tests.harness.adapters.page_stage_writes import PageStageWrites
from tests.harness.adapters.page_writes import PageWrites
from tests.harness.builders.domain import new_account_id
from tests.harness.builders.page_services import make_page_service
from tests.harness.builders.processing import CV_DEFAULTS, ProcessingKit
from tests.harness.fakes.processors import (
    CleanupProcessor,
    FakeProcessor,
    FirstProcessor,
    MeasuringProcessor,
    SecondProcessor,
    ThirdProcessor,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.ids import BookDirectoryName, BookId
    from bookreviver.domain.jobs import Job
    from bookreviver.ports.runtime import JobControl
    from bookreviver.ports.tracing import Tracer
    from bookreviver.services.pages import PageService
    from tests.harness.adapters.recording_events import RecordingEventBus
    from tests.harness.adapters.tracers import SpanFile
    from tests.harness.builders.domain import BookOpener


@pytest.fixture
def fx_page_stage_writes(monkeypatch: pytest.MonkeyPatch) -> PageStageWrites:
    """Build the record of the writes of the page stage repository, which a test starts after it has seeded.

    :param monkeypatch: Fixture that undoes the patch of the repository after the test.
    :type monkeypatch: pytest.MonkeyPatch
    :returns: Record that holds nothing until ``start`` is called.
    :rtype: PageStageWrites
    """
    return PageStageWrites(monkeypatch)


@pytest.fixture
def fx_page_writes(monkeypatch: pytest.MonkeyPatch) -> PageWrites:
    """Build the record of the pages the page repository writes, which a test starts after it has seeded.

    :param monkeypatch: Fixture that undoes the patch of the repository after the test.
    :type monkeypatch: pytest.MonkeyPatch
    :returns: Record that holds nothing until ``start`` is called.
    :rtype: PageWrites
    """
    return PageWrites(monkeypatch)


@pytest.fixture
def fx_writers() -> Iterator[WriterSpies]:
    """Build the libvips writers a test makes fail or act, whose patches end with the test.

    :returns: The builder of the writers.
    :rtype: Iterator[WriterSpies]
    """
    with ExitStack() as patches:
        yield WriterSpies(patches)


@pytest.fixture
def fx_board(fx_events: RecordingEventBus) -> ManualJobBoard:
    """Build a job board that records what is put on it and runs it when a test says so.

    A ``prepare-pages`` job runs through the page service, as the application runs it, and a job of any other kind
    ends at once, since the page tests look at the queueing of those and not at their work.

    :param fx_events: Recording event bus.
    :type fx_events: RecordingEventBus
    :returns: Board the page service puts its jobs on.
    :rtype: ManualJobBoard
    """

    async def run(dir_name: BookDirectoryName, job: Job, control: JobControl) -> JobEnd:
        """Run a job the way the application would, over a page service of its own.

        :param dir_name: Name of the directory of the book whose queue the job was taken from.
        :type dir_name: BookDirectoryName
        :param job: The job the board took from its queue.
        :type job: Job
        :param control: What the job reports through.
        :type control: JobControl
        :returns: How the job ended.
        :rtype: JobEnd
        """
        if job.kind is not JobKind.PREPARE_PAGES:
            return JobEnd(state=JobState.SUCCEEDED)
        service = make_page_service((fx_events, board))
        return await service.prepare_images(Book(dir_name), job, control)

    board = ManualJobBoard(runner=run)
    return board


@pytest.fixture
def fx_runtime(fx_events: RecordingEventBus, fx_board: ManualJobBoard) -> tuple[RecordingEventBus, ManualJobBoard]:
    """Gather what a page service reports through: the recording bus and the job board.

    :param fx_events: Recording event bus.
    :type fx_events: RecordingEventBus
    :param fx_board: Board that records its jobs.
    :type fx_board: ManualJobBoard
    :returns: The publisher and the board, as ``make_page_service`` takes them.
    :rtype: tuple[RecordingEventBus, ManualJobBoard]
    """
    return fx_events, fx_board


@pytest.fixture
def fx_service(fx_runtime: tuple[RecordingEventBus, ManualJobBoard]) -> Callable[[], PageService]:
    """Return a function building the page service for one request or job.

    :param fx_runtime: The recording bus and the job board the service reports through.
    :type fx_runtime: tuple[RecordingEventBus, ManualJobBoard]
    :returns: Function building a service.
    :rtype: Callable[[], PageService]
    """
    return lambda: make_page_service(fx_runtime)


@pytest.fixture
def fx_pagination() -> Callable[[], PaginationService]:
    """Return a function building the pagination service for one request.

    :returns: Function building a service.
    :rtype: Callable[[], PaginationService]
    """
    return PaginationService


def cv_kit(database: SqlDatabase, opener: BookOpener, tracer: Tracer | None = None) -> ProcessingKit:
    """Build the processing kit with the real OpenCV plugins.

    :param database: Database of the test.
    :type database: SqlDatabase
    :param opener: Opens the books of the test with their databases.
    :type opener: BookOpener
    :param tracer: Tracer of the runs of the kit, or None for the null tracer.
    :type tracer: Tracer | None
    :returns: The kit whose catalogue has ``split.none``, ``split.spread``, ``split.auto``, the six geometry
              processors, Layout, four cleanup processors and the Background paper step.
    :rtype: ProcessingKit
    """
    return ProcessingKit(
        database,
        opener,
        processors=[
            SplitNone(),
            SplitSpread(),
            SplitAuto(),
            Perspective(),
            Deskew(),
            Dewarp(),
            Crop(),
            TextSize(),
            Normalize(),
            Layout(),
            Binarize(),
            Despeckle(),
            Thickness(),
            Eraser(),
            Paper(),
        ],
        defaults=CV_DEFAULTS,
        tracer=tracer,
    )


@pytest.fixture
def fx_cv_kit(fx_database: SqlDatabase, fx_open_book: BookOpener) -> ProcessingKit:
    """Build the processing kit with the real OpenCV plugins.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The kit of ``cv_kit``, whose runs are not timed.
    :rtype: ProcessingKit
    """
    return cv_kit(fx_database, fx_open_book)


@pytest.fixture
def fx_traced_cv_kit(fx_database: SqlDatabase, fx_open_book: BookOpener, fx_span_file: SpanFile) -> ProcessingKit:
    """Build the processing kit with the real OpenCV plugins, whose runs the OpenTelemetry tracer of the test times.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :param fx_span_file: The tracer of the test with the file of its spans.
    :type fx_span_file: SpanFile
    :returns: The kit of ``cv_kit``, whose runs write their spans into the file of the test.
    :rtype: ProcessingKit
    """
    return cv_kit(fx_database, fx_open_book, tracer=fx_span_file.tracer)


@pytest.fixture
def fx_ordered_kit(
    fx_database: SqlDatabase,
    fx_open_book: BookOpener,
) -> ProcessingKit:
    """Build the processing kit over processors that declare a place.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The kit whose catalogue holds the test processors and the processors that ask for a place.
    :rtype: ProcessingKit
    """
    processors = [
        SplitNone(),
        FakeProcessor(),
        CleanupProcessor(),
        FirstProcessor(),
        SecondProcessor(),
        ThirdProcessor(),
    ]
    return ProcessingKit(fx_database, fx_open_book, processors=processors)


@pytest.fixture
def fx_measuring_kit(
    fx_database: SqlDatabase,
    fx_open_book: BookOpener,
) -> ProcessingKit:
    """Build the processing kit over a processor that finds an angle on each page.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The kit whose catalogue holds the test processors and ``geometry.measuring``.
    :rtype: ProcessingKit
    """
    return ProcessingKit(
        fx_database,
        fx_open_book,
        processors=[SplitNone(), FakeProcessor(), CleanupProcessor(), MeasuringProcessor()],
    )


@pytest.fixture
def fx_events(fx_book_parts: RecordingEventBus) -> RecordingEventBus:
    """Return the recording event bus of the test, which records every event of every book.

    :param fx_book_parts: The bus registered for the test.
    :type fx_book_parts: RecordingEventBus
    :returns: The bus every service, job and book database of the test publishes to.
    :rtype: RecordingEventBus
    """
    return fx_book_parts


@pytest.fixture
def fx_owner() -> Actor:
    """Build the account that owns the book.

    :returns: Actor with a fresh account identifier.
    :rtype: Actor
    """
    return Actor(account_id=new_account_id())


@pytest.fixture
def fx_open_own_book(fx_owner: Actor, fx_open_book: BookOpener) -> Callable[[BookId], Book]:
    """Return a function opening a book of the acting account with its database.

    :param fx_owner: Account the books belong to.
    :type fx_owner: Actor
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: Function taking the identifier of the book.
    :rtype: Callable[[BookId], Book]
    """
    return lambda book_id: fx_open_book(fx_owner, book_id)
