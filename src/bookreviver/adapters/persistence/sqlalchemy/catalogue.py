"""Tables of the catalogue, the one database of the application beside the files of the books.

The catalogue holds what belongs to the accounts: the account tables of fastapi-users in
:mod:`bookreviver.adapters.persistence.sqlalchemy.accounts`, the ``library`` that says which account owns which
book, and the ``provider_keys`` each account saved for the cloud providers of models. The tables share
advanced-alchemy's default metadata, apart from the metadata of the tables of a book, and are declared in the same
style as those.

The library keeps the rule that an account is deleted only after its books: its key to ``user`` carries
``ON DELETE RESTRICT``, because a cascade would remove the entries of the account's books but not the books, whose
files only ``BooksService`` removes. The keys of the providers go with their account, so their key to ``user`` carries
``ON DELETE CASCADE``. A key is stored encrypted, by the repository that writes it, and the column holds the token of
Fernet and never the key.
"""

from datetime import datetime
from typing import Final
from uuid import UUID

from advanced_alchemy.base import DefaultBase
from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from bookreviver.adapters.persistence.sqlalchemy.accounts import AccountTable
from bookreviver.adapters.persistence.sqlalchemy.columns import CASCADE, RESTRICT, enum_by_value
from bookreviver.domain.processors import ModelProvider

LIBRARY_TABLE: Final = 'library'
# The column of the library that names the book, its key
BOOK_ID_COLUMN: Final = 'book_id'
PROVIDER_KEYS_TABLE: Final = 'provider_keys'


class LibraryRow(DefaultBase):
    """Row of one book in the library of the account that owns it.

    :ivar book_id: The book, whose file lives in the directory of the book and is reached through no key.
    :ivar owner_id: Account owning the book, which is not deleted while it owns a book.
    :ivar directory: Name of the directory of the book in the storage, which no other book shares.
    :ivar added_at: Time the book joined the library, which orders the owner's list of books.
    """

    __tablename__ = LIBRARY_TABLE

    book_id: Mapped[UUID] = mapped_column(BOOK_ID_COLUMN, primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey(AccountTable.__table__.c.id, ondelete=RESTRICT), index=True)
    directory: Mapped[str] = mapped_column(unique=True)
    added_at: Mapped[datetime]


class ProviderKeyRow(DefaultBase):
    """Row of the key of one cloud provider of models that one account saved.

    :ivar account_id: Account that saved the key, whose deletion deletes the row.
    :ivar provider: The provider the key is of.
    :ivar sealed_key: The key encrypted by the repository, a token of Fernet that holds the key only for the secret of
                      the application it was written with.
    """

    __tablename__ = PROVIDER_KEYS_TABLE

    account_id: Mapped[UUID] = mapped_column(
        ForeignKey(AccountTable.__table__.c.id, ondelete=CASCADE), primary_key=True
    )
    provider: Mapped[ModelProvider] = mapped_column(enum_by_value(ModelProvider), primary_key=True)
    sealed_key: Mapped[str]
