"""Tests for the order of steps on the recipe and profile endpoints, over processors that declare a place."""

from typing import TYPE_CHECKING, override

import pytest
from delayed_assert import assert_expectations, expect
from dishka import Provider, Scope, provide
from fastapi import status

from bookreviver.api.schemas.processing import ProcessorSchema, RecipeSchema
from bookreviver.api.schemas.profiles import AppliedProfileSchema
from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import OrderRuleKind
from bookreviver.domain.recipes import OrderMode
from bookreviver.plugins.pages.blank import BlankPage
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.services.recipes import DefaultRecipes
from tests.harness.builders.domain import make_record
from tests.harness.builders.processing import DEFAULTS
from tests.harness.builders.seeding import store_book
from tests.harness.fakes.processing import FakeCatalogue
from tests.harness.fakes.processors import (
    FIRST_KEY,
    KEPT_KEY,
    KEPT_REASON,
    SECOND_KEY,
    SECOND_REASON,
    THIRD_KEY,
    THIRD_REASON,
    CleanupProcessor,
    FakeProcessor,
    FirstProcessor,
    KeptProcessor,
    OpeningProcessor,
    SecondProcessor,
    ThirdProcessor,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    import httpx

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

API_PATH: str = '/api/v1'
PROCESSORS_PATH: str = f'{API_PATH}/processors'
ITEMS: str = 'items'
DETAIL: str = 'detail'
NAME: str = 'Ordered'
FAKE_KEY: str = FakeProcessor.spec.key


class OrderedFakesProvider(Provider):
    """Replaces the catalogue of processors with the fakes of the tests, among which some declare a place."""

    scope = Scope.APP

    @provide(override=True)
    def processor_catalog(self) -> ProcessorCatalog:
        """Offer the fakes of the processing tests and the processors that ask for a place.

        :returns: The catalogue of the tests.
        :rtype: ProcessorCatalog
        """
        return FakeCatalogue(
            [
                SplitNone(),
                BlankPage(),
                FakeProcessor(),
                CleanupProcessor(),
                OpeningProcessor(),
                FirstProcessor(),
                SecondProcessor(),
                ThirdProcessor(),
            ]
        )

    @provide(override=True)
    def default_recipes(self) -> DefaultRecipes:
        """Give the recipes the tests' stages start with.

        :returns: The default recipes of the tests.
        :rtype: DefaultRecipes
        """
        return DEFAULTS


class KeptFakesProvider(OrderedFakesProvider):
    """Adds to the fakes of the tests a processor every recipe of the geometry stage keeps a step of."""

    @provide(override=True)
    @override
    def processor_catalog(self) -> ProcessorCatalog:
        """Offer the fakes of the processing tests and the processor every geometry recipe keeps.

        :returns: The catalogue of the tests.
        :rtype: ProcessorCatalog
        """
        return FakeCatalogue([SplitNone(), BlankPage(), FakeProcessor(), CleanupProcessor(), KeptProcessor()])


@pytest.fixture
def fx_extra_providers() -> Sequence[Provider]:
    """Replace the catalogue of processors with the one of the tests.

    :returns: The provider of the catalogue and the recipes.
    :rtype: Sequence[Provider]
    """
    return [OrderedFakesProvider()]


@pytest.fixture
async def fx_book(
    fx_catalogue: CatalogueDatabaseFactory, fx_actor: Actor, fx_databases: BookDatabasesFactory
) -> BookId:
    """Commit a book of the signed-in account.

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


def recipes_path(book_id: BookId) -> str:
    """Return the path of the recipes of the geometry stage of a book.

    :param book_id: The book.
    :type book_id: BookId
    :returns: The path of the request.
    :rtype: str
    """
    return f'{API_PATH}/books/{book_id}/stages/geometry/recipes'


async def recipe_of(client: httpx.AsyncClient, book_id: BookId, kind: RecipeKind = RecipeKind.TEXT) -> RecipeSchema:
    """Read the recipe of a kind of the geometry stage of a book, which the first read creates.

    :param client: Client of the running application.
    :type client: httpx.AsyncClient
    :param book_id: The book.
    :type book_id: BookId
    :param kind: The kind of page, text unless given.
    :type kind: RecipeKind
    :returns: The recipe.
    :rtype: RecipeSchema
    """
    listed = await client.get(recipes_path(book_id))
    return next(
        recipe for recipe in (RecipeSchema.model_validate(item) for item in listed.json()[ITEMS]) if recipe.kind is kind
    )


async def recipe_url(client: httpx.AsyncClient, book_id: BookId, kind: RecipeKind = RecipeKind.TEXT) -> str:
    """Give the path of the recipe of a kind of the geometry stage of a book.

    :param client: Client of the running application.
    :type client: httpx.AsyncClient
    :param book_id: The book.
    :type book_id: BookId
    :param kind: The kind of page, text unless given.
    :type kind: RecipeKind
    :returns: The path of the request.
    :rtype: str
    """
    return f'{recipes_path(book_id)}/{(await recipe_of(client, book_id, kind)).id}'


def body_of(*keys: str, order: OrderMode | None = None) -> dict[str, object]:
    """Build the body of a recipe with steps of the processors in the given order.

    :param keys: Keys of the processors.
    :type keys: str
    :param order: The order to keep, or None to leave it to the default.
    :type order: OrderMode | None
    :returns: The JSON body of a request.
    :rtype: dict[str, object]
    """
    body: dict[str, object] = {'steps': [{'processor_key': key} for key in keys]}
    if order is not None:
        body['order'] = order
    return body


class TestCatalogue:
    """Tests for the places the processors list."""

    async def test_a_processor_lists_the_places_it_asks_for_with_their_reasons(
        self, fx_client: httpx.AsyncClient
    ) -> None:
        """Verify the usual and the required places are in the listing, each with its reason.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        """
        response = await fx_client.get(PROCESSORS_PATH)
        listed = {item['key']: ProcessorSchema.model_validate(item) for item in response.json()[ITEMS]}
        expect([(rule.processor_key, rule.reason) for rule in listed[SECOND_KEY].after] == [(FIRST_KEY, SECOND_REASON)])
        expect(
            [(rule.processor_key, rule.reason) for rule in listed[THIRD_KEY].requires_after]
            == [(SECOND_KEY, THIRD_REASON)]
        )
        expect(listed[FAKE_KEY].after == [] and listed[FAKE_KEY].requires_after == [])
        assert_expectations()


class TestRecipeOrder:
    """Tests for saving a recipe whose steps stand off their places."""

    async def test_a_step_off_its_usual_place_is_saved_and_named_in_the_answer(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify the recipe is stored and the answer says which step is out of place and why.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        response = await fx_client.put(await recipe_url(fx_client, fx_book), json=body_of(SECOND_KEY, FIRST_KEY))
        recipe = RecipeSchema.model_validate_json(response.content)
        (issue,) = recipe.order_issues
        expect(response.status_code == status.HTTP_200_OK)
        expect([step.processor_key for step in recipe.steps] == [SECOND_KEY, FIRST_KEY])
        expect((issue.step_id, issue.other_step_id) == (recipe.steps[0].step_id, recipe.steps[1].step_id))
        expect((issue.kind, issue.reason) == (OrderRuleKind.USUAL, SECOND_REASON))
        assert_expectations()

    async def test_a_recipe_in_its_usual_order_has_no_issue(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify the answer lists nothing for steps that keep their places.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        response = await fx_client.put(
            await recipe_url(fx_client, fx_book), json=body_of(FIRST_KEY, SECOND_KEY, THIRD_KEY)
        )
        assert RecipeSchema.model_validate_json(response.content).order_issues == []

    async def test_a_step_where_it_cannot_work_is_refused_with_its_reason_and_the_recipe_stays(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify the usual order answers 422 with the reason as the detail, and stores nothing.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        refused = await fx_client.put(await recipe_url(fx_client, fx_book), json=body_of(THIRD_KEY, SECOND_KEY))
        kept = await recipe_of(fx_client, fx_book)
        expect(refused.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(refused.json()[DETAIL] == THIRD_REASON)
        expect([step.processor_key for step in kept.steps] == [FAKE_KEY])
        assert_expectations()

    async def test_the_free_order_saves_the_step_and_warns_of_it_on_every_later_read(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify the free order stores the recipe, and the issue of the required kind is read back with it.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        body = body_of(THIRD_KEY, SECOND_KEY, order=OrderMode.FREE)
        saved = await fx_client.put(await recipe_url(fx_client, fx_book), json=body)
        read = await recipe_of(fx_client, fx_book)
        expect(saved.status_code == status.HTTP_200_OK)
        for issues in (RecipeSchema.model_validate_json(saved.content).order_issues, read.order_issues):
            expect([(issue.kind, issue.reason) for issue in issues] == [(OrderRuleKind.REQUIRED, THIRD_REASON)])
        assert_expectations()

    async def test_the_recipe_of_another_kind_is_refused_and_saved_by_the_same_rule(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify the recipe of every kind keeps the order as the recipe of text pages does.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        url = await recipe_url(fx_client, fx_book, RecipeKind.BLANK)
        refused = await fx_client.put(url, json=body_of(THIRD_KEY, SECOND_KEY))
        saved = await fx_client.put(url, json=body_of(FIRST_KEY, SECOND_KEY))
        free = await fx_client.put(url, json=body_of(THIRD_KEY, SECOND_KEY, order=OrderMode.FREE))
        read = await recipe_of(fx_client, fx_book, RecipeKind.BLANK)
        expect(refused.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(
            saved.status_code == status.HTTP_200_OK
            and RecipeSchema.model_validate_json(saved.content).order_issues == []
        )
        expect(free.status_code == status.HTTP_200_OK)
        expect(len(read.order_issues) == 1)
        assert_expectations()


class TestKeptSteps:
    """Tests for saving a recipe that goes without the step every recipe of its stage keeps."""

    @pytest.fixture
    def fx_extra_providers(self) -> Sequence[Provider]:
        """Replace the catalogue of processors with one that holds a processor every geometry recipe keeps.

        :returns: The provider of the catalogue and the recipes.
        :rtype: Sequence[Provider]
        """
        return [KeptFakesProvider()]

    async def test_a_processor_lists_why_every_recipe_keeps_its_step(self, fx_client: httpx.AsyncClient) -> None:
        """Verify the reason is in the listing of the kept processor, and the others list none.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        """
        response = await fx_client.get(PROCESSORS_PATH)
        listed = {item['key']: ProcessorSchema.model_validate(item) for item in response.json()[ITEMS]}
        expect(listed[KEPT_KEY].required_in_recipe == KEPT_REASON)
        expect(listed[FAKE_KEY].required_in_recipe == '')
        assert_expectations()

    @pytest.mark.parametrize(
        'steps',
        [
            pytest.param([{'processor_key': FAKE_KEY}], id='left-out'),
            pytest.param(
                [{'processor_key': FAKE_KEY}, {'processor_key': KEPT_KEY, 'enabled': False}], id='switched-off'
            ),
        ],
    )
    async def test_a_recipe_without_the_kept_step_is_refused_with_its_reason_and_the_recipe_stays(
        self, fx_client: httpx.AsyncClient, fx_book: BookId, steps: list[dict[str, object]]
    ) -> None:
        """Verify the usual order answers 422 with the reason as the detail, and stores nothing.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        :param steps: The steps of the body, which keep no switched-on step of the kept processor.
        :type steps: list[dict[str, object]]
        """
        url = await recipe_url(fx_client, fx_book)
        kept = await fx_client.put(url, json=body_of(FAKE_KEY, KEPT_KEY))

        refused = await fx_client.put(url, json={'steps': steps})
        read = await recipe_of(fx_client, fx_book)

        expect(RecipeSchema.model_validate_json(kept.content).missing_steps == [])
        expect(refused.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(refused.json()[DETAIL] == KEPT_REASON)
        expect([step.processor_key for step in read.steps] == [FAKE_KEY, KEPT_KEY])
        assert_expectations()

    async def test_the_free_order_saves_the_recipe_and_names_the_missing_step_on_every_later_read(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify the free order stores the recipe, and the missing step is read back with its reason.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        saved = await fx_client.put(await recipe_url(fx_client, fx_book), json=body_of(FAKE_KEY, order=OrderMode.FREE))
        read = await recipe_of(fx_client, fx_book)
        expect(saved.status_code == status.HTTP_200_OK)
        for missing in (RecipeSchema.model_validate_json(saved.content).missing_steps, read.missing_steps):
            expect([(step.processor_key, step.reason) for step in missing] == [(KEPT_KEY, KEPT_REASON)])
        assert_expectations()


class TestProfileOrder:
    """Tests for saving and applying a profile whose steps stand off their places."""

    async def test_a_profile_is_refused_a_step_where_it_cannot_work_unless_the_order_is_free(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify saving the steps on the screen as a profile keeps the order as saving a recipe does.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        steps = [{'processor_key': THIRD_KEY}, {'processor_key': SECOND_KEY}]
        body = {'name': NAME, 'stage': 'geometry', 'steps': steps}
        profiles_path = f'{API_PATH}/books/{fx_book}/recipe-profiles'
        refused = await fx_client.post(profiles_path, json=body)
        saved = await fx_client.post(profiles_path, json=body | {'order': OrderMode.FREE})
        expect(refused.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(refused.json()[DETAIL] == THIRD_REASON)
        expect(saved.status_code == status.HTTP_201_CREATED)
        assert_expectations()

    async def test_applying_a_profile_names_the_steps_that_are_out_of_place(
        self, fx_client: httpx.AsyncClient, fx_book: BookId
    ) -> None:
        """Verify the recipe a profile makes is answered with its issues, though the profile was saved before them.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: BookId
        """
        steps = [{'processor_key': SECOND_KEY}, {'processor_key': FIRST_KEY}]
        profiles_path = f'{API_PATH}/books/{fx_book}/recipe-profiles'
        created = await fx_client.post(profiles_path, json={'name': NAME, 'stage': 'geometry', 'steps': steps})
        profile_id = created.json()['id']
        applied = await fx_client.post(f'{profiles_path}/{profile_id}/apply', json={'kind': 'text'})
        answer = AppliedProfileSchema.model_validate_json(applied.content)
        expect(applied.status_code == status.HTTP_201_CREATED)
        expect([issue.reason for issue in answer.recipe.order_issues] == [SECOND_REASON])
        assert_expectations()
