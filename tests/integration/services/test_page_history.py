"""Tests for the history of a step on a page and for the undo that takes its changes back."""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.events import JobChanged
from bookreviver.domain.geometry import EditorKind, Rotation
from bookreviver.domain.history import ChangeSource, PageHistoryEntry
from bookreviver.domain.ids import ChangeBatchId, PageHistoryEntryId, StepId
from bookreviver.domain.jobs import JobKind, JobState, StageRun, TileCut
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.page_steps import EDIT_HASH_FIELD, NewPageEdit, PageStepKey, StepLayer
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.recipes import RecipeDraft, Step
from bookreviver.domain.stages import PageStageKey, Stage, StageState, StaleReason
from tests.harness.builders.domain import make_page_step_state, open_for
from tests.harness.builders.geometry_books import ran_geometry, ran_steps
from tests.harness.builders.page_batches import PageValues
from tests.harness.builders.page_steps import address_of
from tests.harness.builders.processing import open_book, started_after, stored_job
from tests.harness.builders.spreads import run_stage, stage_of
from tests.harness.fakes.processors import FAILING_PARAMETER, STRENGTH_PARAMETER, FakeProcessor
from tests.integration.services.test_processing_versions import previewed

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.page_steps import PageEdit, PageStepState
    from bookreviver.domain.pages import Page
    from bookreviver.domain.stages import PageStage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.database import LocatedBookDatabases
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

FAKE_KEY: str = FakeProcessor.spec.key
STRONGER: int = 2
STRONGEST: int = 3
NOT_FAILING: bool = False
OTHER_ORDER_KEY: str = 'a1'
# A setting, an edit and the undo of the edit, which the clear test writes before it deletes them
HISTORY: int = 3
FIRST_ANGLE: float = 1.5
SECOND_ANGLE: float = 2.5
FIRST: NewPageEdit = NewPageEdit(kind=EditorKind.ROTATION, geometry=Rotation(degrees=FIRST_ANGLE))
SECOND: NewPageEdit = NewPageEdit(kind=EditorKind.ROTATION, geometry=Rotation(degrees=SECOND_ANGLE))


async def step_key(kit: ProcessingKit, book_id: BookId, page: Page) -> PageStepKey:
    """Give the key of the step of the active geometry recipe that runs the fake processor on a page.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: Identifier of the book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :returns: The key of the step on the page.
    :rtype: PageStepKey
    """
    return await kit.edit_key(book_id, page, Stage.GEOMETRY, FAKE_KEY)


async def history_of(kit: ProcessingKit, actor: Actor, book_id: BookId, key: PageStepKey) -> list[PageHistoryEntry]:
    """Read the changes of a step on a page as the history lists them, oldest first.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: The signed-in account.
    :type actor: Actor
    :param book_id: The book.
    :type book_id: BookId
    :param key: The page, the stage and the step.
    :type key: PageStepKey
    :returns: The changes.
    :rtype: list[PageHistoryEntry]
    """
    return list((await kit.page_history().list(open_for(actor, book_id), address_of(key))).changes)


async def queued_clear(kit: ProcessingKit, actor: Actor, book_id: BookId, key: PageStepKey) -> Job:
    """Ask for the clear of a step on a page, which puts a job on the board and runs nothing.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: The signed-in account.
    :type actor: Actor
    :param book_id: The book.
    :type book_id: BookId
    :param key: The page, the stage and the step.
    :type key: PageStepKey
    :returns: The queued job.
    :rtype: Job
    """
    return await kit.page_history().start_clear(open_for(actor, book_id), address_of(key))


async def stored_edit(book_id: BookId, key: PageStepKey, *, databases: LocatedBookDatabases) -> PageEdit | None:
    """Read the manual edit a step has on a page.

    :param book_id: Book that holds the page.
    :type book_id: BookId
    :param key: The page, the stage and the step.
    :type key: PageStepKey
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    :returns: The edit, or None.
    :rtype: PageEdit | None
    """
    state = await databases.open(book_id).read(lambda repos: repos.page_step_states.find(key))
    return None if state is None else state.edit


async def has_files(kit: ProcessingKit, book_id: BookId, version: PageVersion) -> bool:
    """Tell whether the directory of a version is in the store of the derived files.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book owning the version.
    :type book_id: BookId
    :param version: The version.
    :type version: PageVersion
    :returns: Whether the store has the directory.
    :rtype: bool
    """
    try:
        async with kit.files.assets(book_id).readable(BookKeys.version_directory(version)):
            return True
    except NotFoundError:
        return False


async def store_carried_batch(
    book_id: BookId, keys: tuple[PageStepKey, ...], batch: ChangeBatchId, *, databases: LocatedBookDatabases
) -> None:
    """Store the setting and the change that one carry-over batch writes on each of the pages of some steps.

    :param book_id: The book.
    :type book_id: BookId
    :param keys: The page, the stage and the step of each page the batch reached.
    :type keys: tuple[PageStepKey, ...]
    :param batch: The batch the changes belong to.
    :type batch: ChangeBatchId
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    """

    def carry(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Write the setting and the change of the batch on every page.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: The record of the book as the change finds it, which the work does not need.
        :type _book_record: BookRecord
        """
        for at in keys:
            state = make_page_step_state(page_id=at.page_id, step_id=at.step_id, params={STRENGTH_PARAMETER: STRONGER})
            repos.page_step_states.save(state)
            repos.page_history.add(
                evolve(
                    PageHistoryEntry.between(
                        make_page_step_state(page_id=at.page_id, step_id=at.step_id),
                        state,
                        StepLayer.SETTINGS,
                        ChangeSource.CARRY_OVER,
                    ),
                    batch_id=batch,
                )
            )

    await databases.open(book_id).change(carry)


class TestHistoryOfEdits:
    """Tests for the changes of the manual layer, which saving and deleting an edit write."""

    async def test_saving_and_deleting_an_edit_write_the_manual_layer(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify each save and the delete write a change of the manual layer with the edit before and after.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        first = await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), FIRST, None)
        second = await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), SECOND, None)
        await fx_kit.edits().delete(fx_open_book(actor, book_id), address_of(key))
        history = await history_of(fx_kit, actor, book_id, key)
        expect([change.layer for change in history] == [StepLayer.HAND] * 3)
        expect(all(change.source is ChangeSource.USER for change in history))
        expect([change.before is None for change in history] == [True, False, False])
        expect([change.after is None for change in history] == [False, False, True])
        expect(history[1].before == history[0].after)
        expect(history[0].after is not None and history[0].after[EDIT_HASH_FIELD] == first.edit_hash)
        expect(history[1].after is not None and history[1].after[EDIT_HASH_FIELD] == second.edit_hash)
        assert_expectations()

    async def test_the_same_edit_saved_again_writes_no_change(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify saving an edit equal to the stored one leaves the history as it was.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), FIRST, None)
        await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), FIRST, None)
        assert len(await history_of(fx_kit, actor, book_id, key)) == 1

    async def test_the_changes_of_a_page_list_only_for_its_step(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the history of a step lists its own changes alone, and the history of an unknown step is not found.

        The page has an edit on each of two steps of the stage, and the same step has an edit on another page, so
        neither the other step nor the other page may reach the history.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, _ = await ran_steps(fx_kit)
        other, _ = await fx_kit.seed_scan_page(book_id, order_key=OTHER_ORDER_KEY)
        key, second = (PageStepKey(page.id, Stage.GEOMETRY, step_id) for step_id in step_ids)
        for edited in (key, second, evolve(key, page_id=other.id)):
            await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(edited), FIRST, None)

        history = await history_of(fx_kit, actor, book_id, key)
        expect([(change.page_id, change.step_id) for change in history] == [(page.id, key.step_id)])

        with pytest.raises(NotFoundError):
            await history_of(fx_kit, actor, book_id, evolve(key, step_id=StepId(uuid4())))
        assert_expectations()


class TestUndo:
    """Tests for PageHistoryService.undo of the newest change."""

    async def test_a_setting_is_taken_back_and_the_undo_is_a_change_of_its_own(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an undo empties the layer, writes a change that names the one it took back, and deletes no row.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        [change] = await history_of(fx_kit, actor, book_id, key)
        [undo] = await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        history = await fx_kit.page_history().list(fx_open_book(actor, book_id), address_of(key))
        expect(await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(key)) is None)
        expect(history.changes == (change, undo))
        expect((undo.source, undo.layer, undo.undoes) == (ChangeSource.UNDO, StepLayer.SETTINGS, change.id))
        expect((undo.before, undo.after) == (change.after, change.before))
        expect(history.undone == {change.id} and history.standing == ())
        assert_expectations()

    async def test_the_changes_are_taken_back_one_after_another_newest_first(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify each undo takes back the newest change that still stands, and an empty history takes back nothing.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGEST)
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        after_one = await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.get(key))
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        nothing = await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        expect(after_one.params == {STRENGTH_PARAMETER: STRONGER})
        expect(await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(key)) is None)
        expect(len(nothing) == 0)
        expect(len(await history_of(fx_kit, actor, book_id, key)) == 4)
        assert_expectations()

    async def test_a_saved_edit_is_taken_back_to_the_edit_before_it_or_to_none(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an undo puts the previous edit back, and the first edit is taken back to none.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        first = await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), FIRST, None)
        await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), SECOND, None)
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        back = await stored_edit(book_id, key, databases=fx_open_book.databases)
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        expect(back is not None and (back.edit_hash, back.geometry) == (first.edit_hash, first.geometry))
        expect(await stored_edit(book_id, key, databases=fx_open_book.databases) is None)
        assert_expectations()

    async def test_a_deleted_edit_comes_back_and_the_settings_stay_as_they_are(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify taking back the delete restores the edit, and a setting made in between is not touched by it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        saved = await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), FIRST, None)
        await fx_kit.edits().delete(fx_open_book(actor, book_id), address_of(key))
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        expect(await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(key)) is None)
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        back = await stored_edit(book_id, key, databases=fx_open_book.databases)
        expect(back is not None and (back.edit_hash, back.geometry) == (saved.edit_hash, saved.geometry))
        assert_expectations()

    async def test_the_stage_goes_stale(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Verify an undo makes a stage that ran with the value stale, since the page no longer has what it ran with.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY, page_ids=(page.id,)))

        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        stored = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
        )

        assert (stored.state, stored.stale_reason) == (StageState.STALE, StaleReason.UNDO)

    async def test_the_stage_is_up_to_date_again_when_the_undo_gives_back_what_it_ran_with(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify taking back a change made after the run leaves the stage as the run left it, with nothing computed.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        states = [(await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)).state]
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        states.append((await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_open_book.databases)).state)
        assert states == [StageState.STALE, StageState.FRESH]

    async def test_a_layer_that_changed_since_cannot_be_taken_back(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an undo that would write over a later change is a conflict and changes nothing.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        [change] = await history_of(fx_kit, actor, book_id, key)
        await fx_open_book.databases.open(book_id).change(
            lambda repos, _book_record: repos.page_step_states.save(
                make_page_step_state(page_id=page.id, step_id=key.step_id, params={'x': 1})
            ),
        )
        with pytest.raises(ConflictError):
            await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), change.id)
        expect(
            (await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.get(key))).params
            == {'x': 1}
        )
        expect(await history_of(fx_kit, actor, book_id, key) == [change])
        assert_expectations()

    async def test_other_book_and_unknown_change_are_not_found(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a page of another book and a change the step does not have are not found.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        _, other_record = await fx_kit.seed_book()
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        attempts = ((other_record, None), (book_id, PageHistoryEntryId(uuid4())))
        for book, change_id in attempts:
            with pytest.raises(NotFoundError):
                await fx_kit.page_history().undo(fx_open_book(actor, book), address_of(key), change_id)
        assert len(await history_of(fx_kit, actor, book_id, key)) == 1


class TestUndoBackTo:
    """Tests for PageHistoryService.undo back to a chosen change."""

    async def test_every_change_after_the_chosen_one_is_taken_back_with_it(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an undo back to a change takes back it and the later changes of both layers, newest first.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), FIRST, None)
        await PageValues(fx_kit, actor, book_id).set(key, FAILING_PARAMETER, NOT_FAILING)
        await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), SECOND, None)
        chosen = (await history_of(fx_kit, actor, book_id, key))[1]
        undone = await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), chosen.id)
        state = await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.get(key))
        history = await fx_kit.page_history().list(fx_open_book(actor, book_id), address_of(key))
        expect([undo.undoes for undo in undone] == [change.id for change in reversed(history.changes[1:4])])
        expect(state.params == {STRENGTH_PARAMETER: STRONGER} and state.edit is None)
        expect([change.id for change in history.standing] == [history.changes[0].id])
        expect(len({undo.batch_id for undo in undone}) == 1 and undone[0].batch_id is not None)
        assert_expectations()

    async def test_a_change_that_was_taken_back_already_is_not_found(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an undo back to a change that no longer stands, or to an undo, is not found.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        [change] = await history_of(fx_kit, actor, book_id, key)
        [undo] = await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        for gone in (change.id, undo.id):
            with pytest.raises(NotFoundError):
                await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), gone)


class TestUndoOfABatch:
    """Tests for taking back the changes of a batch, which a batch run or a carry-over writes on several pages."""

    async def test_a_batch_is_taken_back_as_one_action_on_every_page_it_reached(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify an undo of one change of a batch takes back the changes of the other pages, in one batch of undos.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        other, _ = await fx_kit.seed_scan_page(book_id, order_key=OTHER_ORDER_KEY)
        key = await step_key(fx_kit, book_id, page)
        other_key = evolve(key, page_id=other.id)
        batch = ChangeBatchId(uuid4())
        await store_carried_batch(book_id, (key, other_key), batch, databases=fx_open_book.databases)
        undone = await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        expect(sorted(undo.page_id for undo in undone) == sorted([page.id, other.id]))
        expect(len({undo.batch_id for undo in undone}) == 1 and undone[0].batch_id not in {None, batch})
        expect(await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(key)) is None)
        expect(
            await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(other_key))
            is None
        )
        expect(len(await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(other_key), None)) == 0)
        assert_expectations()

    async def test_a_page_of_the_batch_that_changed_since_stops_the_whole_undo(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify one page whose layer changed after the batch leaves every page of the batch as it was.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        other, _ = await fx_kit.seed_scan_page(book_id, order_key=OTHER_ORDER_KEY)
        key = await step_key(fx_kit, book_id, page)
        other_key = evolve(key, page_id=other.id)
        batch = ChangeBatchId(uuid4())

        def carry_then_change_one_page(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Write the change of one carry-over batch on both pages, and a stronger setting on the second.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            """
            for at, params in ((key, {STRENGTH_PARAMETER: STRONGER}), (other_key, {STRENGTH_PARAMETER: STRONGEST})):
                empty = make_page_step_state(page_id=at.page_id, step_id=at.step_id)
                carried = evolve(empty, params={STRENGTH_PARAMETER: STRONGER})
                repos.page_step_states.save(evolve(empty, params=params))
                repos.page_history.add(
                    evolve(
                        PageHistoryEntry.between(empty, carried, StepLayer.SETTINGS, ChangeSource.CARRY_OVER),
                        batch_id=batch,
                    )
                )

        await fx_open_book.databases.open(book_id).change(carry_then_change_one_page)
        with pytest.raises(ConflictError):
            await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        expect(
            (await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.get(key))).params
            == {STRENGTH_PARAMETER: STRONGER}
        )
        expect(
            len(
                await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_history.list_for_page(page.id))
            )
            == 1
        )
        assert_expectations()


class TestClear:
    """Tests for PageHistoryService.clear, which deletes the history of one step on one page."""

    async def test_the_history_the_settings_and_the_edit_go_with_the_result_of_the_step(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear deletes the changes, the settings, the hand edit and the result the run made, and counts them.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, version = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        await fx_kit.edits().save(fx_open_book(actor, book_id), address_of(key), FIRST, None)
        await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(key), None)
        written = len(await history_of(fx_kit, actor, book_id, key))
        cleared = await fx_kit.page_history().clear(fx_open_book(actor, book_id), key)
        expect(cleared.changes == written == HISTORY)
        expect([deleted.id for deleted in cleared.versions] == [version.id])
        expect(await history_of(fx_kit, actor, book_id, key) == [])
        expect(await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(key)) is None)
        expect(
            await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_versions.find(version.id)) is None
        )
        assert_expectations()

    async def test_clear_replaces_the_reason_of_a_result_it_removes(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Clearing an edited step removes the stale head and its edit together.

        :param fx_kit: Processing services.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the test book.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, _ = await ran_steps(fx_kit)
        key = PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)

        book = fx_open_book(actor, book_id)
        stage_key = PageStageKey(page.id, Stage.GEOMETRY)
        before = await book.read(lambda repos: repos.page_stages.get(stage_key))

        await fx_kit.page_history().clear(book, key)
        after = await book.read(lambda repos: repos.page_stages.get(stage_key))

        assert (before.stale_reason, after.stale_reason) == (StaleReason.EDIT, StaleReason.CLEAR)

    async def test_the_stage_stands_on_what_the_step_read_stale(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear of the second step puts the stage back on the result of the first, stale.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )

        stored = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
        )

        assert stored.stale_reason is StaleReason.CLEAR
        assert (stored.head_version_id, stored.state, stored.through_step_id) == (
            made[0].id,
            StageState.STALE,
            step_ids[0],
        )

    async def test_the_version_the_stage_stands_on_gets_its_pyramid_cut_since_the_page_is_shown_by_it(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear that makes a step in the middle of the recipe current queues the cutting of its pyramid.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        expect(not made[0].tiles_ready)

        queued = len(fx_kit.board.put_jobs)
        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )

        cutting = fx_kit.board.put_jobs[queued:]
        expect([job.kind for job in cutting] == [JobKind.CUT_TILES])
        expect([job.asked(TileCut).version_ids for job in cutting] == [(made[0].id,)])
        assert_expectations()

    async def test_a_stage_left_with_no_current_version_or_a_cut_pyramid_queues_nothing(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear of the first step, which leaves no head, and one that leaves a tiled head cut nothing.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        await fx_open_book.databases.open(book_id).change(
            lambda repos, _book_record: repos.page_versions.update(evolve(made[0], tiles_ready=True))
        )

        queued = len(fx_kit.board.put_jobs)
        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )
        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[0])
        )

        expect(fx_kit.board.put_jobs[queued:] == [])
        assert_expectations()

    async def test_a_page_run_by_another_recipe_stands_on_the_step_before_in_the_recipe_that_ran_it(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the step the record stops at is the one of the new head in the recipe that ran the page.

        The recipe for blank pages holds both steps and a third after them, so the page stands on the result of the
        first step there, which is short of its last step, while the recipe for text would end at the first step.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        text_recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        draft = RecipeDraft(steps=[*text_recipe.steps, Step(processor_key=FAKE_KEY)])
        blank_recipe = await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, draft, RecipeKind.BLANK)

        def run_by_the_blank_recipe(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Record that the page was run by the recipe for blank pages.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            """
            record = repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
            repos.page_stages.save(evolve(record, recipe_id=blank_recipe.id))

        await fx_open_book.databases.open(book_id).change(run_by_the_blank_recipe)
        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )
        stored = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
        )
        expect(
            (stored.head_version_id, stored.recipe_id, stored.through_step_id)
            == (made[0].id, blank_recipe.id, blank_recipe.steps[0].step_id)
        )
        assert_expectations()

    async def test_the_first_step_leaves_the_stage_with_no_current_version(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear of the first step leaves the stage of the page as it was before its first run.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, _ = await ran_steps(fx_kit)
        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[0])
        )
        record = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.find(PageStageKey(page.id, Stage.GEOMETRY))
        )
        expect(record is None)
        assert_expectations()

    async def test_the_results_that_read_the_step_go_with_their_rows_and_their_files(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear of the first step deletes both results of the chain and their directories.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        key = PageStepKey(page.id, Stage.GEOMETRY, step_ids[0])
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        expect([await has_files(fx_kit, book_id, version) for version in made] == [True, True])
        cleared = await fx_kit.page_history().clear(fx_open_book(actor, book_id), key)

        def read_what_is_left(
            repos: BookRepositories,
        ) -> tuple[Sequence[PageVersion], Sequence[PageHistoryEntry], Sequence[PageStepState]]:
            """Read the versions, the changes and the states of the cleared step, in one snapshot.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The versions of the page, its changes of the stage, and the states of the step.
            :rtype: tuple[Sequence[PageVersion], Sequence[PageHistoryEntry], Sequence[PageStepState]]
            """
            return (
                repos.page_versions.list_for_page(page.id),
                repos.page_history.list_for_page(page.id, Stage.GEOMETRY),
                repos.page_step_states.list_for_step([page.id], Stage.GEOMETRY, key.step_id),
            )

        remaining, changes, states = await fx_open_book.databases.open(book_id).read(read_what_is_left)
        expect({version.id for version in cleared.versions} == {version.id for version in made})
        expect({version.id for version in remaining} == {made[0].input_id})
        expect(changes == [])
        expect(states == [])
        expect([await has_files(fx_kit, book_id, version) for version in made] == [False, False])
        assert_expectations()

    async def test_the_versions_the_step_did_not_read_stay_with_those_of_other_pages_and_stages(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear of the second step keeps the first result, the base version and the results of another page.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        first, second = made

        other, _ = await fx_kit.seed_scan_page(book_id, order_key=OTHER_ORDER_KEY)
        await fx_kit.seed_base_version(book_id, other)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        before = {
            version.id
            for version in await fx_open_book.databases.open(book_id).read(
                lambda repos: repos.page_versions.list_for_page(other.id)
            )
        }

        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )

        def read_what_stays(repos: BookRepositories) -> tuple[Sequence[PageVersion], Sequence[PageVersion]]:
            """Read the versions of both pages, in one snapshot.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The versions of the cleared page and those of the other page.
            :rtype: tuple[Sequence[PageVersion], Sequence[PageVersion]]
            """
            return (
                repos.page_versions.list_for_page(page.id),
                repos.page_versions.list_for_page(other.id),
            )

        of_page, of_other = await fx_open_book.databases.open(book_id).read(read_what_stays)
        kept = {version.id for version in of_page}
        expect(second.id not in kept and first.id in kept and first.input_id in kept)
        expect(len(before) > 1)
        expect({version.id for version in of_other} == before)
        expect(await has_files(fx_kit, book_id, first))
        assert_expectations()

    async def test_a_later_stage_that_read_the_step_loses_its_result_and_its_record(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the result of the cleanup stage that read the cleared step goes, and its record with it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)

        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.CLEANUP))

        later = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.CLEANUP))
        )
        assert later.head_version_id is not None
        head_id = later.head_version_id

        key = PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        cleared = await fx_kit.page_history().clear(fx_open_book(actor, book_id), key)

        def read_what_is_left(
            repos: BookRepositories,
        ) -> tuple[PageVersion | None, PageStage | None, PageVersion | None]:
            """Read the later result, the record of its stage, and the first result, in one snapshot.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The version the cleanup stage stood on, the record of the cleanup stage, and the first result of
                      the geometry stage, each None when it is gone.
            :rtype: tuple[PageVersion | None, PageStage | None, PageVersion | None]
            """
            return (
                repos.page_versions.find(head_id),
                repos.page_stages.find(PageStageKey(page.id, Stage.CLEANUP)),
                repos.page_versions.find(made[0].id),
            )

        later_version, later_record, first_version = await fx_open_book.databases.open(book_id).read(read_what_is_left)
        expect(head_id in {version.id for version in cleared.versions})
        expect(later_version is None)
        expect(later_record is None)
        expect(first_version is not None)
        assert_expectations()

    async def test_a_store_that_cannot_remove_the_files_does_not_fail_the_clear(
        self, fx_kit: ProcessingKit, monkeypatch: pytest.MonkeyPatch, fx_open_book: BookOpener
    ) -> None:
        """Verify the rows are gone and the answer is given when the store fails to remove the directories.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param monkeypatch: Replaces the removal of directories with one that fails.
        :type monkeypatch: pytest.MonkeyPatch
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, version = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        monkeypatch.setattr(
            fx_kit.files.assets(book_id),
            'delete_prefix',
            AsyncMock(side_effect=OSError('The disk is read only.')),
        )
        cleared = await fx_kit.page_history().clear(fx_open_book(actor, book_id), key)
        expect([deleted.id for deleted in cleared.versions] == [version.id])
        expect(
            await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_versions.find(version.id)) is None
        )
        expect(await has_files(fx_kit, book_id, version))
        assert_expectations()

    async def test_a_step_with_nothing_on_the_page_is_a_clear_of_nothing(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify clearing a step that has no change, no setting and no result writes nothing and announces nothing.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        key = await step_key(fx_kit, book_id, page)
        fx_kit.events.published.clear()
        cleared = await fx_kit.page_history().clear(fx_open_book(actor, book_id), key)
        expect((cleared.changes, cleared.versions) == (0, ()))
        expect(not fx_kit.events.published)
        assert_expectations()

    async def test_another_page_of_a_batch_keeps_its_change_and_its_undo_works(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear on one page leaves the other page of a batch with its change, which an undo still takes back.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        other, _ = await fx_kit.seed_scan_page(book_id, order_key=OTHER_ORDER_KEY)
        key = await step_key(fx_kit, book_id, page)
        other_key = evolve(key, page_id=other.id)
        batch = ChangeBatchId(uuid4())
        await store_carried_batch(book_id, (key, other_key), batch, databases=fx_open_book.databases)
        await fx_kit.page_history().clear(fx_open_book(actor, book_id), key)
        kept = await history_of(fx_kit, actor, book_id, other_key)
        undone = await fx_kit.page_history().undo(fx_open_book(actor, book_id), address_of(other_key), None)
        expect(len(kept) == 1 and kept[0].batch_id == batch)
        expect([undo.page_id for undo in undone] == [other.id])
        expect(
            await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(other_key))
            is None
        )
        assert_expectations()

    async def test_a_page_of_another_book_is_not_found(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Verify a clear on a page of another book is not found, queues nothing and deletes nothing.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        _, other_record = await fx_kit.seed_book()
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        queued = len(fx_kit.board.put_jobs)
        with pytest.raises(NotFoundError):
            await fx_kit.page_history().start_clear(fx_open_book(actor, other_record), address_of(key))
        expect(fx_kit.board.put_jobs[queued:] == [])
        expect(len(await history_of(fx_kit, actor, book_id, key)) == 1)
        assert_expectations()

    async def test_a_clear_asked_for_during_a_collection_waits_behind_it_and_clears_after(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear is queued behind a collection, which may delete versions, and deletes the step once it ends.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, version = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        written = len(await history_of(fx_kit, actor, book_id, key))
        collection = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        job = await queued_clear(fx_kit, actor, book_id, key)
        waiting = len(await history_of(fx_kit, actor, book_id, key))
        await fx_kit.work_queue()
        ended = stored_job(fx_kit, job.id)
        state, kept = await fx_open_book.databases.open(book_id).read(
            lambda repos: (repos.page_step_states.find(key), repos.page_versions.find(version.id))
        )
        expect((job.kind, job.state, waiting) == (JobKind.CLEAR_STEP, JobState.QUEUED, written))
        expect(ended.state is JobState.SUCCEEDED)
        expect(started_after(fx_kit, job.id, collection.id))
        expect(await history_of(fx_kit, actor, book_id, key) == [])
        expect((state, kept) == (None, None))
        expect(not await has_files(fx_kit, book_id, version))
        assert_expectations()

    @pytest.mark.parametrize('state', [JobState.QUEUED, JobState.RUNNING])
    async def test_a_preview_of_the_book_is_cancelled_and_the_clear_goes_on(
        self, fx_kit: ProcessingKit, state: JobState, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear takes the book from a preview, queued or running, instead of waiting behind it.

        The editor of a step asks for a preview when the step is opened, so a clear a moment later finds one. The
        preview is cancelled and announced, as a run cancels it, and the clear deletes what it was asked to.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param state: Whether the preview is queued, or the board has taken it and a task of it is under way.
        :type state: JobState
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, version = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        # The preview is of another page, so the version it makes while its step is held is none of those the clear deletes
        other, _ = await fx_kit.seed_scan_page(book_id, order_key=OTHER_ORDER_KEY)
        await fx_kit.seed_base_version(book_id, other)
        async with previewed(fx_kit, actor, book_id, other, state) as preview:
            job = await queued_clear(fx_kit, actor, book_id, key)
        await fx_kit.work_queue()
        announced = [
            (event.job.id, event.job.state) for event in fx_kit.events.published if isinstance(event, JobChanged)
        ]
        left, kept = await fx_open_book.databases.open(book_id).read(
            lambda repos: (repos.page_step_states.find(key), repos.page_versions.find(version.id))
        )
        expect(fx_kit.board.get(preview.id).state is JobState.CANCELLED)
        expect((preview.id, JobState.CANCELLED) in announced)
        expect(stored_job(fx_kit, job.id).state is JobState.SUCCEEDED)
        expect(await history_of(fx_kit, actor, book_id, key) == [])
        expect((left, kept) == (None, None))
        assert_expectations()

    @pytest.mark.parametrize('active', [JobKind.RUN_STAGE, JobKind.MEASURE_BOOK])
    async def test_a_clear_waits_behind_a_run_or_a_measure_and_clears_once_it_ended(
        self, fx_kit: ProcessingKit, active: JobKind, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear asked for while a run or a measure of the book is queued is a job that waits behind it.

        The earlier job may read the versions the clear deletes, so the clear changes nothing until it has ended, and
        then deletes the step on the page as on a free book.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param active: The kind of the job that is queued.
        :type active: JobKind
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        written = len(await history_of(fx_kit, actor, book_id, key))
        earlier = await fx_kit.starter.enqueue(await open_book(fx_kit, book_id), active, StageRun(stage=Stage.GEOMETRY))
        job = await queued_clear(fx_kit, actor, book_id, key)
        waiting = (stored_job(fx_kit, earlier.id).state, len(await history_of(fx_kit, actor, book_id, key)))
        await fx_kit.work_queue()
        ended = stored_job(fx_kit, job.id)
        left = await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_step_states.find(key))
        expect((job.state, waiting) == (JobState.QUEUED, (JobState.QUEUED, written)))
        expect(ended.state is JobState.SUCCEEDED)
        expect(started_after(fx_kit, job.id, earlier.id))
        expect(await history_of(fx_kit, actor, book_id, key) == [])
        expect(left is None)
        assert_expectations()

    async def test_a_clear_whose_step_left_the_recipes_by_its_turn_fails_and_deletes_nothing(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the step is checked again when the job runs, and a step no recipe holds any longer fails the job.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, version = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)
        job = await queued_clear(fx_kit, actor, book_id, key)
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[Step(processor_key=FAKE_KEY)]))
        await fx_kit.work_queue()
        ended = stored_job(fx_kit, job.id)
        state, kept = await fx_open_book.databases.open(book_id).read(
            lambda repos: (repos.page_step_states.find(key), repos.page_versions.find(version.id))
        )
        expect((ended.state, str(key.step_id) in ended.error) == (JobState.FAILED, True))
        expect(len(await history_of(fx_kit, actor, book_id, key)) == 1)
        expect(state is not None)
        expect(kept is not None)
        assert_expectations()

    async def test_a_step_that_is_in_no_recipe_does_not_cancel_the_preview(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a clear of an unknown step as not found before it queues anything or takes the book from a preview.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        preview = await fx_kit.starter.enqueue(await open_book(fx_kit, book_id), JobKind.PREVIEW_STEP)
        queued = len(fx_kit.board.put_jobs)

        with pytest.raises(NotFoundError):
            await fx_kit.page_history().start_clear(
                fx_open_book(actor, book_id), address_of(evolve(key, step_id=StepId(uuid4())))
            )

        expect(fx_kit.board.get(preview.id).state is JobState.QUEUED)
        expect(fx_kit.board.put_jobs[queued:] == [])
        assert_expectations()

    async def test_a_step_that_no_recipe_of_the_stage_has_is_not_found_and_deletes_nothing(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a clear of a step that is in no recipe, as the listing of its versions does, and delete nothing.

        The step is first an identifier the book never had, and then the step of the page once every recipe let go of
        it, which the book keeps with what the page holds for it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, version = await ran_geometry(fx_kit)
        key = await step_key(fx_kit, book_id, page)
        await PageValues(fx_kit, actor, book_id).set(key, STRENGTH_PARAMETER, STRONGER)

        with pytest.raises(NotFoundError):
            await fx_kit.page_history().start_clear(
                fx_open_book(actor, book_id), address_of(evolve(key, step_id=StepId(uuid4())))
            )

        state, kept = await fx_open_book.databases.open(book_id).read(
            lambda repos: (repos.page_step_states.find(key), repos.page_versions.find(version.id))
        )
        expect(len(await history_of(fx_kit, actor, book_id, key)) == 1)
        expect(state is not None)
        expect(kept is not None)

        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[Step(processor_key=FAKE_KEY)]))
        with pytest.raises(NotFoundError):
            await fx_kit.page_history().start_clear(fx_open_book(actor, book_id), address_of(key))
        assert_expectations()


class TestClearAfterTheRecipeChanged:
    """Tests for PageHistoryService.clear of a step whose recipe changed since the page was run."""

    @pytest.mark.parametrize(
        ('count', 'off', 'cleared'),
        [
            pytest.param(2, 1, 1, id='the-last-step-switched-off-and-cleared'),
            pytest.param(3, 0, 1, id='the-step-before-the-cleared-one-switched-off'),
        ],
    )
    async def test_a_cleared_page_stays_out_of_date_once_the_step_switched_off_is_on_again(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener, count: int, off: int, cleared: int
    ) -> None:
        """Verify a page left short of its run by a clear is not taken as run once the recipe gives that run again.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        :param count: How many steps the recipe has.
        :type count: int
        :param off: Index of the step switched off before the clear and on again after it.
        :type off: int
        :param cleared: Index of the step cleared.
        :type cleared: int
        """
        actor, book_id, page, step_ids, _ = await ran_steps(fx_kit, count=count)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        steps = list(recipe.steps)
        steps[off] = evolve(steps[off], enabled=False)
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=steps))
        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[cleared])
        )

        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=list(recipe.steps)))

        record = await stage_of(book_id, page, Stage.GEOMETRY, databases=fx_kit.databases)
        assert record.state is StageState.STALE

    async def test_a_step_cleared_after_the_step_before_it_was_switched_off_takes_only_its_own_result(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear finds the result of its step by the step, whatever place the step stands at now.

        Both steps run one processor, so after the first is switched off the second stands at the place the first
        stood at when the page was run. The clear of the second takes its own result and leaves the first one.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        first, second = recipe.steps
        await fx_kit.edit_recipe(
            actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[evolve(first, enabled=False), second])
        )

        cleared = await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )

        left = await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_versions.list_for_page(page.id))
        expect([deleted.id for deleted in cleared.versions] == [made[1].id])
        expect(made[0].id in {version.id for version in left})
        assert_expectations()

    async def test_a_result_that_names_no_step_is_stood_on_as_the_step_of_its_place(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the stage left on a version made before the versions named their step stops at the step of its place.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        await fx_open_book.databases.open(book_id).change(
            lambda repos, _book_record: repos.page_versions.update(evolve(made[0], step_id=None))
        )

        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )

        stored = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
        )
        expect((stored.head_version_id, stored.through_step_id) == (made[0].id, step_ids[0]))
        assert_expectations()

    async def test_a_clear_that_falls_back_on_a_step_switched_off_stops_at_the_step_that_is_on_before_it(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the stage left on the result of a step that is off stops at the last step that is on before that step.

        The page is run through four steps of one processor, the second is switched off and the third is cleared, so
        the stage stands on the result of the second. The place of that result among the steps that are on is the one
        of the cleared step, which must not be named.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit, count=4)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        first, second, third, fourth = recipe.steps
        await fx_kit.edit_recipe(
            actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[first, evolve(second, enabled=False), third, fourth])
        )

        await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[2])
        )

        stored = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
        )
        expect((stored.head_version_id, stored.through_step_id) == (made[1].id, step_ids[0]))
        assert_expectations()

    async def test_a_clear_of_a_step_that_took_over_a_result_leaves_no_version_it_deletes(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear walks back past every version it deletes before it chooses the version the page stands on.

        The page is run through three steps of one processor. The first is switched off and the last set to fail, so
        the next run of the second finds the version the first made and takes it over, and the failed stage keeps the
        result of the last. The chain then names the second step twice, and its clear deletes the whole chain, so the
        stage is left with no current version.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit, count=3)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        first, second, third = recipe.steps
        failing = evolve(third, params={**third.params, FAILING_PARAMETER: True})
        await fx_kit.edit_recipe(
            actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[evolve(first, enabled=False), second, failing])
        )
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        cleared = await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[1])
        )

        record = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.find(PageStageKey(page.id, Stage.GEOMETRY))
        )
        expect({deleted.id for deleted in cleared.versions} >= {version.id for version in made})
        expect(record is None)
        assert_expectations()

    async def test_a_step_cleared_after_the_steps_were_swapped_takes_its_own_result_and_its_readers(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a clear of the first step after the steps swapped places takes the result it made, wherever it stands.

        The first step made the first version of the chain, and the second read it, so both go, and the stage is left
        with no current version, as after the clear of the first step of a recipe.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, page, step_ids, made = await ran_steps(fx_kit)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        first, second = recipe.steps
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[second, first]))

        cleared = await fx_kit.page_history().clear(
            fx_open_book(actor, book_id), PageStepKey(page.id, Stage.GEOMETRY, step_ids[0])
        )

        record = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.find(PageStageKey(page.id, Stage.GEOMETRY))
        )
        expect({deleted.id for deleted in cleared.versions} == {made[0].id, made[1].id})
        expect(record is None or record.head_version_id is None)
        assert_expectations()

    async def test_a_step_that_finds_its_result_made_by_another_step_takes_it_over(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify equal work of two steps is one version, which belongs to the step that ran last.

        The second step is switched off and the first, of the same processor and settings, reads what the second read
        before. A third step after them leaves the page to run again, so the run of the first finds the version the
        second made and names itself on it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, _, step_ids, made = await ran_steps(fx_kit, first_on=False)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.TEXT)
        first, second = recipe.steps
        await fx_kit.edit_recipe(
            actor,
            book_id,
            Stage.GEOMETRY,
            RecipeDraft(
                steps=[evolve(first, enabled=True), evolve(second, enabled=False), Step(processor_key=FAKE_KEY)]
            ),
        )
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        found = await fx_open_book.databases.open(book_id).read(lambda repos: repos.page_versions.find(made[0].id))
        expect(found is not None and found.step_id == step_ids[0])
        assert_expectations()
