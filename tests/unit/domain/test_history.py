"""Tests for the history of the changes of a step on a page."""

from datetime import timedelta
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.history import ChangeSource, PageHistoryEntry, StepHistory
from bookreviver.domain.ids import PageHistoryEntryId, PageId
from bookreviver.domain.page_steps import StepLayer
from tests.harness.builders.domain import (
    EPOCH,
    make_page_history_entry,
    make_page_step_state,
)

PAGE_ID: PageId = PageId(uuid4())


class TestPageHistoryEntryBetween:
    """Tests for PageHistoryEntry.between."""

    def test_the_change_holds_the_layer_before_and_after_and_the_time_of_the_new_state(self) -> None:
        """Verify the change names the page, the step and the layer, and carries the content on both sides."""
        before = make_page_step_state(page_id=PAGE_ID, params={'max_angle': 3})
        after = evolve(make_page_step_state(page_id=PAGE_ID), updated_at=EPOCH + timedelta(days=1))
        change = PageHistoryEntry.between(before, after, StepLayer.SETTINGS, ChangeSource.USER)
        expect((change.page_id, change.step_id, change.key) == (PAGE_ID, after.step_id, after.key))
        expect((change.before, change.after) == ({'max_angle': 3}, None))
        expect((change.source, change.batch_id, change.undoes) == (ChangeSource.USER, None, None))
        expect(change.created_at == after.updated_at)
        assert_expectations()


class TestStepHistory:
    """Tests for the stack of changes that can be taken back."""

    @staticmethod
    def _change(source: ChangeSource = ChangeSource.USER, undoes: PageHistoryEntry | None = None) -> PageHistoryEntry:
        """Build a change of the settings of the deskew step.

        :param source: What made the change.
        :type source: ChangeSource
        :param undoes: The change it takes back, or None.
        :type undoes: PageHistoryEntry | None
        :returns: The change.
        :rtype: PageHistoryEntry
        """
        return evolve(
            make_page_history_entry(page_id=PAGE_ID), source=source, undoes=None if undoes is None else undoes.id
        )

    def test_the_changes_an_undo_names_and_the_undos_do_not_stand(self) -> None:
        """Verify only a change that is no undo and that no undo names stands, oldest first."""
        first, second, third = (self._change() for _ in range(3))
        undo = self._change(ChangeSource.UNDO, second)
        history = StepHistory((first, second, undo, third))
        expect(history.standing == (first, third))
        expect(history.undone == {second.id})
        assert_expectations()

    def test_back_to_lists_the_change_and_the_later_ones_newest_first(self) -> None:
        """Verify an undo back to a change takes it and every standing change after it."""
        first, second, third = (self._change() for _ in range(3))
        assert StepHistory((first, second, third)).back_to(second.id) == (third, second)

    def test_back_to_a_change_that_does_not_stand_is_not_found(self) -> None:
        """Verify a change that was taken back, an undo and an unknown change cannot be taken back."""
        taken = self._change()
        undo = self._change(ChangeSource.UNDO, taken)
        history = StepHistory((taken, undo))
        for gone in (taken.id, undo.id, PageHistoryEntryId(uuid4())):
            with pytest.raises(NotFoundError):
                history.back_to(gone)
