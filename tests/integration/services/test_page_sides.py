"""Tests for the stages that go stale when a change of the places of the pages turns a page over to the other side."""

from typing import TYPE_CHECKING, NamedTuple

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.jobs import StageRun
from bookreviver.domain.pages import NewPage, NewPageOrigin, PageAnchor, PageKind
from bookreviver.domain.sides import Side
from bookreviver.domain.stages import Stage, StageState, StaleReason
from bookreviver.domain.step_values import ValueField, ValueScope, ValueTarget
from tests.harness.builders.domain import open_for
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import STRENGTH_PARAMETER

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from bookreviver.services.pages import PageService
    from tests.harness.adapters.database import LocatedBookDatabases
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

PAGE_COUNT: int = 4
CHECKED_STAGES: tuple[Stage, ...] = (Stage.GEOMETRY, Stage.CLEANUP)
GROUP: str = 'Index'
STRONGER: int = 3


class RanBook(NamedTuple):
    """A book whose checked stages ran on every page.

    :ivar book_id: The book.
    :ivar pages: Its pages, by the place they were seeded at.
    """

    book_id: BookId
    pages: list[Page]


class Reordering(NamedTuple):
    """A change of the places of the pages, and the pages of the four-page book it turns over to the other side.

    :ivar act: The use case that changes the places.
    :ivar turned: Indexes of the pages whose place changed by an odd number.
    """

    act: Callable[[PageService, Actor, RanBook, BookOpener], Awaitable[None]]
    turned: set[int]


async def _move(service: PageService, actor: Actor, book: RanBook, opener: BookOpener) -> None:
    """Put the first page after the third, so the second and the third move up by one place.

    :param service: The page service.
    :type service: PageService
    :param actor: Owner of the book.
    :type actor: Actor
    :param book: The book.
    :type book: RanBook
    :param opener: Opens the books of the test with their databases and their files.
    :type opener: BookOpener
    """
    await service.move(
        opener(actor, book.book_id),
        book.pages[0].id,
        PageAnchor(page_id=book.pages[2].id, side=Side.AFTER),
    )


async def _move_group(service: PageService, actor: Actor, book: RanBook, opener: BookOpener) -> None:
    """Put the second and the third page after the fourth, so they move down by one place.

    :param service: The page service.
    :type service: PageService
    :param actor: Owner of the book.
    :type actor: Actor
    :param book: The book.
    :type book: RanBook
    :param opener: Opens the books of the test with their databases and their files.
    :type opener: BookOpener
    """
    anchor = PageAnchor(page_id=book.pages[3].id, side=Side.AFTER)
    await service.move_group(opener(actor, book.book_id), [book.pages[1].id, book.pages[2].id], anchor)


async def _delete(service: PageService, actor: Actor, book: RanBook, opener: BookOpener) -> None:
    """Delete the first page, so every page after it moves up by one place.

    :param service: The page service.
    :type service: PageService
    :param actor: Owner of the book.
    :type actor: Actor
    :param book: The book.
    :type book: RanBook
    :param opener: Opens the books of the test with their databases and their files.
    :type opener: BookOpener
    """
    await service.delete(opener(actor, book.book_id), book.pages[0].id)


async def _insert(service: PageService, actor: Actor, book: RanBook, opener: BookOpener) -> None:
    """Add a placeholder before the second page, so every page from it on moves down by one place.

    :param service: The page service.
    :type service: PageService
    :param actor: Owner of the book.
    :type actor: Actor
    :param book: The book.
    :type book: RanBook
    :param opener: Opens the books of the test with their databases and their files.
    :type opener: BookOpener
    """
    new_page = NewPage(
        origin=NewPageOrigin.PLACEHOLDER,
        kind=PageKind.TEXT,
        anchor=PageAnchor(page_id=book.pages[1].id, side=Side.BEFORE),
    )
    await service.add(opener(actor, book.book_id), new_page)


REORDERINGS: dict[str, Reordering] = {
    'move': Reordering(_move, {1, 2}),
    'move-group': Reordering(_move_group, {1, 2}),
    'delete': Reordering(_delete, {1, 2, 3}),
    'insert': Reordering(_insert, {1, 2, 3}),
}


async def _ran_book(kit: ProcessingKit, valued: ValueScope | None) -> RanBook:
    """Seed a book of four text pages, give a part of them a value in the geometry stage, and run both checked stages.

    The value is set before the stages run, so every record is up to date with it when the test changes the places.

    :param kit: What the processing services of the test share, whose upkeep judges the records of the book.
    :type kit: ProcessingKit
    :param valued: The part of the pages that has a value for the step of the geometry stage, or None for no value.
    :type valued: ValueScope | None
    :returns: The book and its pages, by place.
    :rtype: RanBook
    """
    actor, book_id = await kit.seed_book()
    pages = [(await kit.seed_scan_page(book_id, order_key=f'a{number}'))[0] for number in range(PAGE_COUNT)]
    for page in pages:
        await kit.seed_base_version(book_id, page)
    if valued is ValueScope.GROUP:
        # A group has a value only while a page is in it, and the last page keeps its place in every reordering
        grouped = evolve(pages[-1], group_label=GROUP)
        await kit.databases.open(book_id).change(lambda repos, _book_record: repos.pages.update(grouped))
    if valued is not None:
        step = (await kit.recipe_of(actor, book_id, Stage.GEOMETRY)).steps[0]
        target = ValueTarget(scope=valued, group_label=GROUP if valued is ValueScope.GROUP else '')
        field = ValueField(stage=Stage.GEOMETRY, step_id=step.step_id, name=STRENGTH_PARAMETER, target=target)
        await kit.page_settings().change(open_for(actor, book_id), field, STRONGER)
    for stage in CHECKED_STAGES:
        await run_stage(kit, actor, book_id, StageRun(stage=stage))
    return RanBook(book_id=book_id, pages=pages)


async def _stale(book: RanBook, *, databases: LocatedBookDatabases) -> set[tuple[int, Stage]]:
    """Read which stages of which pages are stale.

    :param book: The book.
    :type book: RanBook
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    :returns: The index of the page in the original book order and the stage, of each stale record.
    :rtype: set[tuple[int, Stage]]
    """
    index = {page.id: place for place, page in enumerate(book.pages)}
    records = await databases.open(book.book_id).read(lambda repos: repos.page_stages.list_for_pages(list(index)))
    stale = [record for record in records if record.state is StageState.STALE]
    assert all(record.stale_reason is StaleReason.ORDER for record in stale)
    return {(index[record.page_id], record.stage) for record in stale}


class TestPagesTurnedOver:
    """Tests for the pages whose odd or even side changes when pages are moved, added or deleted."""

    @pytest.mark.parametrize('reordering', REORDERINGS.values(), ids=REORDERINGS.keys())
    async def test_the_pages_that_turned_over_go_stale_where_the_odd_pages_have_a_value(
        self,
        fx_kit: ProcessingKit,
        fx_service: Callable[[], PageService],
        fx_actor: Actor,
        reordering: Reordering,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify a page whose place changed by an odd number goes stale in the stage of the value, and no other does.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_service: Function building the service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param reordering: The change of the places and the pages it turns over.
        :type reordering: Reordering
        :param fx_open_book: Opens the books of the test with their databases and their files.
        :type fx_open_book: BookOpener
        """
        book = await _ran_book(fx_kit, ValueScope.ODD)
        await reordering.act(fx_service(), fx_actor, book, fx_open_book)
        assert await _stale(book, databases=fx_open_book.databases) == {
            (place, Stage.GEOMETRY) for place in reordering.turned
        }

    async def test_a_page_that_goes_back_to_its_side_is_up_to_date_again(
        self,
        fx_kit: ProcessingKit,
        fx_service: Callable[[], PageService],
        fx_actor: Actor,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify the pages a move turned over are up to date again once the page is moved back to its place.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_service: Function building the service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param fx_open_book: Opens the books of the test with their databases and their files.
        :type fx_open_book: BookOpener
        """
        book = await _ran_book(fx_kit, ValueScope.EVEN)
        await _move(fx_service(), fx_actor, book, opener=fx_open_book)
        turned = await _stale(book, databases=fx_open_book.databases)

        await fx_service().move(
            fx_open_book(fx_actor, book.book_id),
            book.pages[0].id,
            PageAnchor(page_id=book.pages[1].id, side=Side.BEFORE),
        )

        expect(turned == {(1, Stage.GEOMETRY), (2, Stage.GEOMETRY)})
        expect(await _stale(book, databases=fx_open_book.databases) == set())
        assert_expectations()

    @pytest.mark.parametrize('valued', [None, ValueScope.GROUP], ids=['no-value', 'group-value'])
    async def test_a_book_with_no_value_for_a_side_leaves_every_page_up_to_date(
        self,
        fx_kit: ProcessingKit,
        fx_service: Callable[[], PageService],
        fx_actor: Actor,
        valued: ValueScope | None,
        fx_open_book: BookOpener,
    ) -> None:
        """Verify moving a page leaves every stage fresh when no value is for the odd or the even pages.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_service: Function building the service for one request.
        :type fx_service: Callable[[], PageService]
        :param fx_actor: Account the service acts for.
        :type fx_actor: Actor
        :param valued: The part of the pages the one value of the book is for, or None.
        :type valued: ValueScope | None
        :param fx_open_book: Opens the books of the test with their databases and their files.
        :type fx_open_book: BookOpener
        """
        book = await _ran_book(fx_kit, valued)
        await _move(fx_service(), fx_actor, book, opener=fx_open_book)
        assert await _stale(book, databases=fx_open_book.databases) == set()
