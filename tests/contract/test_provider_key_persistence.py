"""Contract of the keys of the cloud providers that each account saves in the catalogue.

Every test runs against the SQL adapter.
"""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.processors import ModelProvider
from bookreviver.domain.provider_keys import ProviderKey
from tests.harness.builders.domain import new_account_id

if TYPE_CHECKING:
    from bookreviver.domain.ids import AccountId
    from bookreviver.domain.provider_keys import ProviderKeys
    from tests.contract.conftest import OwnerFactory
    from tests.harness.adapters.database import CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

FIRST_KEY: str = 'sk-first-key-of-a-test'
SECOND_KEY: str = 'sk-second-key-of-a-test'
OTHER_KEY: str = 'sk-key-of-another-account'


async def save(catalogue: CatalogueDatabaseFactory, account_id: AccountId, provider: ModelProvider, key: str) -> None:
    """Save the key of a provider for an account in a change of its own.

    :param catalogue: Function opening a new catalogue database over the catalogue of the test.
    :type catalogue: CatalogueDatabaseFactory
    :param account_id: The account.
    :type account_id: AccountId
    :param provider: The provider.
    :type provider: ModelProvider
    :param key: The key.
    :type key: str
    """
    entry = ProviderKey(account_id=account_id, provider=provider, key=key)
    await catalogue().change(lambda repos: repos.provider_keys.save(entry))


async def keys_of(catalogue: CatalogueDatabaseFactory, account_id: AccountId) -> ProviderKeys:
    """Read the keys of an account in a read of its own.

    :param catalogue: Function opening a new catalogue database over the catalogue of the test.
    :type catalogue: CatalogueDatabaseFactory
    :param account_id: The account.
    :type account_id: AccountId
    :returns: The keys the account saved.
    :rtype: ProviderKeys
    """
    return await catalogue().read(lambda repos: repos.provider_keys.keys_of(account_id))


class TestProviderKeyRepository:
    """Tests for ProviderKeyRepository."""

    async def test_an_account_without_keys_reads_none(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory
    ) -> None:
        """Verify an account that saved nothing has no key of any provider.

        :param fx_catalogue: Function opening a new catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account.
        :type fx_new_owner: OwnerFactory
        """
        keys = await keys_of(fx_catalogue, await fx_new_owner())

        assert keys.keyed == frozenset()

    async def test_a_saved_key_reads_back_for_its_provider_alone(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory
    ) -> None:
        """Verify the key saved for one provider is read for it, and no other provider gets a key.

        :param fx_catalogue: Function opening a new catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account.
        :type fx_new_owner: OwnerFactory
        """
        account_id = await fx_new_owner()

        await save(fx_catalogue, account_id, ModelProvider.ANTHROPIC, FIRST_KEY)

        keys = await keys_of(fx_catalogue, account_id)
        expect(keys.key_of(ModelProvider.ANTHROPIC) == FIRST_KEY)
        expect(keys.keyed == frozenset({ModelProvider.ANTHROPIC}))
        assert_expectations()

    async def test_a_second_save_replaces_the_key_of_the_provider(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory
    ) -> None:
        """Verify the key saved again for a provider takes the place of the first one.

        :param fx_catalogue: Function opening a new catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account.
        :type fx_new_owner: OwnerFactory
        """
        account_id = await fx_new_owner()
        await save(fx_catalogue, account_id, ModelProvider.GOOGLE, FIRST_KEY)

        await save(fx_catalogue, account_id, ModelProvider.GOOGLE, SECOND_KEY)

        assert (await keys_of(fx_catalogue, account_id)).by_provider == {ModelProvider.GOOGLE: SECOND_KEY}

    async def test_a_removed_key_is_gone_and_the_others_stay(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory
    ) -> None:
        """Verify removing the key of one provider keeps the keys of the other providers.

        :param fx_catalogue: Function opening a new catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account.
        :type fx_new_owner: OwnerFactory
        """
        account_id = await fx_new_owner()
        await save(fx_catalogue, account_id, ModelProvider.GOOGLE, FIRST_KEY)
        await save(fx_catalogue, account_id, ModelProvider.OPENAI, SECOND_KEY)

        await fx_catalogue().change(lambda repos: repos.provider_keys.remove(account_id, ModelProvider.GOOGLE))

        assert (await keys_of(fx_catalogue, account_id)).by_provider == {ModelProvider.OPENAI: SECOND_KEY}

    async def test_removing_a_key_never_saved_changes_nothing(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory
    ) -> None:
        """Verify a removal of a key the account has not got neither fails nor touches its other keys.

        :param fx_catalogue: Function opening a new catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account.
        :type fx_new_owner: OwnerFactory
        """
        account_id = await fx_new_owner()
        await save(fx_catalogue, account_id, ModelProvider.GOOGLE, FIRST_KEY)

        await fx_catalogue().change(lambda repos: repos.provider_keys.remove(account_id, ModelProvider.ANTHROPIC))

        assert (await keys_of(fx_catalogue, account_id)).by_provider == {ModelProvider.GOOGLE: FIRST_KEY}

    async def test_the_keys_of_one_account_leave_another_untouched(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory
    ) -> None:
        """Verify a save and a removal of one account change nothing of the keys of another.

        :param fx_catalogue: Function opening a new catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account.
        :type fx_new_owner: OwnerFactory
        """
        account_id, other_id = await fx_new_owner(), await fx_new_owner()
        await save(fx_catalogue, other_id, ModelProvider.GOOGLE, OTHER_KEY)

        await save(fx_catalogue, account_id, ModelProvider.GOOGLE, FIRST_KEY)
        await fx_catalogue().change(lambda repos: repos.provider_keys.remove(account_id, ModelProvider.GOOGLE))

        expect((await keys_of(fx_catalogue, other_id)).by_provider == {ModelProvider.GOOGLE: OTHER_KEY})
        expect((await keys_of(fx_catalogue, account_id)).keyed == frozenset())
        assert_expectations()

    async def test_a_key_of_an_account_that_is_not_stored_is_refused(
        self, fx_catalogue: CatalogueDatabaseFactory
    ) -> None:
        """Verify a key cannot be saved for an account the catalogue does not hold, reported by the account.

        :param fx_catalogue: Function opening a new catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        """
        account_id = new_account_id()

        with pytest.raises(NotFoundError, match=str(account_id)):
            await save(fx_catalogue, account_id, ModelProvider.GOOGLE, FIRST_KEY)
