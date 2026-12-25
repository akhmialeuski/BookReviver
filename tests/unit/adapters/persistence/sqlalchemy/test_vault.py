"""Tests for the vault that seals the keys of the cloud providers before the catalogue stores them."""

from delayed_assert import assert_expectations, expect

from bookreviver.adapters.persistence.sqlalchemy.vault import KeyVault

SECRET: str = 'the secret of a test'
OTHER_SECRET: str = 'the secret of another application'
KEY: str = 'sk-a-key-of-a-test'
DAMAGED: str = 'not a token of Fernet'


class TestKeyVault:
    """Tests for KeyVault."""

    def test_a_sealed_key_opens_to_itself_and_differs_on_every_seal(self) -> None:
        """Verify the token hides the key, opens to it, and a second seal of the same key gives another token."""
        vault = KeyVault(SECRET)

        first, second = vault.seal(KEY), vault.seal(KEY)

        expect(KEY not in first)
        expect(first != second)
        expect(vault.open(first) == KEY)
        assert_expectations()

    def test_a_token_of_another_secret_or_a_damaged_one_opens_to_nothing(self) -> None:
        """Verify the vault gives no key for a token it did not seal, instead of failing."""
        sealed = KeyVault(OTHER_SECRET).seal(KEY)

        expect(KeyVault(SECRET).open(sealed) is None)
        expect(KeyVault(SECRET).open(DAMAGED) is None)
        assert_expectations()
