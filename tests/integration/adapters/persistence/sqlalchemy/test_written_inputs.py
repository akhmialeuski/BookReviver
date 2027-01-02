"""Tests for what a change of a book tells the upkeep it wrote of the things the stages of the pages read."""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from attrs import evolve

from bookreviver.adapters.persistence.sqlalchemy.changes import PART_OF_TABLE
from bookreviver.adapters.persistence.sqlalchemy.tables import RecipeRow
from bookreviver.domain.pages import ContentType, RecipeKind
from bookreviver.domain.stages import PageStageKey, Stage, WrittenInputs
from bookreviver.domain.versions import ProcessorRef
from tests.harness.builders.domain import (
    EPOCH,
    make_page,
    make_page_stage,
    make_page_step_state,
    make_page_version,
    make_recipe,
    make_record,
    make_step_values,
    new_account_id,
)
from tests.harness.builders.seeding import commit_record

if TYPE_CHECKING:
    from collections.abc import Callable

    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory, LocatedBookDatabases

pytestmark = pytest.mark.anyio

type Work = Callable[[BookRepositories, BookRecord], object]

NOTHING: WrittenInputs = WrittenInputs(page_ids=frozenset(), moved_from=None, book=False)
WHOLE_BOOK: WrittenInputs = evolve(NOTHING, book=True)
# The places of the three pages of the book of the tests, and a place between the last two
ORDER_KEYS: tuple[str, ...] = ('a0', 'a1', 'a2')
BETWEEN_THE_LAST_TWO: str = 'a1V'
LATER: datetime = EPOCH + timedelta(hours=1)
# The table of the recipes, which a test leaves out of the parts of the book
RECIPES: str = RecipeRow.__tablename__


class WatchedBook:
    """A book of three pages whose changes hand what they wrote to an upkeep that only keeps it.

    :ivar pages: The pages of the book, in book order.
    :ivar handed: What each change handed the upkeep, in the order of the changes.
    """

    def __init__(self, databases: LocatedBookDatabases, book_id: BookId, pages: list[Page]) -> None:
        """Hold the databases of the test, the book and its pages.

        :param databases: Opens the database of the book, whose upkeep is ``keep`` once the databases are given it.
        :type databases: LocatedBookDatabases
        :param book_id: Identifier of the book.
        :type book_id: BookId
        :param pages: The pages of the book.
        :type pages: list[Page]
        """
        self._databases = databases
        self._book_id = book_id
        self.pages = pages
        self.handed: list[WrittenInputs] = []

    def keep(self, _repos: BookRepositories, written: WrittenInputs) -> None:
        """Keep what a change wrote, as the upkeep of the book is handed it.

        :param _repos: Repositories of the transaction of the change, which this upkeep does not read.
        :type _repos: BookRepositories
        :param written: What the change wrote of the things the stages of the pages read.
        :type written: WrittenInputs
        """
        self.handed.append(written)

    async def wrote(self, work: Work) -> WrittenInputs:
        """Run a work as one change of the book, and give what the change handed the upkeep.

        :param work: The work of the change.
        :type work: Work
        :returns: What the change wrote of the things the stages of the pages read.
        :rtype: WrittenInputs
        """
        await self._databases.open(self._book_id).change(work)
        return self.handed[-1]


@pytest.fixture
async def fx_watched(
    fx_database: SqlDatabase, fx_catalogue: CatalogueDatabaseFactory, fx_databases: BookDatabasesFactory
) -> WatchedBook:
    """Commit a book of three pages, each with a version, and watch what its later changes hand the upkeep.

    :param fx_database: Database of the test, holding no book yet.
    :type fx_database: SqlDatabase
    :param fx_catalogue: Function opening a new catalogue database over the database of the test.
    :type fx_catalogue: CatalogueDatabaseFactory
    :param fx_databases: Function opening a new opener of the databases of the books of the test.
    :type fx_databases: BookDatabasesFactory
    :returns: The watched book.
    :rtype: WatchedBook
    """
    pages = [make_page(order_key=key) for key in ORDER_KEYS]
    databases = fx_databases()
    book_id = await commit_record(
        fx_database, fx_catalogue(), make_record(), *pages, owner=new_account_id(), databases=databases
    )
    watched = WatchedBook(databases, book_id, pages)
    databases.keep_with(watched.keep)
    return watched


class TestWrittenInputs:
    """Tests for ``WrittenInputs`` as the database of a book finds it from the rows a change wrote."""

    async def test_a_change_that_writes_nothing_names_nothing(self, fx_watched: WatchedBook) -> None:
        """Verify the upkeep is handed an empty value by a change whose work only reads.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        written = await fx_watched.wrote(lambda repos, _book_record: repos.pages.list_all())
        assert (written, written.nothing) == (NOTHING, True)

    async def test_a_note_and_a_label_of_a_page_are_no_input_of_a_stage(self, fx_watched: WatchedBook) -> None:
        """Verify a page whose note and label change is not named, since no stage reads either.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        noted = evolve(fx_watched.pages[0], notes='Torn corner', manual_label='iv')
        assert await fx_watched.wrote(lambda repos, _book_record: repos.pages.update(noted)) == NOTHING

    async def test_the_group_of_a_page_names_the_page(self, fx_watched: WatchedBook) -> None:
        """Verify a page that joins a group is named, since the values of the group reach its stages.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        grouped = evolve(fx_watched.pages[1], group_label='Plates')
        written = await fx_watched.wrote(lambda repos, _book_record: repos.pages.update(grouped))
        assert written == evolve(NOTHING, page_ids=frozenset({grouped.id}))

    async def test_what_a_page_keeps_for_a_step_names_the_page(self, fx_watched: WatchedBook) -> None:
        """Verify a state of a step saved for a page names that page and no other.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        page = fx_watched.pages[2]
        state = make_page_step_state(page_id=page.id)
        written = await fx_watched.wrote(lambda repos, _book_record: repos.page_step_states.save(state))
        assert written == evolve(NOTHING, page_ids=frozenset({page.id}))

    async def test_a_stage_record_that_is_saved_and_one_that_is_deleted_name_their_pages(
        self, fx_watched: WatchedBook
    ) -> None:
        """Verify the page of a record is named when the record is written and when it is removed.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        page = fx_watched.pages[0]
        record = make_page_stage(page_id=page.id)
        saved = await fx_watched.wrote(lambda repos, _book_record: repos.page_stages.save(record))
        deleted = await fx_watched.wrote(
            lambda repos, _book_record: repos.page_stages.delete(PageStageKey(page.id, Stage.GEOMETRY))
        )
        named = evolve(NOTHING, page_ids=frozenset({page.id}))
        assert (saved, deleted) == (named, named)

    async def test_a_page_that_moves_names_the_lower_of_its_places(self, fx_watched: WatchedBook) -> None:
        """Verify a page moved towards the end names the place it left, from which the pages may have turned over.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        moved = evolve(fx_watched.pages[0], order_key=BETWEEN_THE_LAST_TWO)
        written = await fx_watched.wrote(lambda repos, _book_record: repos.pages.update(moved))
        assert written == evolve(NOTHING, moved_from=ORDER_KEYS[0])

    async def test_a_page_that_is_deleted_names_itself_and_its_place(self, fx_watched: WatchedBook) -> None:
        """Verify a deleted page names the place the pages after it move up from.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        page = fx_watched.pages[1]
        written = await fx_watched.wrote(lambda repos, _book_record: repos.pages.delete(page.id))
        assert written == WrittenInputs(page_ids=frozenset({page.id}), moved_from=ORDER_KEYS[1], book=False)

    async def test_a_page_that_is_added_names_itself_and_its_place(self, fx_watched: WatchedBook) -> None:
        """Verify a new page names the place the pages after it move down from.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        page = make_page(order_key=BETWEEN_THE_LAST_TWO)
        written = await fx_watched.wrote(lambda repos, _book_record: repos.pages.add(page))
        assert written == WrittenInputs(page_ids=frozenset({page.id}), moved_from=BETWEEN_THE_LAST_TWO, book=False)

    async def test_a_recipe_and_a_value_of_a_part_of_the_book_say_the_whole_book(self, fx_watched: WatchedBook) -> None:
        """Verify a recipe that is added and a value of the even pages each reach every page.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        recipe = await fx_watched.wrote(lambda repos, _book_record: repos.recipes.add(make_recipe()))
        value = await fx_watched.wrote(lambda repos, _book_record: repos.step_values.save(make_step_values()))
        assert (recipe, value) == (WHOLE_BOOK, WHOLE_BOOK)

    async def test_the_processors_the_book_was_checked_against_say_the_whole_book(
        self, fx_watched: WatchedBook
    ) -> None:
        """Verify the record of the book says the whole book when its checked processors change, and not otherwise.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        installed = frozenset({ProcessorRef(key='geometry.deskew', version='2')})
        checked = await fx_watched.wrote(
            lambda repos, book_record: repos.book_record.update(evolve(book_record, checked_processors=installed))
        )
        touched = await fx_watched.wrote(
            lambda repos, book_record: repos.book_record.update(evolve(book_record, updated_at=LATER))
        )
        assert (checked, touched) == (evolve(WHOLE_BOOK, processors_changed=True), NOTHING)

    async def test_versions_deleted_by_one_statement_say_the_whole_book(self, fx_watched: WatchedBook) -> None:
        """Verify a delete that does not name its pages is taken to reach any page, since it may empty a record.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        version = make_page_version(page_id=fx_watched.pages[0].id)
        added = await fx_watched.wrote(lambda repos, _book_record: repos.page_versions.add(version))
        deleted = await fx_watched.wrote(lambda repos, _book_record: repos.page_versions.delete_many([version.id]))
        assert (added, deleted) == (evolve(NOTHING, page_ids=frozenset({version.page_id})), WHOLE_BOOK)

    async def test_what_the_book_gave_a_version_names_its_page_and_its_comment_does_not(
        self, fx_watched: WatchedBook
    ) -> None:
        """Verify a version written again with other fields by the book names its page, which a comment does not.

        :param fx_watched: A book whose changes are watched.
        :type fx_watched: WatchedBook
        """
        version = make_page_version(page_id=fx_watched.pages[0].id)
        await fx_watched.wrote(lambda repos, _book_record: repos.page_versions.add(version))
        given = await fx_watched.wrote(
            lambda repos, _book_record: repos.page_versions.update(evolve(version, book={'page_width': 1}))
        )
        noted = await fx_watched.wrote(
            lambda repos, _book_record: repos.page_versions.update(
                evolve(version, book={'page_width': 1}, comment='looked at')
            )
        )
        assert (given, noted) == (evolve(NOTHING, page_ids=frozenset({version.page_id})), NOTHING)

    async def test_whether_the_user_set_what_a_page_shows_names_the_page(self, fx_watched: WatchedBook) -> None:
        """Verify the page is named when only the mark of the hand changes, since the recipe of a plate follows it.

        :param fx_watched: The watched book of the test.
        :type fx_watched: WatchedBook
        """
        by_hand = evolve(fx_watched.pages[0], content_type=ContentType.TEXT, content_by_hand=True)
        detected = evolve(by_hand, content_by_hand=False)
        await fx_watched.wrote(lambda repos, _book_record: repos.pages.update(detected))
        written = await fx_watched.wrote(lambda repos, _book_record: repos.pages.update(by_hand))
        assert written == evolve(NOTHING, page_ids=frozenset({by_hand.id}))


class TestWrittenParts:
    """Tests for the parts of a book a change finds from the tables it wrote."""

    async def test_a_write_of_a_table_that_holds_no_known_part_fails_and_names_the_table(
        self, fx_watched: WatchedBook
    ) -> None:
        """Verify a table left out of both lists of the parts fails its first write instead of announcing nothing.

        :param fx_watched: The book of three pages whose changes are watched.
        :type fx_watched: WatchedBook
        """
        unlisted = {table: part for table, part in PART_OF_TABLE.items() if table != RECIPES}

        with patch.dict(PART_OF_TABLE, unlisted, clear=True), pytest.raises(KeyError, match=RECIPES):
            await fx_watched.wrote(lambda repos, _book_record: repos.recipes.add(make_recipe(kind=RecipeKind.BLANK)))
