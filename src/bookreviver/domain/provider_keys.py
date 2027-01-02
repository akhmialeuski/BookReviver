"""The keys of the API of the cloud providers of models that an account saves, and what the account sees of them.

A step that asks a model of a cloud provider sends the key of the account that asked for its job, so each account
pays its provider for what its own books ask. The keys are secrets: they are kept out of every representation, and the
account sees of a provider only whether a key is saved, never the key.
"""

from typing import TYPE_CHECKING

from attrs import field, frozen

from bookreviver.domain.processors import ModelProvider

if TYPE_CHECKING:
    from collections.abc import Mapping

    from bookreviver.domain.ids import AccountId


@frozen(kw_only=True)
class ProviderKey:
    """The key of one provider that one account saves, which a store keeps at most once for the two.

    The key is kept out of the representation, so no log or traceback shows it.

    :ivar account_id: The account that saved the key.
    :ivar provider: The provider the key is of.
    :ivar key: The key of the API of the provider, in plain text.
    """

    account_id: AccountId
    provider: ModelProvider
    key: str = field(repr=False)


@frozen(kw_only=True)
class ProviderKeys:
    """The keys one account saved, by provider, which a step that asks a cloud model is given.

    The mapping is kept out of the representation, so no log or traceback shows a key, and out of the hash, since a
    dictionary has none. The value pickles, so it crosses into the process a step runs in.

    :ivar by_provider: The key of each provider that has one.
    """

    by_provider: Mapping[ModelProvider, str] = field(factory=dict, repr=False, hash=False)

    def key_of(self, provider: ModelProvider) -> str | None:
        """Give the key of a provider.

        :param provider: The provider.
        :type provider: ModelProvider
        :returns: The key, or None when the account saved none for the provider.
        :rtype: str | None
        """
        return self.by_provider.get(provider) or None

    @property
    def keyed(self) -> frozenset[ModelProvider]:
        """The providers the account saved a key for."""
        return frozenset(provider for provider, key in self.by_provider.items() if key)

    def states(self) -> list[ProviderKeyState]:
        """List what the account sees of every provider, in the order of the providers.

        :returns: Each provider with whether a key of it is saved.
        :rtype: list[ProviderKeyState]
        """
        keyed = self.keyed
        return [ProviderKeyState(provider=provider, saved=provider in keyed) for provider in ModelProvider]


@frozen(kw_only=True)
class ProviderKeyState:
    """What an account sees of one provider: whether it saved a key of it, and never the key.

    :ivar provider: The provider.
    :ivar saved: Whether the account saved a key of the provider.
    """

    provider: ModelProvider
    saved: bool

    @property
    def label(self) -> str:
        """The name of the provider the interface shows."""
        return self.provider.label
