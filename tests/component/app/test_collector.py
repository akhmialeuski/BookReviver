"""Tests that what the start of the application builds stays out of the garbage collector while the application runs.

A full collection holds the interpreter lock while it walks every object it tracks, so the event loop stood for as long
as the walk over the modules, the plugins and the container took. The application freezes what its start built, so a
collection never walks it, and hands it back when it stops.
"""

import gc
from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.app.main import create_app
from tests.harness.builders.processing import InProcessExecutorProvider

if TYPE_CHECKING:
    from dishka import AsyncContainer

    from bookreviver.app.settings import Settings
    from tests.harness.adapters.database import SharedDatabaseProvider

pytestmark = pytest.mark.anyio


class TestCollector:
    """Tests that the start freezes what it built and that the shutdown hands it back."""

    async def test_the_container_is_not_walked_while_the_application_runs(self, fx_container: AsyncContainer) -> None:
        """Verify the container the start built is out of the objects a collection walks.

        :param fx_container: The container of the running application.
        :type fx_container: AsyncContainer
        """
        assert not any(tracked is fx_container for tracked in gc.get_objects())

    async def test_the_shutdown_hands_the_frozen_objects_back(
        self, fx_settings: Settings, fx_shared_database: SharedDatabaseProvider
    ) -> None:
        """Verify the objects frozen at the start are tracked again once the application stops.

        :param fx_settings: Settings with a fresh data directory.
        :type fx_settings: Settings
        :param fx_shared_database: The catalogue and the books of the test, which the application is given.
        :type fx_shared_database: SharedDatabaseProvider
        """
        app = create_app(fx_settings, [fx_shared_database, InProcessExecutorProvider()])
        async with app.router.lifespan_context(app):
            expect(gc.get_freeze_count() > 0)

        expect(gc.get_freeze_count() == 0)
        expect(any(tracked is app for tracked in gc.get_objects()))
        assert_expectations()
