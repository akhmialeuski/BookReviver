"""The keys of the cloud providers of models that each account saves, and the keys a job of the account is given.

An account saves a key for each provider whose models its steps ask, and a step that asks such a model sends the key of
the account that asked for its job. The account sees of every provider whether a key is saved and never the key, which
leaves the catalogue only for a job. The service works for the account it is given as the owner of the keys, and checks
no owner: who may work on what is decided by the API.
"""

from typing import TYPE_CHECKING

from bookreviver.domain.provider_keys import ProviderKey, ProviderKeys

if TYPE_CHECKING:
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import AccountId
    from bookreviver.domain.processors import ModelProvider
    from bookreviver.domain.provider_keys import ProviderKeyState
    from bookreviver.ports.persistence import CatalogueDatabase


class ProviderKeysService:
    """Lists, saves and removes the keys of the providers of an account, and reads them for its jobs."""

    def __init__(self, *, catalogue: CatalogueDatabase) -> None:
        """Work over the catalogue database of one request or job, which keeps the keys.

        :param catalogue: Catalogue database of the request or the job.
        :type catalogue: CatalogueDatabase
        """
        self._catalogue = catalogue

    async def states(self, actor: Actor) -> list[ProviderKeyState]:
        """List every provider with whether the account saved a key of it.

        :param actor: The account, the owner of the keys.
        :type actor: Actor
        :returns: One state for each provider, in the order of the providers.
        :rtype: list[ProviderKeyState]
        """
        keys = await self._catalogue.read(lambda repos: repos.provider_keys.keys_of(actor.account_id))
        return keys.states()

    async def keyed(self, actor: Actor) -> frozenset[ModelProvider]:
        """Name the providers the account saved a key for, which decide the models its steps find ready.

        :param actor: The account, the owner of the keys.
        :type actor: Actor
        :returns: The providers with a key.
        :rtype: frozenset[ModelProvider]
        """
        return (await self.keys_of(actor.account_id)).keyed

    async def save(self, actor: Actor, provider: ModelProvider, key: str) -> None:
        """Save the key of a provider for the account, in place of the one it saved before.

        :param actor: The account, the owner of the key.
        :type actor: Actor
        :param provider: The provider.
        :type provider: ModelProvider
        :param key: The key of the API of the provider.
        :type key: str
        :raises NotFoundError: If the account is not stored.
        """
        entry = ProviderKey(account_id=actor.account_id, provider=provider, key=key)
        await self._catalogue.change(lambda repos: repos.provider_keys.save(entry))

    async def remove(self, actor: Actor, provider: ModelProvider) -> None:
        """Remove the key of a provider the account saved, which changes nothing when it saved none.

        :param actor: The account, the owner of the key.
        :type actor: Actor
        :param provider: The provider.
        :type provider: ModelProvider
        """
        await self._catalogue.change(lambda repos: repos.provider_keys.remove(actor.account_id, provider))

    async def keys_of(self, owner: AccountId | None) -> ProviderKeys:
        """Read the keys of the account that asked for a job, which the steps of the job send.

        :param owner: The account that asked for the job, or None for a job no account asked for, such as one that
                      follows from an import.
        :type owner: AccountId | None
        :returns: The keys of the account, none for a job without an owner.
        :rtype: ProviderKeys
        """
        if owner is None:
            return ProviderKeys()
        return await self._catalogue.read(lambda repos: repos.provider_keys.keys_of(owner))
