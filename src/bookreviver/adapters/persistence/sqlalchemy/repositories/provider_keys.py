"""The repository of the keys of the cloud providers that the accounts save, encrypted in the catalogue.

The repository seals a key with the vault of the catalogue database before it writes the row, and opens it after it
reads the row, so the ``provider_keys`` table holds tokens of Fernet only. A token that does not open, because the
secret of the application changed since it was written, is left out of the keys of its account, which reads as no key:
the account is asked for the key again, and the next save of it replaces the row. The log warns of each such key with
its account and its provider, so a secret changed by mistake shows apart from one damaged row.
"""

import logging
from typing import TYPE_CHECKING, override

from bookreviver.adapters.persistence.sqlalchemy.catalogue import ProviderKeyRow
from bookreviver.adapters.persistence.sqlalchemy.rows import ProviderKeyRows
from bookreviver.domain.provider_keys import ProviderKeys
from bookreviver.ports.persistence import ProviderKeyRepository

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from bookreviver.adapters.persistence.sqlalchemy.vault import KeyVault
    from bookreviver.domain.ids import AccountId
    from bookreviver.domain.processors import ModelProvider
    from bookreviver.domain.provider_keys import ProviderKey

UNREADABLE: str = 'The key of %s saved by the account %s does not open with the secret of the settings.'

logger = logging.getLogger(__name__)


class SqlAlchemyProviderKeyRepository(ProviderKeyRepository):
    """The keys of the providers in the catalogue, one row for each account and provider, sealed by the vault.

    :ivar _rows: The rows of the ``provider_keys`` table.
    :ivar _vault: The vault that seals and opens the keys.
    """

    def __init__(self, session: Session, vault: KeyVault) -> None:
        """Create the repository over the ``provider_keys`` table.

        :param session: Session of the transaction.
        :type session: Session
        :param vault: The vault the keys are sealed and opened with.
        :type vault: KeyVault
        """
        self._rows = ProviderKeyRows(session=session)
        self._vault = vault

    @override
    def keys_of(self, account_id: AccountId) -> ProviderKeys:
        """Return the keys an account saved, leaving out a key that no longer opens.

        :param account_id: The account.
        :type account_id: AccountId
        :returns: The key of each provider the account saved one for that the vault opens.
        :rtype: ProviderKeys
        """
        opened: dict[ModelProvider, str] = {}

        for row in self._rows.get_many(account_id=account_id):
            key = self._vault.open(row.sealed_key)
            if key is None:
                logger.warning(UNREADABLE, row.provider, account_id)
            else:
                opened[row.provider] = key

        return ProviderKeys(by_provider=opened)

    @override
    def save(self, entry: ProviderKey) -> None:
        """Seal the key and store it in place of the row of the account and the provider, in one upsert.

        :param entry: The key in plain text, with its account and its provider.
        :type entry: ProviderKey
        :raises NotFoundError: If the account is not stored.
        """
        sealed = self._vault.seal(entry.key)
        self._rows.replace_many(
            [ProviderKeyRow(account_id=entry.account_id, provider=entry.provider, sealed_key=sealed)]
        )

    @override
    def remove(self, account_id: AccountId, provider: ModelProvider) -> None:
        """Delete the row of the account and the provider, when there is one.

        :param account_id: The account.
        :type account_id: AccountId
        :param provider: The provider.
        :type provider: ModelProvider
        """
        self._rows.delete_where(account_id=account_id, provider=provider)
