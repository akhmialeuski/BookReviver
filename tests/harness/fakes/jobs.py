"""The adapters a job test shares, and the providers that put them in place of the application's own.

``JobFakes`` holds the recording event bus, a scripted runner and the manual job board of one test. The bus and the
board are the application's own adapters prepared for tests, which live in ``tests/harness/adapters``, and the runner is
the one test double of the bundle.
"""

from typing import TYPE_CHECKING

from attrs import Factory, field, frozen
from dishka import Provider, Scope, provide

from bookreviver.adapters.events.broadcast import EventChannels
from bookreviver.adapters.jobs.board import InMemoryJobBoard
from bookreviver.ports.runtime import BookJobs
from tests.harness.adapters.manual_board import ManualJobBoard
from tests.harness.adapters.recording_events import RecordingEventBus
from tests.harness.concurrency.scripted_runner import ScriptedRunner

if TYPE_CHECKING:
    from bookreviver.adapters.jobs.board import JobRunner


@frozen(kw_only=True)
class JobFakes:
    """The event bus, the scripted runner and the job board a job test shares with the services and the application.

    The database is not part of the bundle, since the application of an API test runs on the database of the test,
    which a test reaches through ``fx_database`` and ``fx_catalogue``.

    :ivar events: The recording event bus of the test, which serves the publishers and the subscribers of every book.
    :ivar scripted: Scripted runner a test can hold or make fail, which the board runs its jobs with unless ``runner``
                    is given.
    :ivar runner: What the board runs its jobs with instead of the scripted runner, or None.
    :ivar board: Board that records the jobs put on it and runs them when a test calls ``run_queued``.
    """

    events: RecordingEventBus = field(factory=RecordingEventBus.current)
    scripted: ScriptedRunner = field(factory=ScriptedRunner)
    runner: JobRunner | None = None
    board: ManualJobBoard = field(
        init=False,
        default=Factory(
            lambda self: ManualJobBoard(runner=self.runner or self.scripted),
            takes_self=True,
        ),
    )

    def __attrs_post_init__(self) -> None:
        """Register the board as the way a book opens its job queue, replacing the one the suite registered."""
        BookJobs.register(self.board.open)


class BoardProvider(Provider):
    """Replaces the application's job board with a given one, such as a board that runs a job only when told to."""

    scope = Scope.APP

    def __init__(self, board: InMemoryJobBoard) -> None:
        """Provide ``board`` in place of the application's own.

        :param board: Board the application puts its jobs on and reads them from.
        :type board: InMemoryJobBoard
        """
        super().__init__()
        self._board = board

    @provide(override=True)
    def job_board(self) -> InMemoryJobBoard:
        """Return the given board as the board of the application, whose queues ``prepare_start`` registers.

        :returns: The board given to the constructor, so the application sees the jobs a test puts on it.
        :rtype: InMemoryJobBoard
        """
        return self._board


class JobFakesProvider(Provider):
    """Replaces the application's event channels with the recording bus of the given adapters."""

    scope = Scope.APP

    def __init__(self, fakes: JobFakes) -> None:
        """Provide ``fakes`` in place of the application's own adapters.

        :param fakes: Adapters of the test.
        :type fakes: JobFakes
        """
        super().__init__()
        self._fakes = fakes

    @provide(override=True)
    def event_channels(self) -> EventChannels:
        """Return the recording bus as the event channels of the application, whose channels ``prepare_start`` registers.

        :returns: The recording event bus of the adapters.
        :rtype: EventChannels
        """
        return self._fakes.events
