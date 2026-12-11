"""Tests for the writes of the stage records: a version made current, an earlier one stood on, a failure, a clear."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.ids import PageVersionId
from bookreviver.domain.stages import PageStageKey, Stage, StageState
from bookreviver.services.stage_records import StageRecords
from tests.harness.builders.domain import (
    DESKEW_STEP_ID,
    make_page,
    make_page_stage,
    make_page_version,
    make_recipe,
    make_record,
    new_account_id,
)
from tests.harness.builders.seeding import commit_record

if TYPE_CHECKING:
    from collections.abc import Callable

    from bookreviver.adapters.persistence.sqlalchemy.book_database import SqlAlchemyBookDatabase
    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.pages import Page
    from bookreviver.domain.stages import PageStage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

# What the inputs of the stage gave when the record of the tests got its version
BASIS_ID: PageVersionId = PageVersionId('b' * 16)


class Records:
    """The stage records of one page of a book, written through ``StageRecords`` with no upkeep of the book.

    The databases of the test keep nothing when a change commits, so a record reads as its write left it.

    :ivar page: The page.
    :ivar key: The page and the geometry stage, whose record the tests write.
    :ivar head_id: The version the record of the geometry stage stands on when a test begins.
    :ivar earlier_id: A version of the page an earlier step of the stage made.
    """

    def __init__(self, database: SqlAlchemyBookDatabase, page: Page, versions: tuple[PageVersion, PageVersion]) -> None:
        """Hold the database of the book, the page and its versions.

        :param database: The database of the book, which keeps nothing when a change commits.
        :type database: SqlAlchemyBookDatabase
        :param page: The page.
        :type page: Page
        :param versions: The version the record stands on, and an earlier one.
        :type versions: tuple[PageVersion, PageVersion]
        """
        self._database = database
        self.page = page
        self.head_id, self.earlier_id = (version.id for version in versions)
        self.key = PageStageKey(page.id, Stage.GEOMETRY)

    async def write(self, work: Callable[[StageRecords, BookRepositories], object]) -> PageStage | None:
        """Run a write of ``StageRecords`` in a change of the book, and read the record of the geometry stage after it.

        :param work: The write, given the records and the repositories of the change.
        :type work: Callable[[StageRecords, BookRepositories], object]
        :returns: The record as committed, or None when the stage has none.
        :rtype: PageStage | None
        """
        records = StageRecords()

        def written(repos: BookRepositories, _book_record: BookRecord) -> PageStage | None:
            """Do the write and read the record in the same transaction.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            :returns: The record, or None when the stage has none.
            :rtype: PageStage | None
            """
            work(records, repos)
            return repos.page_stages.find(self.key)

        return await self._database.change(written)


@pytest.fixture
async def fx_records(
    fx_database: SqlDatabase, fx_catalogue: CatalogueDatabaseFactory, fx_databases: BookDatabasesFactory
) -> Records:
    """Commit a book of one page whose geometry stage is up to date on a version, with the basis it was accepted on.

    :param fx_database: Database of the test, holding no book yet.
    :type fx_database: SqlDatabase
    :param fx_catalogue: Function opening a new catalogue database over the database of the test.
    :type fx_catalogue: CatalogueDatabaseFactory
    :param fx_databases: Function opening a new opener of the databases of the books of the test.
    :type fx_databases: BookDatabasesFactory
    :returns: The records of the page.
    :rtype: Records
    """
    page = make_page()
    databases = fx_databases()
    book_id = await commit_record(
        fx_database, fx_catalogue(), make_record(), page, owner=new_account_id(), databases=databases
    )
    recipe = make_recipe()
    head, earlier = make_page_version(page_id=page.id, minutes=1), make_page_version(page_id=page.id)
    accepted = evolve(
        make_page_stage(page_id=page.id, recipe_id=recipe.id, head_version_id=head.id),
        basis_id=BASIS_ID,
        through_step_id=DESKEW_STEP_ID,
    )

    def seed(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Store the recipe, the versions and the record.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        repos.recipes.add(recipe)
        repos.page_versions.add_many([earlier, head])
        repos.page_stages.save(accepted)

    await databases.open(book_id).change(seed)
    return Records(databases.open(book_id), page, (head, earlier))


class TestSetHead:
    """Tests for ``StageRecords.set_head``."""

    async def test_the_record_is_fresh_on_the_version_and_has_no_basis_yet(self, fx_records: Records) -> None:
        """Verify the record names the new version and forgets the basis of the last, which the upkeep fills.

        :param fx_records: The records of the page of the test.
        :type fx_records: Records
        """
        stored = await fx_records.write(
            lambda records, repos: records.set_head(
                repos, fx_records.key, head_version_id=fx_records.earlier_id, recipe_id=None
            )
        )
        assert stored is not None
        assert (stored.head_version_id, stored.state, stored.basis_id, stored.through_step_id) == (
            fx_records.earlier_id,
            StageState.FRESH,
            None,
            None,
        )


class TestStandOn:
    """Tests for ``StageRecords.stand_on``."""

    async def test_the_record_keeps_its_recipe_and_the_basis_of_the_result_that_is_gone(
        self, fx_records: Records
    ) -> None:
        """Verify the record stands on the earlier version with the basis it had, so the upkeep finds it out of date.

        :param fx_records: The records of the page of the test.
        :type fx_records: Records
        """
        before = await fx_records.write(lambda _records, _repos: None)
        stored = await fx_records.write(
            lambda records, repos: records.stand_on(
                repos, fx_records.key, head_version_id=fx_records.earlier_id, through_step_id=None
            )
        )
        assert before is not None
        assert stored is not None
        expect((stored.head_version_id, stored.through_step_id) == (fx_records.earlier_id, None))
        expect((stored.recipe_id, stored.basis_id) == (before.recipe_id, BASIS_ID))
        assert_expectations()


class TestMarkFailed:
    """Tests for ``StageRecords.mark_failed``."""

    async def test_the_record_fails_and_keeps_the_version_and_the_basis_it_had(self, fx_records: Records) -> None:
        """Verify a failure leaves the version that was current, the step it stopped at and what it was accepted on.

        :param fx_records: The records of the page of the test.
        :type fx_records: Records
        """
        stored = await fx_records.write(
            lambda records, repos: records.mark_failed(repos, fx_records.page.id, Stage.GEOMETRY, recipe_id=None)
        )
        assert stored is not None
        assert (stored.state, stored.head_version_id, stored.basis_id, stored.through_step_id) == (
            StageState.FAILED,
            fx_records.head_id,
            BASIS_ID,
            DESKEW_STEP_ID,
        )

    async def test_a_stage_that_never_had_a_version_fails_with_none(self, fx_records: Records) -> None:
        """Verify the failure of a stage with no record makes one that has no version and no basis.

        :param fx_records: The records of the page of the test.
        :type fx_records: Records
        """
        cleanup = PageStageKey(fx_records.page.id, Stage.CLEANUP)
        made: list[PageStage] = []

        def fail_cleanup(records: StageRecords, repos: BookRepositories) -> None:
            """Fail the cleanup stage of the page, and keep the record the failure makes.

            :param records: The writes of the stage records.
            :type records: StageRecords
            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            """
            records.mark_failed(repos, cleanup.page_id, cleanup.stage, recipe_id=None)
            made.append(repos.page_stages.get(cleanup))

        await fx_records.write(fail_cleanup)
        [stored] = made
        assert (stored.state, stored.head_version_id, stored.basis_id) == (StageState.FAILED, None, None)


class TestClear:
    """Tests for ``StageRecords.clear``."""

    async def test_the_record_is_removed_and_a_stage_without_one_is_left_alone(self, fx_records: Records) -> None:
        """Verify the record is gone after the clear, and a second clear of the same stage does nothing.

        :param fx_records: The records of the page of the test.
        :type fx_records: Records
        """
        first = await fx_records.write(lambda records, repos: records.clear(repos, fx_records.key))
        second = await fx_records.write(lambda records, repos: records.clear(repos, fx_records.key))
        assert (first, second) == (None, None)
