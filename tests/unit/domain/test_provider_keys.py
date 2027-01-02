"""Tests for the keys of the cloud providers an account saves, and what the account sees of them."""

import pickle

from delayed_assert import assert_expectations, expect

from bookreviver.domain.processors import ModelProvider
from bookreviver.domain.provider_keys import ProviderKeys, ProviderKeyState

KEY: str = 'sk-a-key-of-a-test'


class TestProviderKeys:
    """Tests for ProviderKeys."""

    def test_no_representation_shows_a_key(self) -> None:
        """Verify the representation, which logs and tracebacks print, holds no key."""
        keys = ProviderKeys(by_provider={ModelProvider.OPENAI: KEY})

        assert KEY not in repr(keys)

    def test_a_provider_with_an_empty_key_has_none(self) -> None:
        """Verify a key that is empty counts as no key, and the providers with a key are the others."""
        keys = ProviderKeys(by_provider={ModelProvider.GOOGLE: KEY, ModelProvider.ANTHROPIC: ''})

        expect(keys.key_of(ModelProvider.GOOGLE) == KEY)
        expect(keys.key_of(ModelProvider.ANTHROPIC) is None)
        expect(keys.key_of(ModelProvider.OPENAI) is None)
        expect(keys.keyed == frozenset({ModelProvider.GOOGLE}))
        assert_expectations()

    def test_every_provider_has_a_state_in_the_order_of_the_providers(self) -> None:
        """Verify the account sees every provider, with whether a key of it is saved, and its label."""
        states = ProviderKeys(by_provider={ModelProvider.ANTHROPIC: KEY}).states()

        saved = [ProviderKeyState(provider=p, saved=p is ModelProvider.ANTHROPIC) for p in ModelProvider]
        expect(states == saved)
        expect([state.label for state in states] == [provider.label for provider in ModelProvider])
        assert_expectations()

    def test_the_keys_pickle_for_the_process_of_a_step(self) -> None:
        """Verify the keys cross into the process a step runs in unchanged."""
        keys = ProviderKeys(by_provider={ModelProvider.GOOGLE: KEY})

        assert pickle.loads(pickle.dumps(keys)) == keys
