"""The parts of a book a transaction wrote, found from the tables its statements wrote rows of.

A reader of a book asks for parts of it, ``BookResource``, and a change of the book names the parts it wrote, so the
reader reads only those again. The tables are the one thing every write goes through, whether a repository adds an
entity, updates many in one flush or deletes rows with one statement, so the parts are found from the tables of the
written rows rather than declared by each repository. ``WrittenParts`` listens to the session of a transaction: after
a flush it takes the tables of the new, changed and deleted rows, and it runs every bulk statement itself to take the
table of one that wrote at least one row.

The place where the reader left the book is no part a reader asks for again, since it changes as the reader moves, so
its table maps to none, and a change that wrote only the place leaves the version of the book as it was.

The same rows say what the change wrote of the things the stages of the pages read, ``WrittenInputs``, by which the
upkeep of the book judges the stage records before the change commits. A row of a page, of a version, of a stage
record or of what a page keeps for a step names its page, a page that is added, removed or moved names its order key,
and a row of a recipe or of a value of a part of the book says the whole book. A changed row counts only when a column
a stage reads changed, so a label or a note written on every page names none of them. A bulk statement names its pages
by its parameters, and one that cannot name them says the whole book. The version of a processor is read by every
stage it has a step in, so the record of the book says the whole book too when the processors its results were checked
against are written, and when the order of its image stages is, which says what each of them reads.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import event, inspect
from sqlalchemy.engine import CursorResult
from sqlalchemy.sql.dml import UpdateBase
from sqlalchemy.sql.expression import TableClause

from bookreviver.adapters.persistence.sqlalchemy.tables import (
    BookRecordRow,
    PageRow,
    PageStageRow,
    PageStepStateRow,
    PageVersionRow,
)
from bookreviver.domain.books import BookResource
from bookreviver.domain.ids import PageId
from bookreviver.domain.stages import WrittenInputs

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy.engine import Result
    from sqlalchemy.orm import ORMExecuteState, Session, UOWTransaction

# The tables whose rows are read apart from the others
BOOK_RECORDS: Final = 'book_records'
PAGES: Final = 'pages'
PAGE_VERSIONS: Final = 'page_versions'
# The tables of a book that hold no part a reader asks for again: the place the reader left the book at
NO_PART_TABLES: Final[frozenset[str]] = frozenset({'book_places'})
# The part of the book each other table of a book holds, which a test holds to every table of the schema of a book
PART_OF_TABLE: Final[Mapping[str, BookResource]] = {
    BOOK_RECORDS: BookResource.RECORD,
    'sources': BookResource.SOURCES,
    'scans': BookResource.SCANS,
    PAGES: BookResource.PAGES,
    'pagination_sections': BookResource.PAGES,
    'page_groups': BookResource.PAGES,
    PAGE_VERSIONS: BookResource.VERSIONS,
    'page_stages': BookResource.STAGES,
    'page_step_states': BookResource.SETTINGS,
    'step_values': BookResource.SETTINGS,
    'group_values': BookResource.SETTINGS,
    'step_changes': BookResource.HISTORY,
    'page_history': BookResource.HISTORY,
    'recipes': BookResource.RECIPES,
    'steps': BookResource.RECIPES,
    'recipe_steps': BookResource.RECIPES,
    'recipe_step_params': BookResource.RECIPES,
    # The database empties the profile of a recipe when the profile is deleted, which no listener sees, so the two
    # tables hold one part
    'recipe_profiles': BookResource.RECIPES,
}
# The column that names the page of a row, for each table that holds what the stages of one page read
PAGE_OF_TABLE: Final[Mapping[str, str]] = {
    PAGES: PageRow.id.key,
    PAGE_VERSIONS: PageVersionRow.page_id.key,
    'page_stages': PageStageRow.page_id.key,
    'page_step_states': PageStepStateRow.page_id.key,
}
# The tables that hold what the stages of many pages read: the recipes with their steps, and the values of the parts
BOOK_TABLES: Final[frozenset[str]] = frozenset(
    {'recipes', 'steps', 'recipe_steps', 'recipe_step_params', 'step_values', 'group_values'}
)
# The tables whose rows no stage reads, which a test holds with the two above to every table of the schema of a book.
# The columns of the record of the book that a stage reads are found apart, in _flushed
UNREAD_TABLES: Final[frozenset[str]] = frozenset(
    {
        BOOK_RECORDS,
        'sources',
        'scans',
        'pagination_sections',
        'page_groups',
        'step_changes',
        'page_history',
        'recipe_profiles',
        'book_places',
    }
)
# The columns of a page no stage reads. The order key is read apart, as the place the page moved from or to
UNREAD_OF_PAGE: Final[frozenset[str]] = frozenset(
    column.key
    for column in (
        PageRow.order_key,
        PageRow.manual_label,
        PageRow.notes,
        PageRow.included,
        PageRow.created_at,
        PageRow.updated_at,
    )
)
# The columns of a version a stage reads once the version is stored: whether its image is there to be read, and what
# the book gave it, which a run that finds the version made writes again
READ_OF_VERSION: Final[frozenset[str]] = frozenset(
    column.key
    for column in (
        PageVersionRow.state,
        PageVersionRow.renditions_ready,
        PageVersionRow.renditions_full,
        PageVersionRow.book,
    )
)
# The events of the session the parts are found from
AFTER_FLUSH: Final = 'after_flush'
DO_ORM_EXECUTE: Final = 'do_orm_execute'


class WrittenParts:
    """The parts of the book the transaction of one session has written so far.

    :ivar parts: The parts written, in no order.
    :ivar page_ids: The pages of which a row a stage reads was written.
    :ivar order_keys: The order keys the pages that were added, removed or moved had and have.
    :ivar book: Whether a row many pages read was written.
    :ivar processors_changed: Whether the processors the book was checked against were written.
    """

    def __init__(self, session: Session) -> None:
        """Start listening to ``session``, whose transaction has written nothing yet.

        :param session: Session of a transaction of a book.
        :type session: Session
        """
        self.parts: set[BookResource] = set()
        self.page_ids: set[PageId] = set()
        self.order_keys: set[str] = set()
        self.book = False
        self.processors_changed = False

        event.listen(session, AFTER_FLUSH, self._flushed)
        event.listen(session, DO_ORM_EXECUTE, self._executed)

    def inputs(self) -> WrittenInputs:
        """Give what the transaction has written so far of the things the stages of the pages read.

        :returns: The pages, the lowest order key a page was added at, removed from or moved over, and whether a row
                  many pages read was written.
        :rtype: WrittenInputs
        """
        return WrittenInputs(
            page_ids=frozenset(self.page_ids),
            moved_from=min(self.order_keys, default=None),
            book=self.book,
            processors_changed=self.processors_changed,
        )

    def _mark(self, table: str) -> None:
        """Note the part of the book a table holds, which every table but those of ``NO_PART_TABLES`` does.

        A table in neither list fails the first write of it and is named by the error, so a new table is never left out
        of the parts a change announces.

        :param table: Name of a table a statement wrote rows of.
        :type table: str
        :raises KeyError: If the table is in neither list.
        """
        if table not in NO_PART_TABLES:
            self.parts.add(PART_OF_TABLE[table])

    def _flushed(self, session: Session, _context: UOWTransaction) -> None:
        """Note the parts of the rows a flush inserted, updated or deleted.

        :param session: The session that flushed, whose new, changed and deleted rows are still listed.
        :type session: Session
        :param _context: The flush, which the listener does not need.
        :type _context: UOWTransaction
        """
        for row in (*session.new, *session.deleted):
            self._mark(row.__table__.name)
            self._read(row.__table__.name, [{column.key: getattr(row, column.key) for column in _columns(row)}])
        for row in session.dirty:
            table = row.__table__.name
            self._mark(table)
            # The history of the attributes is still there after the flush, and tells a column set to what it held
            histories = {column.key: inspect(row).attrs[column.key].history for column in _columns(row)}
            changed = {name: history for name, history in histories.items() if history.has_changes()}

            if table == PAGES and (moved := changed.pop(PageRow.order_key.key, None)) is not None:
                self.order_keys.update((*moved.added, *moved.deleted))
            if table == BOOK_RECORDS and BookRecordRow.checked_processors.key in changed:
                self.book = True
                self.processors_changed = True
            if table == BOOK_RECORDS and BookRecordRow.stage_order.key in changed:
                self.book = True

            if self._is_read(table, changed):
                self._read(table, [{name: getattr(row, name) for name in histories}], moved=False)

    @staticmethod
    def _is_read(table: str, changed: Iterable[str]) -> bool:
        """Tell whether a change of some columns of a row changed anything a stage reads.

        :param table: Name of the table of the row.
        :type table: str
        :param changed: Names of the columns that changed, the order key of a page left out.
        :type changed: Iterable[str]
        :returns: Whether one of the columns is read, which a column of a table with no list of its own always is.
        :rtype: bool
        """
        names = set(changed)
        if table == PAGES:
            return bool(names - UNREAD_OF_PAGE)
        if table == PAGE_VERSIONS:
            return bool(names & READ_OF_VERSION)
        return bool(names)

    def _read(self, table: str, rows: Iterable[Mapping[str, Any]], *, moved: bool = True) -> None:
        """Note what the written rows of a table hold of the things the stages of the pages read.

        :param table: Name of the table.
        :type table: str
        :param rows: The columns of each written row that are known, by name.
        :type rows: Iterable[Mapping[str, Any]]
        :param moved: Whether the rows of pages were added or removed, so their order keys are places that changed.
        :type moved: bool
        :raises KeyError: If the table is in none of ``PAGE_OF_TABLE``, ``BOOK_TABLES`` and ``UNREAD_TABLES``.
        """
        if table in UNREAD_TABLES:
            return

        if table in BOOK_TABLES:
            self.book = True
            return

        column = PAGE_OF_TABLE[table]
        for row in rows:
            if (page_id := row.get(column)) is None:
                # A write that does not name its pages may have reached any of them
                self.book = True
                continue
            self.page_ids.add(PageId(page_id))
            if moved and table == PAGES and (key := row.get(PageRow.order_key.key)) is not None:
                self.order_keys.add(key)

    def _executed(self, state: ORMExecuteState) -> Result[Any] | None:
        """Run a bulk insert, update or delete, and note its part when it wrote a row.

        :param state: The statement about to run.
        :type state: ORMExecuteState
        :returns: The result of a write the listener ran itself, or None to let the session run any other statement.
        :rtype: Result[Any] | None
        """
        statement = state.statement
        if not isinstance(statement, UpdateBase):
            return None
        result = state.invoke_statement()
        # An ORM statement with RETURNING answers with its rows and no count, so it is taken to have written
        wrote = not isinstance(result, CursorResult) or result.rowcount != 0
        # The writes of a book name one table each, never a join or an alias
        if wrote and isinstance(table := statement.table, TableClause):
            self._mark(table.name)
            parameters = state.parameters
            # A statement with no parameters names no page, like a row that lacks the column of its page
            rows = [parameters] if isinstance(parameters, Mapping) else parameters or [{}]
            self._read(table.name, rows)
        return result


def _columns(row: Any) -> Iterable[Any]:
    """Give the column attributes of a mapped row.

    :param row: A row of a table of a book.
    :type row: Any
    :returns: The attributes of its columns.
    :rtype: Iterable[Any]
    """
    return inspect(type(row)).column_attrs
