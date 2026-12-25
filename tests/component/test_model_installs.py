"""Tests for the models a step chooses: the list of the models of a processor, and the job that installs one."""

from typing import TYPE_CHECKING, override

import pytest
from delayed_assert import assert_expectations, expect
from dishka import provide
from fastapi import status
from pydantic import TypeAdapter

from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.processing import ModelChoiceSchema
from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.jobs import JobKind, JobState
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import ModelState
from bookreviver.plugins.pages.blank import BlankPage
from bookreviver.plugins.split.split_none import SplitNone
from tests.harness.builders.processing import ProcessingFakesProvider
from tests.harness.fakes.processing import FakeCatalogue
from tests.harness.fakes.processors import (
    CHOOSING_KEY,
    KEYED_MODEL,
    KEYED_PROVIDER,
    MISSING_MODEL,
    MODEL_PARAMETER,
    READY_MODEL,
    ChoosingProcessor,
    CleanupProcessor,
    FakeProcessor,
)
from tests.harness.http.processing import recipes_of, scanned_book

if TYPE_CHECKING:
    from collections.abc import Sequence

    import httpx
    from dishka import Provider

    from bookreviver.domain.accounts import Actor
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory
    from tests.harness.adapters.storage import SharedBookDirectories
    from tests.harness.concurrency.board_idle import JobsIdle
    from tests.harness.http.processing import Book

pytestmark = pytest.mark.anyio

PROCESSORS_PATH: str = '/api/v1/processors'
PROVIDER_KEYS_PATH: str = '/api/v1/account/provider-keys'
PROVIDER_KEY: str = 'sk-ant-a-key-of-a-test'
# A model no processor has, and the fields of a step a recipe is saved with
UNKNOWN_MODEL: str = 'no-such-model'
STEP_FIELDS: set[str] = {'processor_key', 'params', 'enabled', 'step_id'}
MODELS: TypeAdapter[list[ModelChoiceSchema]] = TypeAdapter(list[ModelChoiceSchema])


class ChoosingProvider(ProcessingFakesProvider):
    """Offers, beside the fakes of the tests, one processor of the geometry whose step chooses its model."""

    def __init__(self, chooser: ChoosingProcessor) -> None:
        """Keep the chooser, which the tests read the installed models of.

        :param chooser: The processor whose step chooses its model.
        :type chooser: ChoosingProcessor
        """
        super().__init__()
        self._chooser = chooser

    @override
    @provide(override=True)
    def processor_catalog(self) -> ProcessorCatalog:
        """Offer the fakes of the tests and the chooser.

        :returns: The catalogue of the tests.
        :rtype: ProcessorCatalog
        """
        return FakeCatalogue([SplitNone(), BlankPage(), FakeProcessor(), CleanupProcessor(), self._chooser])


@pytest.fixture
def fx_chooser() -> ChoosingProcessor:
    """Build the processor whose step chooses its model.

    :returns: The processor.
    :rtype: ChoosingProcessor
    """
    return ChoosingProcessor()


@pytest.fixture
def fx_extra_providers(fx_chooser: ChoosingProcessor) -> Sequence[Provider]:
    """Replace the catalogue of processors with the fakes of the tests and the chooser.

    :param fx_chooser: The processor whose step chooses its model.
    :type fx_chooser: ChoosingProcessor
    :returns: The provider of the catalogue.
    :rtype: Sequence[Provider]
    """
    return [ChoosingProvider(fx_chooser)]


@pytest.fixture
async def fx_book(
    fx_catalogue: CatalogueDatabaseFactory,
    fx_directories: SharedBookDirectories,
    fx_actor: Actor,
    fx_databases: BookDatabasesFactory,
) -> Book:
    """Commit a book of one page and store the full image of its scan.

    :param fx_catalogue: Function opening a new catalogue database over the database of the test.
    :type fx_catalogue: CatalogueDatabaseFactory
    :param fx_directories: Opens the source store and the asset store of a book of the test.
    :type fx_directories: SharedBookDirectories
    :param fx_actor: The signed-in account.
    :type fx_actor: Actor
    :param fx_databases: Function opening a new opener of the databases of the books of the test.
    :type fx_databases: BookDatabasesFactory
    :returns: The stored book.
    :rtype: Book
    """
    return await scanned_book(
        catalogue=fx_catalogue, directories=fx_directories, actor=fx_actor, databases=fx_databases
    )


async def choosing_step(client: httpx.AsyncClient, book: Book) -> str:
    """Give the first step of the geometry of the text pages the type of the chooser.

    :param client: Client of the signed-in account.
    :type client: httpx.AsyncClient
    :param book: Book of the signed-in account.
    :type book: Book
    :returns: The identifier of the step.
    :rtype: str
    """
    step_id = str((await recipes_of(client, book, 'geometry'))[RecipeKind.TEXT].steps[0].step_id)
    response = await client.put(f'{book.path}/steps/{step_id}/type', json={'processor_key': CHOOSING_KEY})
    assert response.status_code == status.HTTP_200_OK
    return step_id


class TestModels:
    """Tests for ``GET /processors/{key}/models``."""

    async def test_the_models_of_a_processor_are_listed_with_their_state(self, fx_client: httpx.AsyncClient) -> None:
        """Verify each model is listed with whether it is ready, and only a missing one can be installed.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        """
        response = await fx_client.get(f'{PROCESSORS_PATH}/{CHOOSING_KEY}/models')

        models = {model.name: model for model in MODELS.validate_json(response.content)}
        expect(response.status_code == status.HTTP_200_OK)
        expect((models[READY_MODEL].state, models[READY_MODEL].installable) == (ModelState.READY, False))
        expect((models[MISSING_MODEL].state, models[MISSING_MODEL].installable) == (ModelState.MISSING, True))
        expect((models[KEYED_MODEL].state, models[KEYED_MODEL].installable) == (ModelState.NEEDS_KEY, False))
        assert_expectations()

    async def test_a_model_of_a_cloud_provider_is_ready_once_the_account_saved_its_key(
        self, fx_client: httpx.AsyncClient
    ) -> None:
        """Verify the list is drawn for the signed-in account, whose saved key makes the model of the provider ready.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        """
        saved = await fx_client.put(f'{PROVIDER_KEYS_PATH}/{KEYED_PROVIDER.value}', json={'key': PROVIDER_KEY})

        response = await fx_client.get(f'{PROCESSORS_PATH}/{CHOOSING_KEY}/models')

        models = {model.name: model.state for model in MODELS.validate_json(response.content)}
        expect(saved.status_code == status.HTTP_204_NO_CONTENT)
        expect(models[KEYED_MODEL] is ModelState.READY)
        assert_expectations()

    async def test_a_processor_without_a_choice_of_model_is_refused_and_an_unknown_one_is_missing(
        self, fx_client: httpx.AsyncClient
    ) -> None:
        """Verify a processor that reads with one model of its own answers 422, and a key no processor has 404.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        """
        own = await fx_client.get(f'{PROCESSORS_PATH}/{FakeProcessor.spec.key}/models')
        unknown = await fx_client.get(f'{PROCESSORS_PATH}/geometry.nothing/models')

        expect(own.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(unknown.status_code == status.HTTP_404_NOT_FOUND)
        assert_expectations()


class TestModelInstallation:
    """Tests for ``POST /books/{book_id}/steps/{step_id}/model-installation``."""

    async def test_the_model_the_step_chose_is_installed_by_a_job_of_the_book(
        self,
        fx_client: httpx.AsyncClient,
        fx_idle: JobsIdle,
        fx_book: Book,
        fx_chooser: ChoosingProcessor,
    ) -> None:
        """Verify the job installs the model of the step, ends succeeded at its full progress, and the list shows it.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_idle: Wait that lets the jobs of the book finish.
        :type fx_idle: JobsIdle
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        :param fx_chooser: The processor whose step chooses its model.
        :type fx_chooser: ChoosingProcessor
        """
        step_id = await choosing_step(fx_client, fx_book)

        response = await fx_client.post(f'{fx_book.path}/steps/{step_id}/model-installation')
        queued = JobSchema.model_validate_json(response.content)
        await fx_idle(fx_book.book_id)
        ended = JobSchema.model_validate_json((await fx_client.get(f'{fx_book.path}/jobs/{queued.id}')).content)
        listed = MODELS.validate_json((await fx_client.get(f'{PROCESSORS_PATH}/{CHOOSING_KEY}/models')).content)

        expect(response.status_code == status.HTTP_202_ACCEPTED)
        expect(queued.kind is JobKind.INSTALL_MODEL)
        expect(ended.state is JobState.SUCCEEDED)
        expect(fx_chooser.installed == [MISSING_MODEL])
        expect({model.name: model.state for model in listed}[MISSING_MODEL] is ModelState.READY)
        assert_expectations()

    async def test_a_model_the_processor_has_not_got_fails_the_job_with_the_reason(
        self, fx_client: httpx.AsyncClient, fx_idle: JobsIdle, fx_book: Book, fx_chooser: ChoosingProcessor
    ) -> None:
        """Verify a step whose parameters name a model the processor cannot install ends failed and installs nothing.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_idle: Wait that lets the jobs of the book finish.
        :type fx_idle: JobsIdle
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        :param fx_chooser: The processor whose step chooses its model.
        :type fx_chooser: ChoosingProcessor
        """
        step_id = await choosing_step(fx_client, fx_book)
        recipe = (await recipes_of(fx_client, fx_book, 'geometry'))[RecipeKind.TEXT]
        steps = [step.model_dump(mode='json', include=STEP_FIELDS) for step in recipe.steps]
        steps[0]['params'] = {MODEL_PARAMETER: UNKNOWN_MODEL}
        saved = await fx_client.put(f'{fx_book.path}/stages/geometry/recipes/{recipe.id}', json={'steps': steps})

        queued = (await fx_client.post(f'{fx_book.path}/steps/{step_id}/model-installation')).json()
        await fx_idle(fx_book.book_id)
        ended = JobSchema.model_validate_json((await fx_client.get(f'{fx_book.path}/jobs/{queued["id"]}')).content)

        expect(saved.status_code == status.HTTP_200_OK)
        expect(ended.state is JobState.FAILED)
        expect(UNKNOWN_MODEL in ended.error)
        expect(fx_chooser.installed == [])
        assert_expectations()

    async def test_a_step_whose_processor_has_no_choice_of_model_is_refused(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify a step that reads with one model of its own answers 422 and queues nothing.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        """
        step_id = (await recipes_of(fx_client, fx_book, 'geometry'))[RecipeKind.TEXT].steps[0].step_id

        response = await fx_client.post(f'{fx_book.path}/steps/{step_id}/model-installation')

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
