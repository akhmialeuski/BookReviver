"""Tests for the state of a step on a page and the edits a user makes there."""

import json
import re
from datetime import timedelta
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Line, Point, Rotation
from bookreviver.domain.ids import PageId, StorageKey
from bookreviver.domain.page_steps import PageEdit, StepLayer
from bookreviver.domain.versions import VERSION_ID_PATTERN
from tests.harness.builders.domain import (
    EPOCH,
    make_page_edit,
    make_page_step_state,
)

PAGE_ID: PageId = PageId(uuid4())


class TestPageEditHashOf:
    """Tests for PageEdit.hash_of()."""

    def test_equal_edits_have_equal_hashes_of_16_digits(self) -> None:
        """Verify the same line and the same mask hash alike, so an old edit finds its old version again."""
        line = Line(start=Point(x=1100, y=0), end=Point(x=1104, y=1561))
        first = PageEdit.hash_of(line, 'a' * 64)
        again = PageEdit.hash_of(Line(start=Point(x=1100, y=0), end=Point(x=1104, y=1561)), 'a' * 64)
        assert (first == again, re.fullmatch(VERSION_ID_PATTERN, first) is not None) == (True, True)

    @pytest.mark.parametrize(
        ('geometry', 'mask_sha256'),
        [(Rotation(degrees=1.5), None), (None, 'b' * 64), (Rotation(degrees=1.0), 'b' * 64)],
        ids=['other-angle', 'mask-only', 'angle-and-mask'],
    )
    def test_any_change_of_the_edit_changes_its_hash(self, geometry: Rotation | None, mask_sha256: str | None) -> None:
        """Verify the shape and the mask each move the hash.

        :param geometry: Shape of the edit under test.
        :type geometry: Rotation | None
        :param mask_sha256: Digest of the mask of the edit under test.
        :type mask_sha256: str | None
        """
        assert PageEdit.hash_of(geometry, mask_sha256) != PageEdit.hash_of(Rotation(degrees=1.0), None)


class TestPageStepState:
    """Tests for the settings and the edit a page keeps for a step."""

    def test_a_state_with_no_setting_and_no_edit_is_empty(self) -> None:
        """Verify a state is empty only while it holds neither of its two layers."""
        edit = make_page_edit(page_id=PAGE_ID)
        states = [
            make_page_step_state(page_id=PAGE_ID),
            make_page_step_state(page_id=PAGE_ID, params={'max_angle': 3}),
            make_page_step_state(page_id=PAGE_ID, edit=edit),
        ]
        assert [state.is_empty for state in states] == [True, False, False]

    def test_key_names_the_page_the_stage_and_the_step(self) -> None:
        """Verify the key a repository stores the state under is the one of its page, stage and step."""
        state = make_page_step_state(page_id=PAGE_ID)
        assert (state.key.page_id, state.key.stage, state.key.step_id) == (PAGE_ID, state.stage, state.step_id)

    def test_a_layer_reads_back_what_it_was_written_from(self) -> None:
        """Verify the settings and the edit survive ``layer`` and ``with_layer``, and an empty layer is None."""
        edit = make_page_edit(page_id=PAGE_ID)
        state = make_page_step_state(page_id=PAGE_ID, params={'max_angle': 3}, edit=edit)
        empty = make_page_step_state(page_id=PAGE_ID)
        rebuilt = empty.with_layer(StepLayer.SETTINGS, state.layer(StepLayer.SETTINGS), EPOCH)
        rebuilt = rebuilt.with_layer(StepLayer.HAND, state.layer(StepLayer.HAND), EPOCH)
        expect(rebuilt == state)
        expect((empty.layer(StepLayer.SETTINGS), empty.layer(StepLayer.HAND)) == (None, None))
        expect(state.with_layer(StepLayer.SETTINGS, None, EPOCH).params == {})
        expect(state.with_layer(StepLayer.HAND, None, EPOCH).edit is None)
        assert_expectations()

    def test_the_type_of_the_step_is_no_layer_a_page_keeps(self) -> None:
        """Verify reading or writing the type as a layer is a conflict, since the recipe keeps the type."""
        state = make_page_step_state(page_id=PAGE_ID)
        with pytest.raises(ConflictError):
            state.layer(StepLayer.TYPE)
        with pytest.raises(ConflictError):
            state.with_layer(StepLayer.TYPE, None, EPOCH)


class TestPageEditSnapshot:
    """Tests for the snapshot of an edit that the history keeps."""

    def test_snapshot_is_json_and_rebuilds_the_edit(self) -> None:
        """Verify the snapshot holds JSON types only, and the edit it rebuilds has the shape, the hash and the mask."""
        edit = evolve(make_page_edit(page_id=PAGE_ID), mask_key=StorageKey('edits/mask.png'))
        snapshot = edit.to_snapshot()
        rebuilt = PageEdit.from_snapshot(edit.key, snapshot, edit.updated_at)
        expect(snapshot == json.loads(json.dumps(snapshot)))
        expect(rebuilt == edit)
        assert_expectations()

    def test_the_time_of_the_save_is_not_part_of_the_snapshot(self) -> None:
        """Verify two saves of one shape at different times give the same snapshot."""
        edit = make_page_edit(page_id=PAGE_ID)
        assert edit.to_snapshot() == evolve(edit, updated_at=EPOCH + timedelta(days=1)).to_snapshot()
