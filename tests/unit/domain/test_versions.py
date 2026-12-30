"""Tests for the versions of a page and the identifier of the work that made them."""

import hashlib
import json
import re
from typing import Any
from uuid import uuid4

import pytest
from attrs import evolve, fields
from delayed_assert import assert_expectations, expect

from bookreviver.domain.ids import PageId, PageVersionId
from bookreviver.domain.images import Renditions
from bookreviver.domain.sides import PageSide
from bookreviver.domain.versions import (
    VERSION_ID_PATTERN,
    ProcessorRef,
    ResultMark,
    VersionInputs,
    VersionOrigin,
    VersionScale,
    physical_dpi,
)
from tests.harness.builders.domain import SPLIT_NONE, make_page_version

PAGE_ID: PageId = PageId(uuid4())
# A resolution a scanner writes, and the zero a broken scanner writes in its place; a scan has neither negative nor zero
SCANNER_DPI: int = 300
ZERO_DPI: int = 0
# A field of the parameters the book gives a step, one the step has of its own, and the input both read
BOOK_FIELD: str = 'page_width'
OWN_FIELD: str = 'margin_top'
FIELDS: dict[str, int] = {BOOK_FIELD: 1, OWN_FIELD: 1}
INPUT_ID: PageVersionId = PageVersionId('0123456789abcdef')


class TestPageVersion:
    """Tests for PageVersion invariants."""

    def test_renditions_past_their_first_version_are_rejected(self) -> None:
        """Verify a version's files are written once into its own directory, so they never get a second version."""
        version = make_page_version(page_id=PageId(uuid4()))
        with pytest.raises(ValueError, match='written once'):
            evolve(version, renditions=Renditions(version=Renditions.FIRST_VERSION + 1))

    def test_step_without_an_image_has_no_renditions(self) -> None:
        """Verify a version of a step without an image, such as recognition, carries no renditions."""
        version = make_page_version(page_id=PageId(uuid4()))
        assert evolve(version, renditions=None).renditions is None

    @pytest.mark.parametrize('version_id', ['8c21f0d7e4a6', '8C21F0D7E4A6B913', '../../../../etc/x'])
    def test_identifier_that_is_no_short_hash_is_rejected(self, version_id: str) -> None:
        """Reject an identifier that is not 16 lower-case hexadecimal digits, since it names a storage directory.

        :param version_id: Identifier that is no hash cut to 16 hexadecimal digits.
        :type version_id: str
        """
        with pytest.raises(ValueError, match='page version id'):
            evolve(make_page_version(page_id=PageId(uuid4())), id=PageVersionId(version_id))

    def test_a_version_has_an_image_only_when_its_files_are_ready(self) -> None:
        """Verify a stage can read a version with published files, and neither one being written nor one without."""
        version = make_page_version(page_id=PageId(uuid4()))
        expect(evolve(version, renditions=Renditions(ready=True)).has_image)
        expect(not evolve(version, renditions=Renditions(ready=False)).has_image)
        expect(not evolve(version, renditions=None).has_image)
        assert_expectations()

    def test_a_version_is_not_marked_until_the_user_marks_it(self) -> None:
        """Verify a new version carries no mark and no comment, which the user's notes then fill in."""
        version = make_page_version(page_id=PageId(uuid4()))
        assert (version.mark, version.comment) == (None, '')

    def test_mark_and_comment_are_no_input_of_the_step(self) -> None:
        """Verify the inputs of the step, which the identifier hashes, have no place for a mark or a comment."""
        inputs = {field.name for field in fields(VersionInputs)}
        assert not inputs & {'mark', 'comment'}

    def test_a_version_is_set_by_hand_only_when_its_step_read_a_manual_edit(self) -> None:
        """Verify the origin follows the hash of the manual edit and nothing else."""
        version = make_page_version(page_id=PageId(uuid4()))
        expect(version.origin is VersionOrigin.AUTO)
        expect(evolve(version, edit_hash='0123456789abcdef').origin is VersionOrigin.HAND)
        expect(
            [(origin.value, origin.label) for origin in VersionOrigin]
            == [('auto', 'Made by the step'), ('hand', 'Set by hand')]
        )
        assert_expectations()

    def test_mark_has_a_value_and_a_label_for_each_judgement(self) -> None:
        """Verify the values stored and sent over the API, and the labels the interface can show."""
        assert [(mark.value, mark.label) for mark in ResultMark] == [('good', 'Good'), ('bad', 'Bad')]


class TestVersionInputsIdentify:
    """Tests for VersionInputs.identify()."""

    def test_equal_work_gets_the_same_identifier_of_16_hexadecimal_digits(self) -> None:
        """Verify a repeated step gets the identifier of its first run, which is the cache key of its result."""
        page_id = PageId(uuid4())
        first = VersionInputs(page_id=page_id, processor=SPLIT_NONE).identify()
        again = VersionInputs(page_id=page_id, processor=SPLIT_NONE, params={}).identify()
        assert (first == again, re.fullmatch(VERSION_ID_PATTERN, first) is not None) == (True, True)

    @pytest.mark.parametrize(
        'changed',
        [
            {'page_id': PageId(uuid4())},
            {'processor': ProcessorRef(key='split.none', version='2')},
            {'processor': ProcessorRef(key='split.spread', version='1')},
            {'params': {'angle': 0.8}},
            {'input_id': PageVersionId('0123456789abcdef')},
            {'edit_hash': '0123456789abcdef'},
            {'scale': VersionScale.PREVIEW},
            {'side': PageSide.RIGHT},
            {'skipped': True},
        ],
        ids=['page', 'processor-version', 'processor-key', 'params', 'input', 'edit', 'scale', 'side', 'skipped'],
    )
    def test_any_change_of_what_produced_the_version_changes_its_identifier(self, changed: dict[str, Any]) -> None:
        """Verify each ingredient of the hash moves the identifier, so different work never shares a directory.

        :param changed: Keyword arguments that replace one ingredient of the reference call.
        :type changed: dict[str, Any]
        """
        reference: dict[str, Any] = {'page_id': PAGE_ID, 'processor': SPLIT_NONE}
        assert VersionInputs(**reference).identify() != VersionInputs(**{**reference, **changed}).identify()

    def test_the_two_sides_of_the_book_are_different_work(self) -> None:
        """Verify a page of a step that reads its side gets another identifier on the other side of the book."""
        left = VersionInputs(page_id=PAGE_ID, processor=SPLIT_NONE, side=PageSide.LEFT).identify()
        right = VersionInputs(page_id=PAGE_ID, processor=SPLIT_NONE, side=PageSide.RIGHT).identify()
        assert left != right

    def test_order_of_parameters_does_not_matter(self) -> None:
        """Verify the same parameters written in another order are the same work."""
        first = VersionInputs(page_id=PAGE_ID, processor=SPLIT_NONE, params={'a': 1, 'b': 2}).identify()
        second = VersionInputs(page_id=PAGE_ID, processor=SPLIT_NONE, params={'b': 2, 'a': 1}).identify()
        assert first == second

    def test_full_run_without_an_edit_keeps_the_identifier_it_had_before_edits_existed(self) -> None:
        """Verify the identifier of a base version stays the hash of the four older ingredients."""
        digest = hashlib.sha256(
            json.dumps([str(PAGE_ID), 'split.none', '1', {}, None], sort_keys=True, separators=(',', ':')).encode()
        )
        assert VersionInputs(page_id=PAGE_ID, processor=SPLIT_NONE).identify() == digest.hexdigest()[:16]


class TestVersionInputsMadeButFor:
    """Tests for VersionInputs.made_but_for."""

    @pytest.mark.parametrize(
        ('changed', 'made'),
        [
            ({'params': {BOOK_FIELD: 2, OWN_FIELD: 1}}, True),
            ({'params': {BOOK_FIELD: 1, OWN_FIELD: 2}}, False),
            ({'page_id': PageId(uuid4())}, False),
            ({'processor': ProcessorRef(key='split.none', version='2')}, False),
            ({'input_id': PageVersionId('fedcba9876543210')}, False),
            ({'edit_hash': '0123456789abcdef'}, False),
            ({'scale': VersionScale.PREVIEW}, False),
        ],
        ids=['field-of-the-book', 'own-field', 'page', 'processor', 'input', 'edit', 'scale'],
    )
    def test_only_the_fields_named_may_differ(self, changed: dict[str, Any], *, made: bool) -> None:
        """Verify a version is the work of the inputs when only a field the book gives differs, and not otherwise.

        :param changed: Keyword arguments that replace one ingredient of the version.
        :type changed: dict[str, Any]
        :param made: Whether the version counts as the work of the inputs.
        :type made: bool
        """
        inputs = VersionInputs(page_id=PAGE_ID, processor=SPLIT_NONE, params=FIELDS, input_id=INPUT_ID)
        version = evolve(make_page_version(page_id=PAGE_ID), processor=SPLIT_NONE, params=FIELDS, input_id=INPUT_ID)
        assert inputs.made_but_for(evolve(version, **changed), (BOOK_FIELD,)) is made

    @pytest.mark.parametrize('changed', [{'side': PageSide.LEFT}, {'skipped': True}], ids=['side', 'skipped'])
    def test_inputs_of_a_side_or_of_a_page_that_passes_match_no_version(self, changed: dict[str, Any]) -> None:
        """Verify no version counts for a step that reads the side, which a version does not record, or a leaf.

        :param changed: Keyword arguments that replace one ingredient of the inputs.
        :type changed: dict[str, Any]
        """
        inputs = VersionInputs(page_id=PAGE_ID, processor=SPLIT_NONE, params=FIELDS, input_id=INPUT_ID, **changed)
        version = evolve(make_page_version(page_id=PAGE_ID), processor=SPLIT_NONE, params=FIELDS, input_id=INPUT_ID)
        assert not inputs.made_but_for(version, (BOOK_FIELD,))


class TestPhysicalDpi:
    """Tests for physical_dpi."""

    @pytest.mark.parametrize('tag', [None, True, False, -SCANNER_DPI, ZERO_DPI, float('nan'), float('inf')])
    def test_invalid_tag_is_uncalibrated(self, tag: object) -> None:
        """Reject nonphysical scanner tags before scaling or encoding.

        :param tag: Invalid metadata.
        :type tag: object
        """
        assert physical_dpi(tag) is None
