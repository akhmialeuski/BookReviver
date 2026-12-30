"""Contract of the persistence port for the pagination sections of a book, run against the SQL adapter.

The adapter keeps these promises: the order of a listing, the fields that survive the store, the foreign keys to the
book and to the page a section starts at, and the removal of a section with either.
"""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.ids import PageId
from bookreviver.domain.page_label_rules import LabelStyle
from bookreviver.domain.pages import PageKind
from bookreviver.domain.pagination import NumberDisplay
from tests.harness.builders.domain import make_page, make_record, make_section, new_account_id
from tests.harness.builders.seeding import BookLayout, seed_book, store_book

if TYPE_CHECKING:
    from bookreviver.domain.books import BookRecord
    from bookreviver.ports.persistence import BookRepositories
    from tests.contract.conftest import OwnerFactory
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

PREFACE_NAME: str = 'Preface'
PLATE_PREFIX: str = 'Plate '
FIRST_MINUTE: int = 1
SECOND_MINUTE: int = 2
THIRD_MINUTE: int = 3
THREE_PAGES: int = 3
# A book of three pages, which the sections start at
LAYOUT: BookLayout = BookLayout.of_placeholders(THREE_PAGES)
SECOND_PAGE: int = 1


class TestPaginationSectionRepository:
    """Tests for the pagination sections of the books."""

    async def test_sections_are_listed_in_the_order_they_were_made(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify a listing holds the sections of its book by their creation time, whatever order they were stored in.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        later = make_section(page=pages[SECOND_PAGE], minutes=THIRD_MINUTE)
        earlier = make_section(page=pages[0], minutes=FIRST_MINUTE)
        middle = make_section(page=pages[2], minutes=SECOND_MINUTE)
        await (
            fx_databases()
            .open(book_id)
            .change(lambda repos, _book_record: repos.pagination_sections.add_many([later, earlier, middle]))
        )
        listed = await fx_databases().open(book_id).read(lambda repos: repos.pagination_sections.list_all())
        assert listed == [earlier, middle, later]

    async def test_sections_of_another_book_are_left_out(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify a listing never holds the sections of another book.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        foreign_page = make_page()
        other_id = await store_book(
            fx_catalogue(), make_record(), foreign_page, owner=await fx_new_owner(), databases=fx_databases()
        )
        own = make_section(page=pages[0])
        await fx_databases().open(book_id).change(lambda repos, _book_record: repos.pagination_sections.add(own))
        await (
            fx_databases()
            .open(other_id)
            .change(lambda repos, _book_record: repos.pagination_sections.add(make_section(page=foreign_page)))
        )
        listed = await fx_databases().open(book_id).read(lambda repos: repos.pagination_sections.list_all())
        assert listed == [own]

    async def test_every_field_of_a_section_survives_the_store(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify the style, the first number, the prefix, the display and the kinds of a series read back unchanged.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        section = evolve(
            make_section(
                page=pages[SECOND_PAGE],
                style=LabelStyle.ROMAN_UPPER,
                display=NumberDisplay.COUNTED,
                kinds=frozenset({PageKind.PLATE, PageKind.FRONTISPIECE}),
            ),
            name=PREFACE_NAME,
            start=THREE_PAGES,
            prefix=PLATE_PREFIX,
        )
        await fx_databases().open(book_id).change(lambda repos, _book_record: repos.pagination_sections.add(section))
        assert (
            await fx_databases().open(book_id).read(lambda repos: repos.pagination_sections.get(section.id)) == section
        )

    async def test_a_section_is_replaced_whole(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify an update changes the page, the rule and the kinds of a section, and keeps its identifier.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        section = make_section(page=pages[0])
        changed = evolve(
            section,
            first_page_id=pages[SECOND_PAGE].id,
            style=LabelStyle.ALPHA_LOWER,
            display=NumberDisplay.NOT_COUNTED,
            kinds=frozenset({PageKind.BLANK}),
        )

        def add_and_update(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Add the section and replace it with the changed one.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.pagination_sections.add(section)
            repos.pagination_sections.update(changed)

        await fx_databases().open(book_id).change(add_and_update)
        listed = await fx_databases().open(book_id).read(lambda repos: repos.pagination_sections.list_all())
        assert listed == [changed]

    async def test_a_section_needs_its_first_page(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Reject a section whose first page is not stored.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        section = make_section(page=pages[0])
        orphan = evolve(section, first_page_id=PageId(new_account_id()))
        with pytest.raises(NotFoundError):
            await fx_databases().open(book_id).change(lambda repos, _book_record: repos.pagination_sections.add(orphan))

    async def test_deleting_the_first_page_deletes_the_section(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify a section goes with the page it starts at, and the sections of other pages stay.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        doomed, kept = make_section(page=pages[0]), make_section(page=pages[SECOND_PAGE], minutes=FIRST_MINUTE)
        await (
            fx_databases()
            .open(book_id)
            .change(lambda repos, _book_record: repos.pagination_sections.add_many([doomed, kept]))
        )
        await fx_databases().open(book_id).change(lambda repos, _book_record: repos.pages.delete(pages[0].id))
        listed = await fx_databases().open(book_id).read(lambda repos: repos.pagination_sections.list_all())
        assert listed == [kept]

    async def test_deleting_the_book_deletes_its_sections(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify the sections go with their book.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        section = make_section(page=pages[0])
        await fx_databases().open(book_id).change(lambda repos, _book_record: repos.pagination_sections.add(section))
        await fx_databases().delete_book(book_id)
        with pytest.raises(NotFoundError):
            await fx_databases().open(book_id).read(lambda repos: repos.pagination_sections.get(section.id))

    async def test_a_section_is_removed_by_its_identifier(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify a deleted section is gone and deleting it again reports it missing.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book_id, pages = seeded.book_id, seeded.pages
        section = make_section(page=pages[0])
        await fx_databases().open(book_id).change(lambda repos, _book_record: repos.pagination_sections.add(section))
        await (
            fx_databases()
            .open(book_id)
            .change(lambda repos, _book_record: repos.pagination_sections.delete(section.id))
        )
        assert await fx_databases().open(book_id).read(lambda repos: repos.pagination_sections.list_all()) == []
        with pytest.raises(NotFoundError):
            await (
                fx_databases()
                .open(book_id)
                .change(lambda repos, _book_record: repos.pagination_sections.delete(section.id))
            )

    async def test_a_book_has_sections_once_one_is_stored(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify a book answers that it has no section until one is stored, whatever another book holds.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        owner = await fx_new_owner()
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=owner, databases=fx_databases())
        other = await seed_book(fx_catalogue(), LAYOUT, owner=owner, databases=fx_databases())
        await (
            fx_databases()
            .open(other.book_id)
            .change(lambda repos, _book_record: repos.pagination_sections.add(make_section(page=other.pages[0])))
        )
        book = fx_databases().open(seeded.book_id)

        before = await book.read(lambda repos: repos.pagination_sections.has_any())
        await book.change(lambda repos, _book_record: repos.pagination_sections.add(make_section(page=seeded.pages[0])))
        after = await book.read(lambda repos: repos.pagination_sections.has_any())

        expect((before, after) == (False, True))
        assert_expectations()

    async def test_the_kinds_of_the_series_are_those_some_series_takes(
        self, fx_catalogue: CatalogueDatabaseFactory, fx_new_owner: OwnerFactory, fx_databases: BookDatabasesFactory
    ) -> None:
        """Verify the kinds a book's series take are gathered from every series, and a section of the flow adds none.

        :param fx_catalogue: Function opening a new catalogue database over the database of the test.
        :type fx_catalogue: CatalogueDatabaseFactory
        :param fx_new_owner: Function creating an account the database accepts as an owner.
        :type fx_new_owner: OwnerFactory
        :param fx_databases: Function opening a new opener of the databases of the books of the test.
        :type fx_databases: BookDatabasesFactory
        """
        seeded = await seed_book(fx_catalogue(), LAYOUT, owner=await fx_new_owner(), databases=fx_databases())
        book = fx_databases().open(seeded.book_id)
        flow = make_section(page=seeded.pages[0])
        plates = make_section(page=seeded.pages[SECOND_PAGE], kinds=frozenset({PageKind.PLATE}), minutes=FIRST_MINUTE)
        covers = make_section(
            page=seeded.pages[2], kinds=frozenset({PageKind.COVER, PageKind.PLATE}), minutes=SECOND_MINUTE
        )

        await book.change(lambda repos, _book_record: repos.pagination_sections.add(flow))
        of_the_flow = await book.read(lambda repos: repos.pagination_sections.series_kinds())
        await book.change(lambda repos, _book_record: repos.pagination_sections.add_many([plates, covers]))
        of_the_series = await book.read(lambda repos: repos.pagination_sections.series_kinds())

        expect(of_the_flow == frozenset())
        expect(of_the_series == {PageKind.PLATE, PageKind.COVER})
        assert_expectations()
