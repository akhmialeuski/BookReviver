"""Who may work on what: the one place that opens a book for the signed-in account.

The services, the domain and the jobs never check an owner. Every route of the API is mounted under a router whose
dependency is :func:`access`, so a request without a session is refused before any route runs. A route that works on a
book, lists the account's books or creates a record the account then owns declares ``access: AccessDep`` and asks the
:class:`Access` it gets. The recipe profiles live in the book, so whoever may open the book may work on its profiles.

A route of one book declares ``book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]`` in place, so that
ruff sees the path parameter, and opens the book with ``await access.book(book_id)``, which prepares it through
``BookOpening`` and makes it the one book the account works on in :class:`WorkingBooks`. Listing the library lets go of
that book, as the account goes back to it, and each book the library only shows is let go of once it is read.
FastAPI resolves a dependency once per request, so the guard, ``fresh_book`` and the route share one :class:`Access`,
which reads the library entry of a book once and checks its owner once.
"""

from typing import TYPE_CHECKING, Annotated, Final
from uuid import UUID

from dishka.integrations.fastapi import FromDishka, inject
from fastapi import Depends
from fastapi_users.models import UserProtocol

from bookreviver.api.auth import signed_in_user
from bookreviver.core.book import Book
from bookreviver.domain.accounts import Actor
from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.ids import AccountId
from bookreviver.ports.persistence import CatalogueDatabase
from bookreviver.services.book_opening import BookOpening

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    from bookreviver.domain.ids import BookDirectoryName, BookId
    from bookreviver.domain.library import LibraryEntry
    from bookreviver.domain.slices import Slice, SliceRequest

BOOK_ID_DESCRIPTION: Final = 'Identifier of the book'


class WorkingBooks:
    """The one book each signed-in account works on, so a book the user left holds no connection. Built once.

    Opening a book makes it the book of the account and lets go of the one it worked on before, and going back to the
    library lets go of it too. A book the library only shows is let go of as soon as it is read, unless an account
    works on it. A job of a book the user left keeps the book open until it ends, and nothing of it is cancelled.
    """

    def __init__(self) -> None:
        """Start with no account working on a book."""
        self._working: dict[AccountId, Book] = {}

    async def open(self, actor: Actor, book: Book) -> None:
        """Make the book the one the account works on, and let go of the book it worked on before.

        :param actor: The account that opens the book.
        :type actor: Actor
        :param book: The book, of that account.
        :type book: Book
        """
        left = self._working.get(actor.account_id)
        self._working[actor.account_id] = book
        if left is not None and left != book:
            await left.release()

    async def leave(self, actor: Actor, *, shown: Collection[BookDirectoryName]) -> None:
        """Let go of the book the account worked on, as it goes back to its library.

        A book the library shows is let go of once it is read to show, so it is not let go of here as well, which would
        close it only for that read to open it again.

        :param actor: The account.
        :type actor: Actor
        :param shown: The books the library shows the account, by the name of their directory.
        :type shown: Collection[BookDirectoryName]
        """
        left = self._working.pop(actor.account_id, None)
        if left is not None and left.dir_name not in shown:
            await left.release()

    async def glance[T](self, book: Book, read: Callable[[Book], Awaitable[T]]) -> T:
        """Read a book the library shows, and let go of it after, unless an account works on it.

        :param book: The book.
        :type book: Book
        :param read: What is read of the book.
        :type read: Callable[[Book], Awaitable[T]]
        :returns: What the read returns.
        :rtype: T
        """
        try:
            return await read(book)
        finally:
            if book not in self._working.values():
                await book.release()


class Access:
    """The one place the API decides who may work on what, for the signed-in account of one request.

    A book is opened here and nowhere else: the library entry is read from the catalogue, its owner is compared with
    the account of the request, and a book of another account answers like a missing one, so the identifiers of other
    accounts cannot be probed. What was opened is kept, so a request that asks for the same book twice reads the entry
    once.
    """

    def __init__(self, actor: Actor, catalogue: CatalogueDatabase, opening: BookOpening, working: WorkingBooks) -> None:
        """Keep the account of the request, the catalogue its library is read from and the books of the application.

        :param actor: The signed-in account.
        :type actor: Actor
        :param catalogue: Catalogue database of the request.
        :type catalogue: CatalogueDatabase
        :param opening: The opening of the books of the application, which prepares a book before its first use.
        :type opening: BookOpening
        :param working: The one book each account works on.
        :type working: WorkingBooks
        """
        self._actor = actor
        self._catalogue = catalogue
        self._opening = opening
        self._working = working
        self._opened: dict[BookId, Book] = {}

    @property
    def actor(self) -> Actor:
        """The signed-in account, for a use case that creates a record it then owns.

        :returns: The signed-in account.
        :rtype: Actor
        """
        return self._actor

    async def book(self, book_id: BookId) -> Book:
        """Open a book of the signed-in account, as the one book it works on.

        :param book_id: Identifier of the book, from the path.
        :type book_id: BookId
        :returns: The open book, prepared for its first use in the process.
        :rtype: Book
        :raises NotFoundError: If the library has no such book, or the book belongs to another account.
        :raises BookTooNewError: If the book is of a newer release.
        """
        if (opened := self._opened.get(book_id)) is not None:
            return opened
        entry = await self._catalogue.read(lambda repos: repos.library.get(book_id))
        if entry.owner_id != self._actor.account_id:
            raise NotFoundError(book_id)
        book = Book(entry.directory)
        await self._opening.prepare(book)
        await self._working.open(self._actor, book)
        return self._opened.setdefault(book_id, book)

    async def books(self, request: SliceRequest) -> Slice[LibraryEntry]:
        """Read the window of the library entries of the signed-in account's books, the latest added first.

        The account goes back to its library, so the book it worked on is let go of. A route reads the book of an entry
        with ``glance``, and takes the identifier of the book from the entry.

        :param request: The window to read.
        :type request: SliceRequest
        :returns: The entries of the window, and the number of all the account's books.
        :rtype: Slice[LibraryEntry]
        """
        window = await self._catalogue.read(lambda repos: repos.library.list_for_owner(self._actor.account_id, request))
        await self._working.leave(self._actor, shown={entry.directory for entry in window.items})
        return window

    async def glance[T](self, entry: LibraryEntry, read: Callable[[Book], Awaitable[T]]) -> T:
        """Read the book of an entry ``books`` listed, which is let go of after unless the account works on it.

        :param entry: An entry of the account's library.
        :type entry: LibraryEntry
        :param read: What is read of the book.
        :type read: Callable[[Book], Awaitable[T]]
        :returns: What the read returns.
        :rtype: T
        :raises BookTooNewError: If the book is of a newer release.
        """
        book = Book(entry.directory)
        await self._opening.prepare(book)
        return await self._working.glance(book, read)


@inject
def access(
    user: Annotated[UserProtocol[UUID], Depends(signed_in_user)],
    catalogue: FromDishka[CatalogueDatabase],
    opening: FromDishka[BookOpening],
    working: FromDishka[WorkingBooks],
) -> Access:
    """Build the access of the signed-in account for the request.

    :param user: The signed-in, active, verified user that ``signed_in_user`` resolves to.
    :type user: UserProtocol[UUID]
    :param catalogue: Catalogue database of the request.
    :type catalogue: CatalogueDatabase
    :param opening: The opening of the books of the application.
    :type opening: BookOpening
    :param working: The one book each account works on.
    :type working: WorkingBooks
    :returns: The access whose library is the catalogue of the request.
    :rtype: Access
    """
    return Access(Actor(account_id=AccountId(user.id)), catalogue, opening, working)


AccessDep = Annotated[Access, Depends(access)]
