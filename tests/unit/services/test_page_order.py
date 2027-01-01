"""Tests for the rules of the moves of PageService, over a book whose repositories are autospec mocks of their ports.

The book holds five pages with fixed order keys and no pagination section, and the builder of order keys is a mock, so
these tests check which neighbours a move asks keys between and which pages it writes with them. The order a book reads
after a move, a key another page holds and a page of another book are scenarios of the stored book and stay in
``tests/integration/services/test_page_order.py``.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import Mock, call, create_autospec, patch

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import AnchorInsideMovedPagesError
from bookreviver.domain.pages import PageAnchor
from bookreviver.domain.sides import Side
from bookreviver.ports.ordering import OrderKeys
from bookreviver.services.base_versions import BaseVersions
from bookreviver.services.book_steps import BookSteps
from bookreviver.services.pages import PageService
from bookreviver.services.pages_work import PageKeeping
from bookreviver.services.stage_records import StageRecords
from bookreviver.services.steps import StepRunner
from tests.harness.builders.book_mocks import MockedBook
from tests.harness.builders.domain import make_page, make_source

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.ids import PageId, SourceId
    from bookreviver.domain.pages import Page

pytestmark = pytest.mark.anyio

CASE_ARG: str = 'case'
# The clock of the pages of the book, which a test fixes at ``MOMENT``
CLOCK: str = 'bookreviver.services.pages_work.datetime'
# A day after ``EPOCH``, the update time the builders give every page, so a page that keeps its old time fails
MOMENT: datetime = datetime(2026, 1, 2, tzinfo=UTC)
# The order keys of the five pages of the book, first page first
KEYS: tuple[str, ...] = ('a0', 'a1', 'a2', 'a3', 'a4')
PAGES: tuple[Page, ...] = tuple(make_page(order_key=key) for key in KEYS)
# The keys the builder gives the moved pages, the first ones for a run of fewer
NEW_KEYS: tuple[str, ...] = ('a05', 'a06', 'a07')
# The position the store answers for a page that moved
POSITION: int = 1
# The writes of the page port, as MockedBook names them
UPDATE: str = 'pages.update'
UPDATE_MANY: str = 'pages.update_many'
# The pages of the source, the first ones of the book
SOURCE_PAGES: int = 3


class SideCase(NamedTuple):
    """One move of a page next to an anchor, and the bounds its new key is asked between.

    :ivar moved: Index of the moved page in book order.
    :ivar anchor: Index of the anchor page in book order.
    :ivar side: Side of the anchor page.
    :ivar lower: The lower bound the key is asked between.
    :ivar upper: The upper bound the key is asked between, None at the end of the book.
    """

    moved: int
    anchor: int
    side: Side
    lower: str | None
    upper: str | None


class Moves:
    """The page service under test, over a mocked book holding the five pages and a mocked builder of order keys.

    :ivar mocked: The book, whose stubs answer the reads of a move and of the overview of a page.
    :ivar keys: The builder of order keys, which answers as many of ``NEW_KEYS`` as it is asked for.
    :ivar service: The service, whose other collaborators are autospec mocks a move never calls.
    """

    def __init__(self) -> None:
        """Hold the five pages and answer every read a move and the overview of a page make."""
        self.mocked = MockedBook()
        self.mocked.hold_pages(PAGES)
        stubs = self.mocked.mocks

        stubs.pages.count_before.return_value = POSITION
        stubs.pagination_sections.list_all.return_value = []
        stubs.page_versions.list_base_versions.return_value = []
        stubs.page_versions.list_by_ids.return_value = []
        stubs.page_stages.list_for_pages.return_value = []
        stubs.scans.list_by_ids.return_value = []

        self.keys: Mock = create_autospec(OrderKeys, spec_set=True, instance=True)
        self.keys.spread.side_effect = _new_keys

        self.service = PageService(
            keeping=PageKeeping(
                order_keys=self.keys,
                base_versions=create_autospec(BaseVersions, instance=True),
                runner=create_autospec(StepRunner, instance=True),
                book_steps=create_autospec(BookSteps, instance=True),
                records=create_autospec(StageRecords, instance=True),
            )
        )

    def pages_written(self) -> list[Page]:
        """Read the pages the writes of the page port were given.

        :returns: The pages written, in the order given.
        :rtype: list[Page]
        """
        stubs = self.mocked.mocks.pages
        one = [made.args[0] for made in stubs.update.call_args_list]
        many = [page for made in stubs.update_many.call_args_list for page in made.args[0]]
        return [*one, *many]

    def written(self) -> list[tuple[PageId, str]]:
        """Read the pages the writes of the page port were given, as identifiers and order keys.

        :returns: The pages written, each as its identifier and its new order key, in the order given.
        :rtype: list[tuple[PageId, str]]
        """
        return [(page.id, page.order_key) for page in self.pages_written()]


def _new_keys(*, lower: str | None, upper: str | None, count: int) -> list[str]:
    """Answer a request for the keys of a run with the first of ``NEW_KEYS``, whatever the bounds.

    :param lower: The lower bound, which the answer does not read.
    :type lower: str | None
    :param upper: The upper bound, which the answer does not read.
    :type upper: str | None
    :param count: How many keys are asked for.
    :type count: int
    :returns: The first ``count`` keys of ``NEW_KEYS``.
    :rtype: list[str]
    """
    del lower, upper
    return list(NEW_KEYS[:count])


def _anchor(index: int, side: Side = Side.AFTER) -> PageAnchor:
    """Name a place next to one of the five pages.

    :param index: Index of the anchor page in book order.
    :type index: int
    :param side: Side of the anchor page.
    :type side: Side
    :returns: The anchor.
    :rtype: PageAnchor
    """
    return PageAnchor(page_id=PAGES[index].id, side=side)


class TestMove:
    """Tests for PageService.move()."""

    @pytest.mark.parametrize(
        CASE_ARG,
        [
            SideCase(moved=4, anchor=2, side=Side.AFTER, lower=KEYS[2], upper=KEYS[3]),
            SideCase(moved=4, anchor=2, side=Side.BEFORE, lower=KEYS[1], upper=KEYS[2]),
            SideCase(moved=3, anchor=2, side=Side.AFTER, lower=KEYS[2], upper=KEYS[4]),
            SideCase(moved=4, anchor=0, side=Side.BEFORE, lower=None, upper=KEYS[0]),
        ],
        ids=['after', 'before', 'beside-itself', 'before-the-first-page'],
    )
    @patch(CLOCK, autospec=True)
    async def test_the_key_lies_between_the_anchor_and_its_neighbour(self, clock: Mock, case: SideCase) -> None:
        """Verify the page gets a key between the anchor and the page beside it, the moved page left out of the count.

        :param clock: The clock of the pages of the book, which answers ``MOMENT``.
        :type clock: Mock
        :param case: The move and the bounds of its key.
        :type case: SideCase
        """
        clock.now.return_value = MOMENT
        moves = Moves()

        moved = await moves.service.move(moves.mocked.book, PAGES[case.moved].id, _anchor(case.anchor, case.side))

        expect(moves.keys.spread.mock_calls == [call(lower=case.lower, upper=case.upper, count=1)])
        expect(moves.mocked.writes() == [UPDATE])
        expect(moves.written() == [(PAGES[case.moved].id, NEW_KEYS[0])])
        expect([page.updated_at for page in moves.pages_written()] == [MOMENT])
        expect((moved.page.order_key, moved.position) == (NEW_KEYS[0], POSITION))
        assert_expectations()

    async def test_the_page_itself_as_its_anchor_conflicts_and_writes_nothing(self) -> None:
        """Verify a page cannot be put next to itself."""
        moves = Moves()

        with pytest.raises(AnchorInsideMovedPagesError):
            await moves.service.move(moves.mocked.book, PAGES[1].id, _anchor(1))

        assert moves.mocked.writes() == []


class TestMoveGroup:
    """Tests for PageService.move_group()."""

    @patch(CLOCK, autospec=True)
    async def test_the_group_keeps_its_book_order_in_one_run(self, clock: Mock) -> None:
        """Verify pages named out of book order get the keys of one run in the order the book has them.

        :param clock: The clock of the pages of the book, which answers ``MOMENT``.
        :type clock: Mock
        """
        clock.now.return_value = MOMENT
        moves = Moves()

        await moves.service.move_group(moves.mocked.book, [PAGES[3].id, PAGES[1].id], _anchor(4))

        expect(moves.keys.spread.mock_calls == [call(lower=KEYS[4], upper=None, count=2)])
        expect(moves.mocked.writes() == [UPDATE_MANY])
        expect(moves.written() == [(PAGES[1].id, NEW_KEYS[0]), (PAGES[3].id, NEW_KEYS[1])])
        expect([page.updated_at for page in moves.pages_written()] == [MOMENT, MOMENT])
        assert_expectations()

    async def test_an_anchor_inside_the_group_conflicts_and_writes_nothing(self) -> None:
        """Verify a group cannot be put next to one of its own pages."""
        moves = Moves()

        with pytest.raises(AnchorInsideMovedPagesError):
            await moves.service.move_group(moves.mocked.book, [PAGES[1].id, PAGES[2].id], _anchor(2, Side.BEFORE))

        assert moves.mocked.writes() == []


class TestMoveSource:
    """Tests for PageService.move_source()."""

    @staticmethod
    def _source_holding(moves: Moves, pages: Sequence[Page]) -> SourceId:
        """Make the book hold a source whose scans the given pages are cut from.

        :param moves: The service and its book.
        :type moves: Moves
        :param pages: The pages of the source, in book order.
        :type pages: Sequence[Page]
        :returns: The identifier of the source.
        :rtype: SourceId
        """
        source = make_source()
        moves.mocked.mocks.sources.get.return_value = source
        moves.mocked.mocks.pages.list_for_source.return_value = list(pages)
        return source.id

    async def test_every_page_of_the_source_moves_in_one_run(self) -> None:
        """Verify the pages of the source get the keys of one run after the anchor, in their book order."""
        moves = Moves()
        source_id = self._source_holding(moves, PAGES[:SOURCE_PAGES])

        await moves.service.move_source(moves.mocked.book, source_id, _anchor(4))

        expect(moves.keys.spread.mock_calls == [call(lower=KEYS[4], upper=None, count=SOURCE_PAGES)])
        expect(moves.written() == list(zip((page.id for page in PAGES[:SOURCE_PAGES]), NEW_KEYS, strict=True)))
        assert_expectations()

    async def test_a_source_without_pages_writes_nothing(self) -> None:
        """Verify a source whose pages were all deleted or never made is no error and changes nothing."""
        moves = Moves()
        source_id = self._source_holding(moves, [])

        await moves.service.move_source(moves.mocked.book, source_id, _anchor(0, Side.BEFORE))

        assert moves.mocked.writes() == []

    async def test_an_anchor_among_the_pages_of_the_source_conflicts(self) -> None:
        """Verify the source cannot be put next to one of its own pages."""
        moves = Moves()
        source_id = self._source_holding(moves, PAGES[:SOURCE_PAGES])

        with pytest.raises(AnchorInsideMovedPagesError):
            await moves.service.move_source(moves.mocked.book, source_id, _anchor(1))

        assert moves.mocked.writes() == []
