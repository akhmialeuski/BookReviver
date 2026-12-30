"""Tests for the rules of PaginationService, over a book whose repositories are autospec mocks.

The reads of every test return one fixed state of the book, and the tests check what the service writes, returns and
raises. A rule that needs a later read to see an earlier write, such as the numbers a new section gives on read, is a
scenario of the database and stays in ``tests/integration/services/test_pagination.py``.
"""

from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import patch

import pytest
from attrs import asdict, evolve, fields_dict
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError, NotFoundError, ReversedRangeError
from bookreviver.domain.page_label_rules import ROMAN_MAX, LabelStyle
from bookreviver.domain.pages import PageKind
from bookreviver.domain.pagination import NumberDisplay, NumberedPage, PageNumbering, PaginationSectionDraft
from bookreviver.domain.slices import SliceRequest
from bookreviver.services.pagination import (
    AFTER_NUMBERED_PAGES,
    NUMBERED_PAGES,
    SECTION_CLASH,
    SKIPPED_KINDS,
    PaginationService,
)
from tests.harness.builders.book_mocks import MockedBook, found
from tests.harness.builders.domain import make_page, make_section
from tests.harness.builders.pagination import FIRST_NUMBER, HAND_WRITTEN, LAYOUT, PLATES, make_section_draft

if TYPE_CHECKING:
    from collections.abc import Sequence
    from unittest.mock import Mock

    from bookreviver.domain.pages import Page
    from bookreviver.domain.pagination import PaginationSection

pytestmark = pytest.mark.anyio

# The clock of the service, which a test fixes at ``MOMENT``, a day after the time the builders give a section
CLOCK: str = 'bookreviver.services.pagination.datetime'
MOMENT: datetime = datetime(2026, 1, 2, tzinfo=UTC)

SKIPPED: frozenset[PageKind] = frozenset({PageKind.COVER, PageKind.PLATE})
# The pages of the layout a numbering of the whole book counts when it skips the cover and the plate
COUNTED: list[int] = [1, 2, 4, 6]
# The name the mocked repository gives every section it stores, which tells what it stored from what it was given
STORED_NAME: str = 'As stored'
PREFIX: str = 'p. '
# The writes of the repositories, as MockedBook names them
ADD_SECTION: str = 'pagination_sections.add'
UPDATE_SECTION: str = 'pagination_sections.update'
DELETE_SECTION: str = 'pagination_sections.delete'
ADD_SECTIONS: str = 'pagination_sections.add_many'
UNPIN_PAGES: str = 'pages.update_many'
# The fields a section takes from its draft, which a test compares since the identifier and the times are new
DRAFT_FIELDS: frozenset[str] = frozenset(fields_dict(PaginationSectionDraft))


class NumberingCase(NamedTuple):
    """A style of numbering and the labels it gives the pages it numbers.

    :ivar style: Style of the numbers.
    :ivar bracketed: Whether the labels are enclosed in square brackets.
    :ivar labels: The labels of the numbers 10 to 13, which the four pages that are numbered get.
    """

    style: LabelStyle
    bracketed: bool
    labels: list[str]


NUMBERING_CASES: list[NumberingCase] = [
    NumberingCase(style=LabelStyle.ARABIC, bracketed=False, labels=['10', '11', '12', '13']),
    NumberingCase(style=LabelStyle.ARABIC, bracketed=True, labels=['[10]', '[11]', '[12]', '[13]']),
    NumberingCase(style=LabelStyle.ROMAN_LOWER, bracketed=False, labels=['x', 'xi', 'xii', 'xiii']),
    NumberingCase(style=LabelStyle.ROMAN_UPPER, bracketed=True, labels=['[X]', '[XI]', '[XII]', '[XIII]']),
    NumberingCase(style=LabelStyle.ALPHA_LOWER, bracketed=False, labels=['j', 'k', 'l', 'm']),
    NumberingCase(style=LabelStyle.NONE, bracketed=False, labels=['', '', '', '']),
]


class ClashCase(NamedTuple):
    """A section stored at the first page of the book, a draft at the same page, and whether they clash.

    :ivar stored: Kinds of the stored section, none for a section of the main flow.
    :ivar drafted: Kinds of the draft, none for a section of the main flow.
    :ivar clashes: Whether the service refuses the draft.
    """

    stored: frozenset[PageKind]
    drafted: frozenset[PageKind]
    clashes: bool


CLASH_CASES: list[ClashCase] = [
    ClashCase(stored=frozenset(), drafted=frozenset(), clashes=True),
    ClashCase(stored=PLATES, drafted=frozenset({PageKind.PLATE}), clashes=True),
    ClashCase(stored=frozenset(), drafted=PLATES, clashes=False),
    ClashCase(stored=frozenset({PageKind.FRONTISPIECE}), drafted=frozenset({PageKind.PLATE}), clashes=False),
]


def _pages(count: int) -> list[Page]:
    """Build the text pages of a book in book order.

    :param count: Number of pages.
    :type count: int
    :returns: The pages, whose order keys follow their places.
    :rtype: list[Page]
    """
    return [make_page(order_key=f'a{index}') for index in range(count)]


def _laid_out(*, manual_label: str | None = None) -> list[Page]:
    """Build the pages of ``LAYOUT`` in book order.

    :param manual_label: Label typed on every page, or None for none.
    :type manual_label: str | None
    :returns: The seven pages of the layout.
    :rtype: list[Page]
    """
    return [
        evolve(make_page(order_key=f'a{index}', kind=kind), included=included, manual_label=manual_label)
        for index, (kind, included) in enumerate(LAYOUT)
    ]


def _stored(section: PaginationSection) -> PaginationSection:
    """Answer a write of one section with the section as the repository stored it, told apart from what it was given.

    :param section: What the write was given.
    :type section: PaginationSection
    :returns: The section with the name the repository gives every section it stores.
    :rtype: PaginationSection
    """
    return evolve(section, name=STORED_NAME)


def _as_given(sections: Sequence[PaginationSection]) -> Sequence[PaginationSection]:
    """Answer a write of several sections with the sections it was given, as the port promises.

    :param sections: What the write was given.
    :type sections: Sequence[PaginationSection]
    :returns: The same sections.
    :rtype: Sequence[PaginationSection]
    """
    return sections


def _holding(pages: Sequence[Page], sections: Sequence[PaginationSection] = ()) -> MockedBook:
    """Build a book whose reads return the given pages and sections, and whose writes answer as stored.

    :param pages: The pages of the book in book order.
    :type pages: Sequence[Page]
    :param sections: The sections of the book in the order they were made.
    :type sections: Sequence[PaginationSection]
    :returns: The mocked book.
    :rtype: MockedBook
    """
    mocked = MockedBook()
    mocked.hold_pages(pages)

    by_id = {section.id: section for section in sections}
    repository = mocked.mocks.pagination_sections
    repository.list_all.return_value = list(sections)
    repository.get.side_effect = partial(found, by_id)

    repository.add.side_effect = _stored
    repository.update.side_effect = _stored
    repository.add_many.side_effect = _as_given

    return mocked


def _draft_of(section: PaginationSection) -> PaginationSectionDraft:
    """Give the fields a section took from its draft.

    :param section: A section the service wrote.
    :type section: PaginationSection
    :returns: The draft of the section.
    :rtype: PaginationSectionDraft
    """
    return PaginationSectionDraft(
        **asdict(section, recurse=False, filter=lambda attribute, _value: attribute.name in DRAFT_FIELDS)
    )


def _added(mocked: MockedBook) -> list[PaginationSection]:
    """Give the sections a numbering stored at once.

    :param mocked: The book the numbering ran on.
    :type mocked: MockedBook
    :returns: The sections ``add_many`` was given.
    :rtype: list[PaginationSection]
    """
    mocked.mocks.pagination_sections.add_many.assert_called_once()
    return list(mocked.mocks.pagination_sections.add_many.call_args.args[0])


class TestSections:
    """Tests for listing, making, changing and removing one section."""

    async def test_sections_are_listed_in_book_order_with_the_main_flow_first(self) -> None:
        """Verify the sections come in the order of the pages they start at, a series after the flow at one page."""
        pages = _pages(4)
        late = make_section(page=pages[3], minutes=0)
        series = make_section(page=pages[0], kinds=PLATES, minutes=1)
        flow = make_section(page=pages[0], minutes=2)
        mocked = _holding(pages, [late, series, flow])

        listed = await PaginationService().sections(mocked.book, SliceRequest())
        window = await PaginationService().sections(mocked.book, SliceRequest(offset=1, limit=1))

        expect((listed.items, listed.total) == ([flow, series, late], 3))
        expect((window.items, window.total) == ([series], 3))
        assert_expectations()

    async def test_a_section_is_stored_with_its_draft_and_writes_no_page(self) -> None:
        """Verify the section stored takes every field of the draft, comes back as stored, and writes no typed label."""
        pages = [make_page(order_key='a0'), evolve(make_page(order_key='a1'), manual_label=HAND_WRITTEN)]
        mocked = _holding(pages)
        draft = make_section_draft(pages[0], name=NUMBERED_PAGES, style=LabelStyle.ROMAN_LOWER, start=3, prefix=PREFIX)

        made = await PaginationService().add(mocked.book, draft)

        written = mocked.mocks.pagination_sections.add.call_args.args[0]

        expect(_draft_of(written) == draft)
        expect(made == _stored(written))
        expect(mocked.writes() == [ADD_SECTION])
        assert_expectations()

    @pytest.mark.parametrize(
        'case', CLASH_CASES, ids=['two-flows', 'series-sharing-a-kind', 'flow-and-series', 'series']
    )
    async def test_a_section_that_clashes_with_one_at_its_page_is_refused(self, case: ClashCase) -> None:
        """Verify two sections of the flow, or two series that share a kind, cannot start at one page.

        :param case: Kinds of the stored section and of the draft, and whether they clash.
        :type case: ClashCase
        """
        pages = _pages(2)
        mocked = _holding(pages, [make_section(page=pages[0], kinds=case.stored)])
        add = PaginationService().add(mocked.book, make_section_draft(pages[0], kinds=case.drafted))

        if case.clashes:
            with pytest.raises(ConflictError, match=SECTION_CLASH):
                await add
        else:
            await add

        assert mocked.mocks.pagination_sections.add.called is not case.clashes

    async def test_a_section_at_a_page_the_book_lacks_is_not_found(self) -> None:
        """Verify a draft that starts at a page of no page of the book stores nothing."""
        mocked = _holding(_pages(2))

        with pytest.raises(NotFoundError):
            await PaginationService().add(mocked.book, make_section_draft(make_page()))

        assert mocked.writes() == []

    @patch(CLOCK, autospec=True)
    async def test_an_update_keeps_the_identity_and_the_age_of_the_section(self, clock: Mock) -> None:
        """Verify the stored section takes the new draft, keeps its identifier and the time it was made, and is updated now.

        :param clock: The clock of the service.
        :type clock: Mock
        """
        clock.now.return_value = MOMENT
        pages = _pages(4)
        body = make_section(page=pages[2])
        mocked = _holding(pages, [body])
        draft = make_section_draft(pages[3], start=5, name=NUMBERED_PAGES)

        updated = await PaginationService().update(mocked.book, body.id, draft)

        written = mocked.mocks.pagination_sections.update.call_args.args[0]

        expect(_draft_of(written) == draft)
        expect((written.id, written.created_at, written.updated_at) == (body.id, body.created_at, MOMENT))
        expect(updated == _stored(written))
        expect(mocked.writes() == [UPDATE_SECTION])
        assert_expectations()

    async def test_an_update_at_its_own_page_does_not_clash_with_itself(self) -> None:
        """Verify a section of the flow keeps its first page and changes its rule."""
        pages = _pages(2)
        body = make_section(page=pages[0])
        mocked = _holding(pages, [body])

        await PaginationService().update(
            mocked.book, body.id, make_section_draft(pages[0], style=LabelStyle.ROMAN_LOWER)
        )

        assert mocked.writes() == [UPDATE_SECTION]

    async def test_an_update_onto_the_page_of_another_section_is_refused(self) -> None:
        """Verify a section of the flow cannot be moved to a page where another one starts, and nothing is written."""
        pages = _pages(4)
        flow, body = make_section(page=pages[0]), make_section(page=pages[2])
        mocked = _holding(pages, [flow, body])

        with pytest.raises(ConflictError, match=SECTION_CLASH):
            await PaginationService().update(mocked.book, body.id, make_section_draft(pages[0]))

        assert mocked.writes() == []

    async def test_a_section_the_book_lacks_cannot_be_changed_or_removed(self) -> None:
        """Verify an update and a removal of an unknown section are not found, and write nothing."""
        pages = _pages(2)
        mocked = _holding(pages)
        lost = make_section(page=pages[0])

        with pytest.raises(NotFoundError):
            await PaginationService().update(mocked.book, lost.id, make_section_draft(pages[1]))
        with pytest.raises(NotFoundError):
            await PaginationService().remove(mocked.book, lost.id)

        assert mocked.writes() == []

    async def test_a_removal_deletes_the_section(self) -> None:
        """Verify the section removed is deleted by its identifier."""
        pages = _pages(2)
        body = make_section(page=pages[0])
        mocked = _holding(pages, [body])

        await PaginationService().remove(mocked.book, body.id)

        mocked.mocks.pagination_sections.delete.assert_called_once_with(body.id)
        assert mocked.writes() == [DELETE_SECTION]


class TestNumberPages:
    """Tests for number() and preview_numbers(), which make the sections of a range of pages."""

    @pytest.mark.parametrize(
        'case', NUMBERING_CASES, ids=[f'{case.style}-{case.bracketed}' for case in NUMBERING_CASES]
    )
    async def test_the_preview_numbers_the_counted_pages_in_every_style(self, case: NumberingCase) -> None:
        """Verify the labels of a style, from 10, for the pages that are neither skipped nor kept out of the book.

        :param case: Style, brackets and the labels the four numbered pages get.
        :type case: NumberingCase
        """
        pages = _laid_out()
        mocked = _holding(pages)
        numbering = PageNumbering(
            first_page_id=pages[0].id,
            last_page_id=pages[-1].id,
            style=case.style,
            start=FIRST_NUMBER,
            bracketed=case.bracketed,
            skip_kinds=SKIPPED,
        )

        previewed = await PaginationService().preview_numbers(mocked.book, numbering)

        counted = [pages[index].id for index in COUNTED]
        expect(
            previewed
            == [NumberedPage(page_id=page_id, label=label) for page_id, label in zip(counted, case.labels, strict=True)]
        )
        expect(mocked.writes() == [])
        assert_expectations()

    async def test_the_preview_of_a_range_of_one_page_numbers_that_page(self) -> None:
        """Verify the first page of the range may be its last."""
        pages = _laid_out()
        mocked = _holding(pages)
        numbering = PageNumbering(
            first_page_id=pages[4].id, last_page_id=pages[4].id, style=LabelStyle.ROMAN_LOWER, start=7
        )

        previewed = await PaginationService().preview_numbers(mocked.book, numbering)

        assert previewed == [NumberedPage(page_id=pages[4].id, label='vii')]

    async def test_a_range_to_the_end_makes_its_flow_and_its_series_and_nothing_after_it(self) -> None:
        """Verify a numbering that runs to the end of the book stores its main-flow section and its series only."""
        pages = _laid_out()
        mocked = _holding(pages)

        await PaginationService().number(
            mocked.book,
            PageNumbering(
                first_page_id=pages[1].id,
                last_page_id=pages[-1].id,
                style=LabelStyle.ROMAN_LOWER,
                bracketed=True,
                skip_kinds=SKIPPED,
            ),
        )

        flow, series = _added(mocked)
        expect(
            (flow.first_page_id, flow.name, flow.style, flow.display, flow.kinds)
            == (pages[1].id, NUMBERED_PAGES, LabelStyle.ROMAN_LOWER, NumberDisplay.COUNTED, frozenset())
        )
        expect(
            (series.first_page_id, series.name, series.display, series.kinds)
            == (pages[1].id, SKIPPED_KINDS, NumberDisplay.NOT_COUNTED, SKIPPED)
        )
        expect(not mocked.mocks.pagination_sections.delete.called)
        assert_expectations()

    async def test_a_range_in_the_middle_is_closed_and_only_its_counted_pages_give_up_their_labels(self) -> None:
        """Verify the page after the range starts a section that does not count, and the skipped pages keep their labels.

        The range runs over a text page, a plate that is skipped, a text page and a page kept out of the book, so only
        the two text pages lose their typed labels.
        """
        pages = _laid_out(manual_label=HAND_WRITTEN)
        mocked = _holding(pages)

        await PaginationService().number(
            mocked.book,
            PageNumbering(
                first_page_id=pages[2].id,
                last_page_id=pages[5].id,
                style=LabelStyle.ARABIC,
                skip_kinds=frozenset({PageKind.PLATE}),
            ),
        )

        flow, series, closing = _added(mocked)
        unpinned = mocked.mocks.pages.update_many.call_args.args[0]

        expect((flow.first_page_id, series.first_page_id) == (pages[2].id, pages[2].id))
        expect(
            (closing.first_page_id, closing.name, closing.style, closing.display, closing.kinds)
            == (pages[6].id, AFTER_NUMBERED_PAGES, LabelStyle.NONE, NumberDisplay.NOT_COUNTED, frozenset())
        )

        expect([page.id for page in unpinned] == [pages[2].id, pages[4].id])
        expect(all(page.manual_label is None for page in unpinned))
        expect(mocked.writes() == [ADD_SECTIONS, UNPIN_PAGES])
        assert_expectations()

    @pytest.mark.parametrize(
        ('kinds', 'names'),
        [(frozenset(), [NUMBERED_PAGES]), (PLATES, [NUMBERED_PAGES, AFTER_NUMBERED_PAGES])],
        ids=['flow', 'series'],
    )
    async def test_a_range_is_closed_unless_a_section_of_the_flow_starts_after_it(
        self, kinds: frozenset[PageKind], names: list[str]
    ) -> None:
        """Verify a section of the flow at the page after the range ends the numbering, and a series does not.

        :param kinds: Kinds of the section that starts after the range, none for a section of the main flow.
        :type kinds: frozenset[PageKind]
        :param names: Names of the sections the numbering makes.
        :type names: list[str]
        """
        pages = _pages(5)
        mocked = _holding(pages, [make_section(page=pages[3], kinds=kinds)])

        await PaginationService().number(
            mocked.book, PageNumbering(first_page_id=pages[0].id, last_page_id=pages[2].id, style=LabelStyle.ARABIC)
        )

        assert [section.name for section in _added(mocked)] == names

    async def test_the_sections_that_start_inside_the_range_are_replaced(self) -> None:
        """Verify the sections from the first to the last page of the range go, while one before it stays.

        A series inside the range goes when it takes a skipped kind and stays when it takes none.
        """
        pages = _pages(6)

        before = make_section(page=pages[0], style=LabelStyle.ROMAN_LOWER)
        at_first = make_section(page=pages[2])
        inside = make_section(page=pages[3])
        at_last = make_section(page=pages[5])

        skipped_series = make_section(page=pages[4], kinds=frozenset({PageKind.PLATE}))
        other_series = make_section(page=pages[4], kinds=frozenset({PageKind.FRONTISPIECE}))
        mocked = _holding(pages, [before, at_first, inside, at_last, skipped_series, other_series])

        await PaginationService().number(
            mocked.book,
            PageNumbering(
                first_page_id=pages[2].id,
                last_page_id=pages[-1].id,
                style=LabelStyle.ARABIC,
                skip_kinds=frozenset({PageKind.PLATE}),
            ),
        )

        deleted = [call.args[0] for call in mocked.mocks.pagination_sections.delete.call_args_list]
        assert sorted(deleted) == sorted([at_first.id, inside.id, at_last.id, skipped_series.id])

    @pytest.mark.parametrize(
        ('first', 'last', 'error'),
        [(None, 1, NotFoundError), (4, None, NotFoundError), (4, 1, ReversedRangeError)],
        ids=['unknown-first-page', 'unknown-last-page', 'reversed'],
    )
    async def test_a_range_the_book_cannot_number_writes_nothing(
        self, first: int | None, last: int | None, error: type[Exception]
    ) -> None:
        """Verify a range that starts or ends at a page the book lacks, or runs backwards, is refused before any write.

        :param first: Index of the first page of the range, or None for a page the book lacks.
        :type first: int | None
        :param last: Index of the last page of the range, or None for a page the book lacks.
        :type last: int | None
        :param error: The error the range raises.
        :type error: type[Exception]
        """
        pages = _laid_out(manual_label=HAND_WRITTEN)
        mocked = _holding(pages)
        first_page, last_page = (make_page() if index is None else pages[index] for index in (first, last))

        with pytest.raises(error):
            await PaginationService().number(
                mocked.book,
                PageNumbering(first_page_id=first_page.id, last_page_id=last_page.id, style=LabelStyle.ARABIC),
            )

        assert mocked.writes() == []

    async def test_numbers_past_the_roman_limit_are_refused_before_any_write(self) -> None:
        """Verify a range that runs on to 4000 in Roman numerals neither stores a section nor drops a label."""
        pages = _laid_out(manual_label=HAND_WRITTEN)
        mocked = _holding(pages)
        numbering = PageNumbering(
            first_page_id=pages[0].id, last_page_id=pages[2].id, style=LabelStyle.ROMAN_UPPER, start=ROMAN_MAX - 1
        )

        with pytest.raises(ConflictError, match=str(ROMAN_MAX + 1)):
            await PaginationService().number(mocked.book, numbering)

        assert mocked.writes() == []
