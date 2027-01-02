"""The repository port of the keys of the cloud providers of models that the accounts save in the catalogue."""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bookreviver.domain.ids import AccountId
    from bookreviver.domain.processors import ModelProvider
    from bookreviver.domain.provider_keys import ProviderKey, ProviderKeys


class ProviderKeyRepository(ABC):
    """The keys of the providers each account saved, at most one for each account and provider.

    A store keeps the keys encrypted and gives them back in plain text. A key the store can no longer decrypt reads as
    absent, so the account is asked for it again. Deleting an account deletes its keys.
    """

    @abstractmethod
    def keys_of(self, account_id: AccountId) -> ProviderKeys:
        """Return the keys an account saved.

        :param account_id: The account.
        :type account_id: AccountId
        :returns: The key of each provider the account saved one for, none for an account that saved none.
        :rtype: ProviderKeys
        """

    @abstractmethod
    def save(self, entry: ProviderKey) -> None:
        """Save the key of a provider for an account, in place of the one it saved before.

        :param entry: The key, with its account and its provider.
        :type entry: ProviderKey
        :raises NotFoundError: If the account is not stored.
        """

    @abstractmethod
    def remove(self, account_id: AccountId, provider: ModelProvider) -> None:
        """Remove the key of a provider an account saved, which changes nothing when it saved none.

        :param account_id: The account.
        :type account_id: AccountId
        :param provider: The provider.
        :type provider: ModelProvider
        """
