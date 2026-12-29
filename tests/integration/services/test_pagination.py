"""Tests for the pagination of a stored book where a read sees an earlier write: labels, recompute, events, a race."""

from typing import TYPE_CHECKING

import anyio
import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.books import BookResource
from bookreviver.domain.changes import PageChanges
from bookreviver.domain.errors import ConflictError, NotFoundError, ReversedRangeError
from bookreviver.domain.page_label_rules import ROMAN_MAX, LabelStyle
from bookreviver.domain.pages import NewPage, NewPageOrigin, PageAnchor, PageKind
from bookreviver.domain.pagination import NumberDisplay, NumberedPage, PageNumbering
from bookreviver.domain.sides import Side
from bookreviver.services.page_labels import PageLabels
from tests.harness.adapters.imports import stored_book, stored_sections
from tests.harness.builders.domain import new_account_id
from tests.harness.builders.pagination import FIRST_NUMBER, HAND_WRITTEN, LAYOUT, PLATES, make_section_draft
from tests.harness.builders.seeding import BookLayout, ensure_account, seed_book
from tests.harness.concurrency.book_hold import hold_book_in_thread

if TYPE_CHECKING:
    from collections.abc import Callable

    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.services.pages import PageService
    from bookreviver.services.pagination import PaginationService
    from tests.harness.adapters.database import CatalogueDatabaseFactory, LocatedBookDatabases
    from tests.harness.adapters.page_writes import PageWrites
    from tests.harness.adapters.recording_events import RecordingEventBus
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

# The Roman labels the second, third and fourth page of a book get
ROMAN_2: str = 'ii'
ROMAN_3: str = 'iii'
ROMAN_4: str = 'iv'
SECTION_NAME: str = 'Text'
STALE_LABEL: str = 'old'
NOTES: str = 'Library stamp'
PLATE_PREFIX: str = 'Plate '
FIRST_PLATE: str = 'Plate 1'
TEXT: PageKind = PageKind.TEXT
# The ways a page is moved, alone or as a group of one
MOVE_ARGUMENT: str = 'how'
ONE_PAGE: str = 'one-page'
GROUP: str = 'group'


async def _labels_on_read(book_id: BookId, pages: list[Page], *, databases: LocatedBookDatabases) -> list[str]:
    """Read the labels pages show, as the sections and the manual labels committed give them on read.

    :param book_id: Identifier of the book of the pages.
    :type book_id: BookId
    :param pages: Pages to read the labels of.
    :type pages: list[Page]
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    :returns: The label of each page, in the order given.
    :rtype: list[str]
    """

    def read(repos: BookRepositories) -> list[str]:
        """Read the pages as they are stored and number them.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :returns: The label of each page, in the order given.
        :rtype: list[str]
        """
        stored = repos.pages.list_by_ids([page.id for page in pages])
        labels = PageLabels.numbering(repos, stored).labels
        return [labels[page.id] for page in pages]

    return await databases.open(book_id).read(read)


class TestSections:
    """Tests for the sections of PaginationService and the labels they give."""

    async def test_roman_front_matter_is_followed_by_arabic_text_from_one(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_book_changes: RecordingEventBus,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the preface is numbered in Roman numerals, the text starts at 1, and each section is one change.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(5),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages

        fx_book_changes.published.clear()
        await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[0], style=LabelStyle.ROMAN_LOWER)
        )
        expect(
            await _labels_on_read(book_id, pages, databases=fx_open_book.databases)
            == ['i', ROMAN_2, ROMAN_3, ROMAN_4, 'v']
        )
        await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[2]))

        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['i', ROMAN_2, '1', '2', '3'])
        expect([BookResource.PAGES in parts for parts in fx_book_changes.changed_parts()] == [True, True])
        assert_expectations()

    async def test_removing_a_section_gives_its_pages_to_the_section_before_it(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the pages of a removed section fall to the one before it, and to no number when none is left.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(4),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        preface = await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[0], style=LabelStyle.ROMAN_LOWER)
        )
        body = await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[2]))

        await fx_pagination().remove(fx_open_book(fx_actor, book_id), body.id)
        expect(
            await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['i', ROMAN_2, ROMAN_3, ROMAN_4]
        )
        await fx_pagination().remove(fx_open_book(fx_actor, book_id), preface.id)

        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == [''] * len(pages))
        expect(await stored_sections(book_id, databases=fx_open_book.databases) == [])
        assert_expectations()

    async def test_updating_a_section_changes_its_first_page_and_its_rule(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a section moved to another page and given another first number renumbers the pages around it.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(5),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[0], style=LabelStyle.ROMAN_LOWER)
        )
        body = await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[2]))

        updated = await fx_pagination().update(
            fx_open_book(fx_actor, book_id), body.id, make_section_draft(pages[3], start=5, name=SECTION_NAME)
        )

        expect(
            await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['i', ROMAN_2, ROMAN_3, '5', '6']
        )
        expect(
            (updated.id, updated.first_page_id, updated.start, updated.name) == (body.id, pages[3].id, 5, SECTION_NAME)
        )
        assert_expectations()

    async def test_a_section_cannot_be_made_from_a_page_or_book_that_is_not_the_actors(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_database: SqlDatabase,
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a page of another book and a book of another account are both answered not found.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_database: Database of the test.
        :type fx_database: SqlDatabase
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(2),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages

        owner = evolve(fx_actor, account_id=new_account_id())
        await ensure_account(fx_database, owner.account_id)
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(1),
            owner=owner.account_id,
            databases=fx_open_book.databases,
        )
        stranger, strangers_pages = seeded.book_id, seeded.pages

        own = await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[0]))

        with pytest.raises(NotFoundError):
            await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(strangers_pages[0]))
        with pytest.raises(NotFoundError):
            await fx_pagination().add(fx_open_book(fx_actor, stranger), make_section_draft(pages[0]))
        with pytest.raises(NotFoundError):
            await fx_pagination().update(fx_open_book(fx_actor, stranger), own.id, make_section_draft(pages[1]))
        with pytest.raises(NotFoundError):
            await fx_pagination().remove(fx_open_book(fx_actor, stranger), own.id)

        assert await stored_sections(book_id, databases=fx_open_book.databases) == [own]

    async def test_numbers_past_the_roman_limit_conflict_and_store_nothing(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a section that runs on to 4000 in Roman numerals is refused, and its sections and labels are not stored.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(3),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages

        with pytest.raises(ConflictError, match=str(ROMAN_MAX + 1)):
            await fx_pagination().add(
                fx_open_book(fx_actor, book_id),
                make_section_draft(pages[0], style=LabelStyle.ROMAN_UPPER, start=ROMAN_MAX - 1),
            )

        expect(await stored_sections(book_id, databases=fx_open_book.databases) == [])
        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == [''] * len(pages))
        assert_expectations()

    async def test_an_update_or_a_removal_past_the_roman_limit_conflicts_and_stores_nothing(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a change that leaves a Roman section numbering a page 4000 is refused, and the sections stay as stored.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(4),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        book = fx_open_book(fx_actor, book_id)
        body = await fx_pagination().add(book, make_section_draft(pages[2]))
        front = await fx_pagination().add(
            book, make_section_draft(pages[0], style=LabelStyle.ROMAN_UPPER, start=ROMAN_MAX - 1)
        )

        with pytest.raises(ConflictError, match=str(ROMAN_MAX + 1)):
            await fx_pagination().remove(book, body.id)

        with pytest.raises(ConflictError, match=str(ROMAN_MAX + 1)):
            await fx_pagination().update(
                book, front.id, make_section_draft(pages[0], style=LabelStyle.ROMAN_UPPER, start=ROMAN_MAX)
            )

        assert await stored_sections(book_id, databases=fx_open_book.databases) == [body, front]


class TestNumberPages:
    """Tests for PaginationService.number() and preview_numbers(), which make sections from a range of pages."""

    async def test_pages_after_the_range_are_closed_with_a_section_that_does_not_count(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_page_writes: PageWrites,
        fx_actor: Actor,
        fx_book_changes: RecordingEventBus,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a range in the middle leaves the pages outside it alone, and only the pages it numbers are written.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_page_writes: Record of the pages the page repository writes.
        :type fx_page_writes: PageWrites
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_open_book.catalogue(),
            BookLayout.of_kinds(*LAYOUT, manual_label=STALE_LABEL),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        fx_page_writes.start()

        fx_book_changes.published.clear()
        await fx_pagination().number(
            fx_open_book(fx_actor, book_id),
            PageNumbering(first_page_id=pages[2].id, last_page_id=pages[4].id, style=LabelStyle.ARABIC),
        )

        expect(
            await _labels_on_read(book_id, pages, databases=fx_open_book.databases)
            == [STALE_LABEL, STALE_LABEL, '1', '2', '3', STALE_LABEL, STALE_LABEL]
        )
        expect(fx_page_writes.page_ids == {pages[2].id, pages[3].id, pages[4].id})
        expect([BookResource.PAGES in parts for parts in fx_book_changes.changed_parts()] == [True])
        by_page = {
            section.first_page_id: section
            for section in await stored_sections(book_id, databases=fx_open_book.databases)
        }
        closing = by_page[pages[5].id]
        expect(set(by_page) == {pages[2].id, pages[5].id})
        expect(
            (closing.display, closing.style, closing.kinds) == (NumberDisplay.NOT_COUNTED, LabelStyle.NONE, frozenset())
        )
        assert_expectations()

    async def test_range_that_runs_backwards_conflicts_and_changes_nothing(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_book_changes: RecordingEventBus,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a first page after the last page is a conflict, and no section, label or event comes of it.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_kinds(*LAYOUT, manual_label=STALE_LABEL),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages

        fx_book_changes.published.clear()
        with pytest.raises(ReversedRangeError, match='from a later page to an earlier one'):
            await fx_pagination().number(
                fx_open_book(fx_actor, book_id),
                PageNumbering(first_page_id=pages[4].id, last_page_id=pages[1].id, style=LabelStyle.ARABIC),
            )

        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == [STALE_LABEL] * len(pages))
        expect(
            (await stored_sections(book_id, databases=fx_open_book.databases), fx_book_changes.published) == ([], [])
        )
        assert_expectations()

    async def test_the_preview_gives_the_labels_the_numbering_stores_and_writes_nothing(
        self,
        fx_pagination: Callable[[], PaginationService],
        fx_page_writes: PageWrites,
        fx_actor: Actor,
        fx_book_changes: RecordingEventBus,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the preview lists the pages the numbering numbers with the labels it then writes.

        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_page_writes: Record of the pages the page repository writes.
        :type fx_page_writes: PageWrites
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_open_book.catalogue(),
            BookLayout.of_kinds(*LAYOUT, manual_label=STALE_LABEL),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        fx_page_writes.start()
        numbering = PageNumbering(
            first_page_id=pages[0].id,
            last_page_id=pages[-1].id,
            style=LabelStyle.ROMAN_LOWER,
            start=FIRST_NUMBER,
            skip_kinds=frozenset({PageKind.COVER, PageKind.PLATE}),
        )

        fx_book_changes.published.clear()
        previewed = await fx_pagination().preview_numbers(fx_open_book(fx_actor, book_id), numbering)
        expect(fx_page_writes.page_ids == set())
        expect(
            (await stored_sections(book_id, databases=fx_open_book.databases), fx_book_changes.published) == ([], [])
        )
        await fx_pagination().number(fx_open_book(fx_actor, book_id), numbering)

        counted = [pages[1], pages[2], pages[4], pages[6]]
        labels = await _labels_on_read(book_id, counted, databases=fx_open_book.databases)
        expect(
            previewed
            == [NumberedPage(page_id=page.id, label=label) for page, label in zip(counted, labels, strict=True)]
        )
        expect([item.label for item in previewed] == ['x', 'xi', 'xii', 'xiii'])
        assert_expectations()

    async def test_a_numbering_asked_after_a_page_is_labelled_waits_and_numbers_the_result(
        self,
        fx_catalogue: CatalogueDatabaseFactory,
        fx_page_writes: PageWrites,
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a numbering asked behind a change of a page waits for it, and then numbers the page as it was written.

        The book is held, the change of the label and the notes of the fifth page asks for it first and the numbering
        second. The numbering waits for the held book and drops the label of the page it finds afterwards, so the notes
        stay. A numbering that read the page before it waited would write the old page back over the notes.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_page_writes: Record of the pages the page repository writes.
        :type fx_page_writes: PageWrites
        :param fx_pagination: Function building the service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_kinds(*LAYOUT, manual_label=STALE_LABEL),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        numbering = PageNumbering(first_page_id=pages[2].id, last_page_id=pages[4].id, style=LabelStyle.ARABIC)
        fx_page_writes.start()

        def label_a_page(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Write a hand label and notes of the fifth page.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.pages.update(evolve(repos.pages.get(pages[4].id), manual_label=HAND_WRITTEN, notes=NOTES))

        async with anyio.create_task_group() as group, hold_book_in_thread(fx_open_book.databases.open(book_id)):
            group.start_soon(fx_open_book.databases.open(book_id).change, label_a_page)
            await anyio.wait_all_tasks_blocked()
            group.start_soon(fx_pagination().number, fx_open_book(fx_actor, book_id), numbering)
            await anyio.wait_all_tasks_blocked()
            expect(fx_page_writes.page_ids == set())

        # The numbering drops the hand label of the pages it counts, so it ran after the label was written
        stored = await fx_open_book.databases.open(book_id).read(lambda repos: repos.pages.get(pages[4].id))
        expect(stored.manual_label is None)
        expect(stored.notes == NOTES)
        assert_expectations()


class TestRecomputeInPageUseCases:
    """Tests for the labels that an insert, a delete, a move and an edit of pages recompute in their own transaction."""

    @staticmethod
    async def _numbered_book(
        pagination: Callable[[], PaginationService],
        stores: BookOpener,
        owner: Actor,
        count: int,
        **section: object,
    ) -> tuple[BookId, list[Page]]:
        """Commit a book of text pages that one section numbers from the first page, in Arabic numerals.

        :param pagination: Function building the pagination service for one request.
        :type pagination: Callable[[], PaginationService]
        :param stores: Opens the catalogue database to commit through, over a database that stores the account of the owner,
                       and the databases of the books.
        :type stores: BookOpener
        :param owner: Account owning the book.
        :type owner: Actor
        :param count: Number of pages.
        :type count: int
        :param section: Fields of the draft of the section other than its first page.
        :type section: object
        :returns: The book and its pages in book order, numbered.
        :rtype: tuple[BookRecord, list[Page]]
        """
        seeded = await seed_book(
            stores.catalogue(),
            BookLayout.of_placeholders(count),
            owner=owner.account_id,
            databases=stores.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        await pagination().add(stores(owner, book_id), make_section_draft(pages[0], **section))
        return book_id, pages

    async def test_a_page_added_in_the_middle_renumbers_the_pages_after_it(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_book_changes: RecordingEventBus,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a placeholder inserted before the third page takes its number, and the pages after it move on by one.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book_id, pages = await self._numbered_book(fx_pagination, fx_open_book, fx_actor, 4)
        fx_book_changes.published.clear()

        added = await fx_service().add(
            fx_open_book(fx_actor, book_id),
            NewPage(
                origin=NewPageOrigin.PLACEHOLDER,
                kind=TEXT,
                anchor=PageAnchor(page_id=pages[2].id, side=Side.BEFORE),
            ),
        )

        expect(added.label == '3')
        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['1', '2', '4', '5'])
        expect([BookResource.PAGES in parts for parts in fx_book_changes.changed_parts()] == [True])
        assert_expectations()

    async def test_a_page_added_with_a_label_keeps_it_and_still_counts(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a new page that is labelled by hand is an exception, and the pages after it move on by one.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book_id, pages = await self._numbered_book(fx_pagination, fx_open_book, fx_actor, 3)

        [added] = await fx_service().add_many(
            fx_open_book(fx_actor, book_id),
            [
                NewPage(
                    origin=NewPageOrigin.PLACEHOLDER,
                    kind=TEXT,
                    label=HAND_WRITTEN,
                    anchor=PageAnchor(page_id=pages[1].id, side=Side.AFTER),
                )
            ],
        )

        expect((added.label, added.page.manual_label) == (HAND_WRITTEN, HAND_WRITTEN))
        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['1', '2', '4'])
        assert_expectations()

    async def test_deleting_a_page_renumbers_the_pages_after_it(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_book_changes: RecordingEventBus,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the pages after a deleted page take the numbers it leaves free, and only the deletion is announced.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book_id, pages = await self._numbered_book(fx_pagination, fx_open_book, fx_actor, 4)
        fx_book_changes.published.clear()

        await fx_service().delete(fx_open_book(fx_actor, book_id), pages[1].id)

        expect(
            await _labels_on_read(book_id, [pages[0], pages[2], pages[3]], databases=fx_open_book.databases)
            == ['1', '2', '3']
        )
        expect([BookResource.PAGES in parts for parts in fx_book_changes.changed_parts()] == [True])
        assert_expectations()

    async def test_deleting_the_first_page_of_a_section_hands_the_section_to_the_next_page(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the section that started at a deleted page starts at the page after it, and keeps numbering.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(5),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[0], style=LabelStyle.ROMAN_LOWER)
        )
        body = await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[2]))

        await fx_service().delete(fx_open_book(fx_actor, book_id), pages[2].id)

        survivors = [pages[0], pages[1], pages[3], pages[4]]
        expect(await _labels_on_read(book_id, survivors, databases=fx_open_book.databases) == ['i', ROMAN_2, '1', '2'])
        sections = {section.id: section for section in await stored_sections(book_id, databases=fx_open_book.databases)}
        expect(sections[body.id].first_page_id == pages[3].id)
        assert_expectations()

    async def test_a_section_with_no_page_left_to_start_at_is_removed_with_the_last_page(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify deleting the last page removes the section that started there, and no other section.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(3),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        kept = await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[0]))
        await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[2], style=LabelStyle.ROMAN_LOWER)
        )

        await fx_service().delete(fx_open_book(fx_actor, book_id), pages[2].id)

        assert await stored_sections(book_id, databases=fx_open_book.databases) == [kept]

    async def test_a_section_handed_to_a_page_where_another_starts_gives_way_to_it(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a section whose first page is deleted just before the start of the next section is dropped.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(4),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages

        await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[0], style=LabelStyle.ROMAN_LOWER)
        )
        doomed = await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[2], start=FIRST_NUMBER)
        )
        body = await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[3]))

        await fx_service().delete(fx_open_book(fx_actor, book_id), pages[2].id)

        sections = {section.id: section for section in await stored_sections(book_id, databases=fx_open_book.databases)}
        expect(doomed.id not in sections)
        expect(sections[body.id].first_page_id == pages[3].id)
        expect(
            await _labels_on_read(book_id, [pages[0], pages[1], pages[3]], databases=fx_open_book.databases)
            == ['i', ROMAN_2, '1']
        )
        assert_expectations()

    async def test_moving_a_page_renumbers_the_pages_by_their_new_places_and_keeps_labels_by_hand(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_book_changes: RecordingEventBus,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a moved page takes the number of its new place, a label typed on another page stays, and one event follows.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_open_book.catalogue(),
            BookLayout.of_placeholders(5),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        await fx_open_book.databases.open(book_id).change(
            lambda repos, _book_record: repos.pages.update(evolve(pages[1], manual_label=HAND_WRITTEN)),
        )
        await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[0]))
        fx_book_changes.published.clear()

        moved = await fx_service().move(
            fx_open_book(fx_actor, book_id), pages[4].id, PageAnchor(page_id=pages[1].id, side=Side.BEFORE)
        )

        order = [pages[0], pages[4], pages[1], pages[2], pages[3]]
        expect(
            await _labels_on_read(book_id, order, databases=fx_open_book.databases)
            == ['1', '2', HAND_WRITTEN, '4', '5']
        )
        expect(moved.label == '2')
        expect([BookResource.PAGES in parts for parts in fx_book_changes.changed_parts()] == [True])
        assert_expectations()

    async def test_moving_a_group_of_pages_renumbers_the_book(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a run of pages moved to the front of a numbered book is numbered by its new place.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book_id, pages = await self._numbered_book(fx_pagination, fx_open_book, fx_actor, 4)

        await fx_service().move_group(
            fx_open_book(fx_actor, book_id),
            [pages[2].id, pages[3].id],
            PageAnchor(page_id=pages[0].id, side=Side.BEFORE),
        )

        # The section starts at the first page of the book once more, which is page 3 now, where it began at page 1
        assert await _labels_on_read(
            book_id, [pages[2], pages[3], pages[0], pages[1]], databases=fx_open_book.databases
        ) == [
            '',
            '',
            '1',
            '2',
        ]

    async def test_a_section_follows_its_first_page_when_the_page_moves(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the page a section starts at carries the start of the section to its new place.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(4),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[0], style=LabelStyle.ROMAN_LOWER)
        )
        await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[2]))

        await fx_service().move(
            fx_open_book(fx_actor, book_id), pages[2].id, PageAnchor(page_id=pages[3].id, side=Side.AFTER)
        )

        assert await _labels_on_read(
            book_id, [pages[0], pages[1], pages[3], pages[2]], databases=fx_open_book.databases
        ) == [
            'i',
            ROMAN_2,
            ROMAN_3,
            '1',
        ]

    @pytest.mark.parametrize(MOVE_ARGUMENT, [ONE_PAGE, GROUP])
    async def test_a_move_that_numbers_past_the_roman_limit_conflicts_and_moves_nothing(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_open_book: BookOpener,
        how: str,
    ) -> None:
        """Verify a move is checked against the sections it gives more pages to, and refused whole when one cannot count.

        The Roman section starts one short of its limit at the third of four pages, so the first page moved to the end
        would take the number past it.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        :param how: Whether the page is moved alone or as a group.
        :type how: str
        """
        seeded = await seed_book(
            fx_open_book.catalogue(),
            BookLayout.of_placeholders(4),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        await fx_pagination().add(
            fx_open_book(fx_actor, book_id),
            make_section_draft(pages[2], style=LabelStyle.ROMAN_UPPER, start=ROMAN_MAX - 1),
        )
        book, anchor = fx_open_book(fx_actor, book_id), PageAnchor(page_id=pages[3].id, side=Side.AFTER)

        service = fx_service()
        asked = (
            service.move(book, pages[0].id, anchor)
            if how == ONE_PAGE
            else service.move_group(book, [pages[0].id], anchor)
        )

        with pytest.raises(ConflictError, match=str(ROMAN_MAX + 1)):
            await asked

        stored = await stored_book(book_id, databases=fx_open_book.databases)
        assert [page.id for page in stored.pages] == [page.id for page in pages]

    async def test_a_page_of_a_kind_a_series_takes_follows_the_series_once_its_kind_changes(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a text page turned into a plate leaves the text count and takes the next number of the plates.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(4),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        await fx_pagination().add(fx_open_book(fx_actor, book_id), make_section_draft(pages[0]))
        await fx_pagination().add(
            fx_open_book(fx_actor, book_id), make_section_draft(pages[0], prefix=PLATE_PREFIX, kinds=PLATES)
        )

        updated = await fx_service().update(
            fx_open_book(fx_actor, book_id), pages[1].id, PageChanges(kind=PageKind.PLATE)
        )

        expect(updated.label == FIRST_PLATE)
        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['1', FIRST_PLATE, '2', '3'])
        assert_expectations()

    async def test_a_page_kept_out_of_the_book_takes_no_number(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify excluding a page empties its label and closes the gap, and bringing it back numbers it again.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book_id, pages = await self._numbered_book(fx_pagination, fx_open_book, fx_actor, 3)

        await fx_service().update(fx_open_book(fx_actor, book_id), pages[1].id, PageChanges(included=False))
        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['1', '', '2'])
        await fx_service().update(fx_open_book(fx_actor, book_id), pages[1].id, PageChanges(included=True))

        expect(await _labels_on_read(book_id, pages, databases=fx_open_book.databases) == ['1', '2', '3'])
        assert_expectations()

    async def test_a_typed_label_is_an_exception_and_clearing_it_gives_the_page_back_to_its_section(
        self,
        fx_service: Callable[[], PageService],
        fx_pagination: Callable[[], PaginationService],
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a label typed over a page stays through a renumbering, and clearing it restores the computed number.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_pagination: Function building the pagination service for one request.
        :type fx_pagination: Callable[[], PaginationService]
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book_id, pages = await self._numbered_book(fx_pagination, fx_open_book, fx_actor, 3)

        typed = await fx_service().update(fx_open_book(fx_actor, book_id), pages[1].id, PageChanges(label=HAND_WRITTEN))
        await fx_service().delete(fx_open_book(fx_actor, book_id), pages[0].id)
        expect((typed.label, typed.page.manual_label) == (HAND_WRITTEN, HAND_WRITTEN))
        expect(
            await _labels_on_read(book_id, [pages[1], pages[2]], databases=fx_open_book.databases)
            == [HAND_WRITTEN, '2']
        )
        cleared = await fx_service().update(fx_open_book(fx_actor, book_id), pages[1].id, PageChanges(label=''))

        expect((cleared.label, cleared.page.manual_label) == ('1', None))
        expect(await _labels_on_read(book_id, [pages[1], pages[2]], databases=fx_open_book.databases) == ['1', '2'])
        assert_expectations()

    async def test_a_book_without_sections_keeps_every_label_it_has(
        self,
        fx_service: Callable[[], PageService],
        fx_catalogue: CatalogueDatabaseFactory,
        fx_page_writes: PageWrites,
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify moves and deletions leave the labels of a book that has no section alone, and write only what they change.

        :param fx_service: Function building the page service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_page_writes: Record of the pages the page repository writes.
        :type fx_page_writes: PageWrites
        :param fx_actor: Account the services act for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        seeded = await seed_book(
            fx_catalogue(),
            BookLayout.of_placeholders(3, manual_label=STALE_LABEL),
            owner=fx_actor.account_id,
            databases=fx_open_book.databases,
        )
        book_id, pages = seeded.book_id, seeded.pages
        fx_page_writes.start()

        await fx_service().move(
            fx_open_book(fx_actor, book_id), pages[2].id, PageAnchor(page_id=pages[0].id, side=Side.BEFORE)
        )
        await fx_service().delete(fx_open_book(fx_actor, book_id), pages[1].id)

        expect(
            await _labels_on_read(book_id, [pages[0], pages[2]], databases=fx_open_book.databases) == [STALE_LABEL] * 2
        )
        expect(fx_page_writes.page_ids == {pages[2].id})
        assert_expectations()
