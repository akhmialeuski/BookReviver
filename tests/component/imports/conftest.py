"""Fixtures of the import API tests: the application runs on the job fakes' event bus.

The stores, the imaging adapters and the job board are the application's own, so a test uploads real files and the
import runs to the end in the background, as it does for a user.
"""

from typing import TYPE_CHECKING

import pytest

from tests.harness.builders.domain import make_record
from tests.harness.builders.seeding import store_book
from tests.harness.fakes.jobs import JobFakes, JobFakesProvider
from tests.harness.http.import_watch import ImportWatch, JobEndBus

if TYPE_CHECKING:
    from collections.abc import Sequence

    import httpx
    from dishka import Provider

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory
    from tests.harness.adapters.recording_events import RecordingEventBus


@pytest.fixture
def fx_events() -> JobEndBus:
    """Build the event bus of the application, which tells a test when a job has ended.

    :returns: A bus with nothing published.
    :rtype: JobEndBus
    """
    return JobEndBus()


@pytest.fixture
def fx_fakes(fx_events: JobEndBus, fx_book_parts: RecordingEventBus) -> JobFakes:
    """Build the adapters the application runs on.

    :param fx_events: Event bus of the application.
    :type fx_events: JobEndBus
    :param fx_book_parts: The bus and the job board registered as the parts of the books, which the board of the bundle
                          is registered over.
    :type fx_book_parts: RecordingEventBus
    :returns: The bundle, with nothing published.
    :rtype: JobFakes
    """
    del fx_book_parts
    return JobFakes(events=fx_events)


@pytest.fixture
def fx_extra_providers(fx_fakes: JobFakes) -> Sequence[Provider]:
    """Replace the application's event bus with ``fx_fakes``, and keep its job board.

    :param fx_fakes: Adapters of the test.
    :type fx_fakes: JobFakes
    :returns: One provider that supplies the fakes.
    :rtype: Sequence[Provider]
    """
    return (JobFakesProvider(fx_fakes),)


@pytest.fixture
async def fx_book(
    fx_catalogue: CatalogueDatabaseFactory, fx_actor: Actor, fx_databases: BookDatabasesFactory
) -> BookId:
    """Store a book of the signed-in account with no sources.

    :param fx_catalogue: Function opening a new catalogue database over the database of the test.
    :type fx_catalogue: CatalogueDatabaseFactory
    :param fx_actor: The signed-in account.
    :type fx_actor: Actor
    :param fx_databases: Function opening a new opener of the databases of the books of the test.
    :type fx_databases: BookDatabasesFactory
    :returns: The stored book.
    :rtype: BookId
    """
    book_id = await store_book(fx_catalogue(), make_record(), owner=fx_actor.account_id, databases=fx_databases())
    return book_id


@pytest.fixture
def fx_import(fx_client: httpx.AsyncClient, fx_events: JobEndBus) -> ImportWatch:
    """Return the reader of the imports the application runs, which a test waits on until they have ended.

    :param fx_client: Client of the signed-in account.
    :type fx_client: httpx.AsyncClient
    :param fx_events: Event bus of the application.
    :type fx_events: JobEndBus
    :returns: The reader of the jobs and of the report of the imports.
    :rtype: ImportWatch
    """
    return ImportWatch(fx_client, fx_events)
