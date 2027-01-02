"""Tests for the keys of the cloud providers that the signed-in account saves in the settings of its account."""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect
from fastapi import status
from pydantic import TypeAdapter

from bookreviver.api.schemas.provider_keys import ProviderKeyStateSchema
from bookreviver.api.schemas.types import PROVIDER_KEY_MAX_LENGTH
from bookreviver.domain.processors import ModelProvider
from tests.harness.builders.seeding import commit_account, provider_keys_of, save_provider_key

if TYPE_CHECKING:
    import httpx

    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.accounts import Actor
    from tests.harness.adapters.database import CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

PROVIDER_KEYS_PATH: str = '/api/v1/account/provider-keys'
FIRST_KEY: str = 'sk-ant-first-key-of-a-test'
SECOND_KEY: str = 'sk-ant-second-key-of-a-test'
OTHER_KEY: str = 'sk-key-of-another-account'
UNKNOWN_PROVIDER: str = 'mistral'
# Keys a request header to the provider cannot carry: a zero-width space, a Cyrillic letter, a line break and a space
UNSENDABLE_KEYS: tuple[str, ...] = (
    f'{FIRST_KEY}\N{ZERO WIDTH SPACE}',
    'sk-\N{CYRILLIC SMALL LETTER ES}-key',
    f'{FIRST_KEY}\nsecond-line',
    'sk-ant two-words',
)
STATES: TypeAdapter[list[ProviderKeyStateSchema]] = TypeAdapter(list[ProviderKeyStateSchema])


async def saved_of(client: httpx.AsyncClient) -> dict[ModelProvider, bool]:
    """Read whether the signed-in account saved a key of each provider.

    :param client: Client of the signed-in account.
    :type client: httpx.AsyncClient
    :returns: Whether a key is saved, by provider.
    :rtype: dict[ModelProvider, bool]
    """
    response = await client.get(PROVIDER_KEYS_PATH)
    assert response.status_code == status.HTTP_200_OK
    return {state.provider: state.saved for state in STATES.validate_json(response.content)}


async def keys_of(catalogue: CatalogueDatabaseFactory, actor: Actor) -> dict[ModelProvider, str]:
    """Read the keys an account saved, as a job of the account reads them.

    :param catalogue: Function opening a catalogue database over the catalogue of the test.
    :type catalogue: CatalogueDatabaseFactory
    :param actor: The account.
    :type actor: Actor
    :returns: The key of each provider the account saved one for.
    :rtype: dict[ModelProvider, str]
    """
    keys = await provider_keys_of(catalogue(), actor.account_id)
    return dict(keys.by_provider)


class TestProviderKeys:
    """Tests for ``GET``, ``PUT`` and ``DELETE`` of ``/account/provider-keys``."""

    async def test_every_provider_is_listed_with_its_label_and_none_saved(self, fx_client: httpx.AsyncClient) -> None:
        """Verify a new account sees every provider in their order, each with its label and no key saved.

        :param fx_client: Client of the signed-in account.
        :type fx_client: httpx.AsyncClient
        """
        response = await fx_client.get(PROVIDER_KEYS_PATH)

        states = STATES.validate_json(response.content)
        expect([(state.provider, state.label) for state in states] == [(p, p.label) for p in ModelProvider])
        expect({state.saved for state in states} == {False})
        assert_expectations()

    async def test_a_saved_key_is_listed_as_saved_and_kept_for_the_jobs(
        self, fx_client: httpx.AsyncClient, fx_catalogue: CatalogueDatabaseFactory, fx_actor: Actor
    ) -> None:
        """Verify a save answers without a body, the list shows the key saved, and the jobs read the key.

        :param fx_client: Client of the signed-in account.
        :type fx_client: httpx.AsyncClient
        :param fx_catalogue: Function opening a catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: The signed-in account.
        :type fx_actor: Actor
        """
        response = await fx_client.put(f'{PROVIDER_KEYS_PATH}/anthropic', json={'key': FIRST_KEY})

        saved = await saved_of(fx_client)
        expect((response.status_code, response.content) == (status.HTTP_204_NO_CONTENT, b''))
        expect(saved == {provider: provider is ModelProvider.ANTHROPIC for provider in ModelProvider})
        expect(await keys_of(fx_catalogue, fx_actor) == {ModelProvider.ANTHROPIC: FIRST_KEY})
        assert_expectations()

    async def test_a_second_save_replaces_the_key(
        self, fx_client: httpx.AsyncClient, fx_catalogue: CatalogueDatabaseFactory, fx_actor: Actor
    ) -> None:
        """Verify the key saved again for a provider takes the place of the first.

        :param fx_client: Client of the signed-in account.
        :type fx_client: httpx.AsyncClient
        :param fx_catalogue: Function opening a catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: The signed-in account.
        :type fx_actor: Actor
        """
        await fx_client.put(f'{PROVIDER_KEYS_PATH}/google', json={'key': FIRST_KEY})

        response = await fx_client.put(f'{PROVIDER_KEYS_PATH}/google', json={'key': f'  {SECOND_KEY}  '})

        expect(response.status_code == status.HTTP_204_NO_CONTENT)
        expect(await keys_of(fx_catalogue, fx_actor) == {ModelProvider.GOOGLE: SECOND_KEY})
        assert_expectations()

    async def test_a_removed_key_is_no_longer_saved_and_a_second_removal_changes_nothing(
        self, fx_client: httpx.AsyncClient, fx_catalogue: CatalogueDatabaseFactory, fx_actor: Actor
    ) -> None:
        """Verify a removal takes the key away, and removing it again answers the same.

        :param fx_client: Client of the signed-in account.
        :type fx_client: httpx.AsyncClient
        :param fx_catalogue: Function opening a catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: The signed-in account.
        :type fx_actor: Actor
        """
        await fx_client.put(f'{PROVIDER_KEYS_PATH}/openai', json={'key': FIRST_KEY})

        first = await fx_client.delete(f'{PROVIDER_KEYS_PATH}/openai')
        second = await fx_client.delete(f'{PROVIDER_KEYS_PATH}/openai')

        expect([first.status_code, second.status_code] == [status.HTTP_204_NO_CONTENT] * 2)
        expect(set((await saved_of(fx_client)).values()) == {False})
        expect(await keys_of(fx_catalogue, fx_actor) == {})
        assert_expectations()

    async def test_an_unknown_provider_and_an_empty_key_are_refused(self, fx_client: httpx.AsyncClient) -> None:
        """Verify a provider the application does not know, a key of blanks and an unsendable key answer 422.

        None of them saves anything, and the problem of an unsendable key does not repeat the key.

        :param fx_client: Client of the signed-in account.
        :type fx_client: httpx.AsyncClient
        """
        unknown = await fx_client.put(f'{PROVIDER_KEYS_PATH}/{UNKNOWN_PROVIDER}', json={'key': FIRST_KEY})
        removed = await fx_client.delete(f'{PROVIDER_KEYS_PATH}/{UNKNOWN_PROVIDER}')
        blank = await fx_client.put(f'{PROVIDER_KEYS_PATH}/google', json={'key': '   '})
        unsendable = [await fx_client.put(f'{PROVIDER_KEYS_PATH}/google', json={'key': key}) for key in UNSENDABLE_KEYS]

        expect(unknown.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(removed.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(blank.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)

        expect(
            [answer.status_code for answer in unsendable]
            == [status.HTTP_422_UNPROCESSABLE_CONTENT] * len(UNSENDABLE_KEYS)
        )
        expect(not any(key in answer.text for key, answer in zip(UNSENDABLE_KEYS, unsendable, strict=True)))

        expect(set((await saved_of(fx_client)).values()) == {False})
        assert_expectations()

    async def test_no_answer_holds_the_key_even_when_it_is_refused(self, fx_client: httpx.AsyncClient) -> None:
        """Verify neither a save, the list nor the problem of a key that is too long gives the key back.

        :param fx_client: Client of the signed-in account.
        :type fx_client: httpx.AsyncClient
        """
        too_long = FIRST_KEY * (PROVIDER_KEY_MAX_LENGTH // len(FIRST_KEY) + 1)
        answers = [
            await fx_client.put(f'{PROVIDER_KEYS_PATH}/anthropic', json={'key': FIRST_KEY}),
            await fx_client.get(PROVIDER_KEYS_PATH),
            await fx_client.put(f'{PROVIDER_KEYS_PATH}/anthropic', json={'key': too_long}),
            await fx_client.put(f'{PROVIDER_KEYS_PATH}/{UNKNOWN_PROVIDER}', json={'key': FIRST_KEY}),
        ]

        expect(answers[2].status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect([FIRST_KEY in answer.text for answer in answers] == [False] * len(answers))
        assert_expectations()

    async def test_the_keys_of_another_account_are_neither_seen_nor_changed(
        self,
        fx_client: httpx.AsyncClient,
        fx_database: SqlDatabase,
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
    ) -> None:
        """Verify the routes work on the keys of the signed-in account alone.

        :param fx_client: Client of the signed-in account.
        :type fx_client: httpx.AsyncClient
        :param fx_database: Catalogue of the test, which the other account is committed into.
        :type fx_database: SqlDatabase
        :param fx_catalogue: Function opening a catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: The signed-in account.
        :type fx_actor: Actor
        """
        other_id = await commit_account(fx_database)
        await save_provider_key(fx_catalogue(), other_id, OTHER_KEY, provider=ModelProvider.GOOGLE)

        listed = await saved_of(fx_client)
        await fx_client.put(f'{PROVIDER_KEYS_PATH}/google', json={'key': FIRST_KEY})
        await fx_client.delete(f'{PROVIDER_KEYS_PATH}/google')

        others = await provider_keys_of(fx_catalogue(), other_id)
        expect(listed[ModelProvider.GOOGLE] is False)
        expect(dict(others.by_provider) == {ModelProvider.GOOGLE: OTHER_KEY})
        expect(await keys_of(fx_catalogue, fx_actor) == {})
        assert_expectations()

    @pytest.mark.usefixtures('fx_signed_out')
    async def test_a_caller_without_a_session_is_refused(self, fx_client: httpx.AsyncClient) -> None:
        """Verify every route of the keys answers 401 without a session.

        :param fx_client: Client without a session.
        :type fx_client: httpx.AsyncClient
        """
        answers = [
            await fx_client.get(PROVIDER_KEYS_PATH),
            await fx_client.put(f'{PROVIDER_KEYS_PATH}/google', json={'key': FIRST_KEY}),
            await fx_client.delete(f'{PROVIDER_KEYS_PATH}/google'),
        ]

        assert [answer.status_code for answer in answers] == [status.HTTP_401_UNAUTHORIZED] * len(answers)
