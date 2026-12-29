"""Tests for the ``provider_keys`` table: the keys are sealed at rest, and they go with their account."""

import logging
from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect
from sqlalchemy import delete, func, select

from bookreviver.adapters.persistence.sqlalchemy.accounts import AccountTable
from bookreviver.adapters.persistence.sqlalchemy.catalogue import ProviderKeyRow
from bookreviver.adapters.persistence.sqlalchemy.catalogue_database import SqlAlchemyCatalogueDatabase
from bookreviver.adapters.persistence.sqlalchemy.vault import KeyVault
from bookreviver.domain.processors import ModelProvider
from bookreviver.domain.spans import BlockKind
from bookreviver.ports.persistence import DEFAULT_CHANGE_WAIT_SECONDS
from tests.harness.builders.seeding import provider_keys_of, save_provider_key

if TYPE_CHECKING:
    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.ids import AccountId
    from tests.harness.adapters.database import CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

KEY: str = 'sk-ant-a-key-of-a-test'
# A secret other than the one of the settings of the test, as after the secret of the application changed
OTHER_SECRET: str = 'another secret of the application'


class TestProviderKeyRow:
    """Tests for what the ``provider_keys`` table stores."""

    async def test_the_table_holds_a_token_and_never_the_key(
        self,
        fx_database: SqlDatabase,
        fx_catalogue: CatalogueDatabaseFactory,
        fx_vault: KeyVault,
        fx_owner_id: AccountId,
    ) -> None:
        """Verify the stored value is a token of Fernet that the vault of the test opens to the key.

        :param fx_database: Catalogue of the test, whose rows are read with plain SQL.
        :type fx_database: SqlDatabase
        :param fx_catalogue: Function opening a catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_vault: The vault of the catalogue of the test.
        :type fx_vault: KeyVault
        :param fx_owner_id: Committed account that saves the key.
        :type fx_owner_id: AccountId
        """
        await save_provider_key(fx_catalogue(), fx_owner_id, KEY)

        [token] = await fx_database.read(lambda session: session.scalars(select(ProviderKeyRow.sealed_key)).all())

        expect(KEY not in token)
        expect(fx_vault.open(token) == KEY)
        assert_expectations()

    async def test_a_key_sealed_with_another_secret_reads_as_no_key(
        self,
        fx_database: SqlDatabase,
        fx_catalogue: CatalogueDatabaseFactory,
        fx_owner_id: AccountId,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Verify a key the vault cannot open is left out, so the account is asked for it again and nothing fails.

        The warning names the provider and the account of the key, so one damaged row shows apart from a changed secret.

        :param fx_database: Catalogue of the test, opened again with a vault of another secret.
        :type fx_database: SqlDatabase
        :param fx_catalogue: Function opening a catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_owner_id: Committed account that saves the key.
        :type fx_owner_id: AccountId
        :param caplog: The records the test logs.
        :type caplog: pytest.LogCaptureFixture
        """
        await save_provider_key(fx_catalogue(), fx_owner_id, KEY)
        other = SqlAlchemyCatalogueDatabase(fx_database, vault=KeyVault(OTHER_SECRET))

        with caplog.at_level(logging.WARNING):
            keys = await provider_keys_of(other, fx_owner_id)

        expect(keys.keyed == frozenset())
        expect([record.args for record in caplog.records] == [(ModelProvider.ANTHROPIC, fx_owner_id)])
        assert_expectations()

    async def test_the_keys_of_an_account_go_with_the_account(
        self, fx_database: SqlDatabase, fx_catalogue: CatalogueDatabaseFactory, fx_owner_id: AccountId
    ) -> None:
        """Verify the key to ``user`` cascades, so deleting an account deletes the keys it saved.

        :param fx_database: Catalogue of the test, from which the account is deleted with plain SQL.
        :type fx_database: SqlDatabase
        :param fx_catalogue: Function opening a catalogue database over the catalogue of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_owner_id: Committed account that saves the key.
        :type fx_owner_id: AccountId
        """
        await save_provider_key(fx_catalogue(), fx_owner_id, KEY)

        await fx_database.write(
            lambda session: session.execute(delete(AccountTable).filter_by(id=fx_owner_id)),
            kind=BlockKind.OTHER,
            book=None,
            wait_seconds=DEFAULT_CHANGE_WAIT_SECONDS,
        )

        rows = await fx_database.read(lambda session: session.scalar(select(func.count()).select_from(ProviderKeyRow)))
        assert rows == 0
