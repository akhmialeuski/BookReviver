"""The vault that encrypts the keys of the cloud providers with Fernet before the catalogue stores them.

advanced-alchemy's ``EncryptedString`` column takes its key when the table is declared, so the secret of the settings
would have to reach a value of a module before the tables are imported. The vault is an object instead, which ``app``
builds once from the secret of the application and gives the catalogue database, and the repository of the keys seals a
key before it writes it and opens it after it reads it. The key of Fernet is the SHA-256 of the secret behind a context
of its own, so the key that encrypts the provider keys is never the one that signs the tokens of the accounts.

A token written with another secret does not open, and reads as no key: after a change of the secret every account
enters its keys again, and nothing fails. The log warns of each such key, so a secret changed by mistake shows.
"""

import logging

from advanced_alchemy.types import FernetBackend
from cryptography.fernet import InvalidToken

# What stands before the secret of the application in what the key of Fernet is hashed from, which keeps that key apart
# from every other use of the secret
VAULT_CONTEXT: str = 'bookreviver provider keys:'
UNREADABLE: str = 'A saved provider key does not open with the secret of the settings and reads as no key.'

logger = logging.getLogger(__name__)


class KeyVault:
    """Seals and opens the keys of the cloud providers with a key derived from the secret of the application.

    :ivar _backend: The Fernet backend of advanced-alchemy, mounted with the derived key.
    """

    def __init__(self, secret: str) -> None:
        """Derive the key of Fernet from the secret of the application.

        :param secret: The secret of the application, ``AuthSettings.secret``.
        :type secret: str
        """
        self._backend = FernetBackend()
        self._backend.mount_vault(VAULT_CONTEXT + secret)

    def seal(self, key: str) -> str:
        """Encrypt a key for the catalogue.

        :param key: The key in plain text.
        :type key: str
        :returns: The token of Fernet, which differs on every call for the same key.
        :rtype: str
        """
        return self._backend.encrypt(key)

    def open(self, sealed: str) -> str | None:
        """Decrypt a key the catalogue stores.

        :param sealed: The token of Fernet.
        :type sealed: str
        :returns: The key in plain text, or None when the token was written with another secret or is damaged.
        :rtype: str | None
        """
        try:
            return self._backend.decrypt(sealed)
        except InvalidToken:
            logger.warning(UNREADABLE)
            return None
