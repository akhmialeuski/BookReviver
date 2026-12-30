"""Tests for LayoutBook on the SQLite file of a book: the places it finds from the numbers the pages print."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.images import Renditions
from bookreviver.domain.sides import PageSide
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.step_settings import LayoutParam
from bookreviver.domain.versions import ProcessorRef, VersionData, VersionState
from bookreviver.plugins.layout.blocks import LAYOUT_KEY, Layout
from bookreviver.plugins.layout.layout_book import LayoutBook
from bookreviver.plugins.layout.page_numbers import NumberPlace, PageNumbers
from tests.harness.builders.domain import make_page_stage, make_page_version, make_section

if TYPE_CHECKING:
    from collections.abc import Callable

    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import Page
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

ORDER_KEYS: tuple[str, ...] = ('a0', 'a1', 'a2', 'a3', 'a4', 'a5')
# The book numbers its pages from 61, and every page read its number in the middle of its foot
FIRST_NUMBER: int = 61
WIDTH, HEIGHT = 640, 900
FOOT: Rect = Rect(left=308, top=787, width=22, height=15)
LEFT_TO_THE_BOOK: dict[str, object] = {LayoutParam.BOOK_PAGE_NUMBERS: True, LayoutParam.PAGE_NUMBER_PLACES: []}
BOOK: LayoutBook = LayoutBook(LAYOUT_KEY)
# The places the reads at the foot give, one for each side, as the parameters keep them rounded
FOUND: list[dict[str, object]] = [
    NumberPlace(side=side, left=0.481, top=0.874, width=0.034, height=0.017).model_dump(mode='json')
    for side in (PageSide.LEFT, PageSide.RIGHT)
]
# A place the pages ran with before, a little higher than where they read their numbers now
EARLIER: NumberPlace = NumberPlace.of(PageSide.RIGHT, Rect(left=308, top=780, width=22, height=15), (WIDTH, HEIGHT))


async def seed_layouts(
    kit: ProcessingKit, reads: Callable[[int], str], params: MetadataMap | None = None, book: MetadataMap | None = None
) -> tuple[BookId, list[Page]]:
    """Store a book of six pages whose Layout read one number each at the foot, numbered from 61 by a section.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param reads: The number the page at each position read.
    :type reads: Callable[[int], str]
    :param params: The parameters the versions ran with, none unless given.
    :type params: MetadataMap | None
    :param book: The fields of the parameters the book gave the versions, none unless given.
    :type book: MetadataMap | None
    :returns: The book and its pages.
    :rtype: tuple[BookId, list[Page]]
    """
    _, book_id = await kit.seed_book()
    pages = [(await kit.seed_scan_page(book_id, order_key=key))[0] for key in ORDER_KEYS]
    bases = [await kit.seed_base_version(book_id, page) for page in pages]
    section = evolve(make_section(page=pages[0]), start=FIRST_NUMBER)

    def save(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Add the section and a current Layout version for every page.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        repos.pagination_sections.add(section)

        for position, (page, base) in enumerate(zip(pages, bases, strict=True)):
            data: dict[str, object] = {
                VersionData.SOURCE_WIDTH_PX: WIDTH,
                VersionData.SOURCE_HEIGHT_PX: HEIGHT,
                VersionData.NUMBER_READS: [
                    {PageNumbers.RECT_KEY: FOOT.to_data(), PageNumbers.READ_KEY: reads(position)}
                ],
            }

            version = evolve(
                make_page_version(page_id=page.id),
                stage=Stage.LAYOUT,
                processor=ProcessorRef(key=LAYOUT_KEY, version=Layout.spec.version),
                input_id=base.id,
                renditions=Renditions(ready=True),
                state=VersionState.READY,
                data=data,
                params=params or {},
                book=book,
            )

            repos.page_versions.add(version)
            repos.page_stages.save(
                make_page_stage(page_id=page.id, stage=Stage.LAYOUT, head_version_id=version.id, state=StageState.FRESH)
            )

    await kit.databases.open(book_id).change(save)
    return book_id, pages


async def asked(kit: ProcessingKit, book_id: BookId, ask: Callable[[BookContent], MetadataMap]) -> MetadataMap:
    """Ask the book step a question in a read of the book.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param ask: The question, given the content of the book.
    :type ask: Callable[[BookContent], MetadataMap]
    :returns: The answer.
    :rtype: MetadataMap
    """
    return await kit.databases.open(book_id).read(lambda repos: ask(BookContent(repos)))


class TestLayoutBook:
    """Tests for LayoutBook.from_book and LayoutBook.measured."""

    async def test_the_numbers_the_pages_print_give_the_place(self, fx_kit: ProcessingKit) -> None:
        """Give the place of the numbers the pages read when they are the numbers the section prints.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, _ = await seed_layouts(fx_kit, lambda position: str(FIRST_NUMBER + position))

        given = await asked(fx_kit, book_id, lambda book: BOOK.from_book(book, Stage.LAYOUT, LEFT_TO_THE_BOOK, {}))

        assert given == {LayoutParam.PAGE_NUMBER_PLACES: FOUND}

    async def test_numbers_that_are_not_the_printed_ones_give_no_place(self, fx_kit: ProcessingKit) -> None:
        """Give no place when what the pages read is not the number they print, and refuse to measure the book.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, _ = await seed_layouts(fx_kit, lambda position: str(position + 1))

        given = await asked(fx_kit, book_id, lambda book: BOOK.from_book(book, Stage.LAYOUT, LEFT_TO_THE_BOOK, {}))

        assert given == {}
        off = {**LEFT_TO_THE_BOOK, LayoutParam.BOOK_PAGE_NUMBERS: False}
        assert await asked(fx_kit, book_id, lambda book: BOOK.from_book(book, Stage.LAYOUT, off, {})) == {}
        assert await asked(fx_kit, book_id, lambda book: BOOK.measured(book, Stage.LAYOUT, [off], {}).steps[0]) == {}
        with pytest.raises(ConflictError):
            await asked(
                fx_kit, book_id, lambda book: BOOK.measured(book, Stage.LAYOUT, [LEFT_TO_THE_BOOK], {}).steps[0]
            )

    async def test_the_places_the_book_gave_the_pages_are_kept(self, fx_kit: ProcessingKit) -> None:
        """Give the places the book gave the current versions, so a run over a few pages keeps the places of the book.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        earlier: dict[str, object] = {LayoutParam.PAGE_NUMBER_PLACES: [EARLIER.model_dump(mode='json')]}
        book_id, _ = await seed_layouts(
            fx_kit, lambda position: str(FIRST_NUMBER + position), {**LEFT_TO_THE_BOOK, **earlier}, earlier
        )

        given = await asked(fx_kit, book_id, lambda book: BOOK.from_book(book, Stage.LAYOUT, LEFT_TO_THE_BOOK, {}))

        assert given == earlier

    async def test_places_a_recipe_gave_are_not_the_books(self, fx_kit: ProcessingKit) -> None:
        """Find the places from the pages when the versions ran with places a recipe gave, not the book.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        typed = {**LEFT_TO_THE_BOOK, LayoutParam.PAGE_NUMBER_PLACES: [EARLIER.model_dump(mode='json')]}
        book_id, _ = await seed_layouts(fx_kit, lambda position: str(FIRST_NUMBER + position), typed)

        given = await asked(fx_kit, book_id, lambda book: BOOK.from_book(book, Stage.LAYOUT, LEFT_TO_THE_BOOK, {}))

        assert given == {LayoutParam.PAGE_NUMBER_PLACES: FOUND}

    async def test_a_measure_writes_the_places_into_the_steps_that_name_numbers_by_the_book(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Write the places found from the pages into a step that names numbers by the book, and nothing into another.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, _ = await seed_layouts(fx_kit, lambda position: str(FIRST_NUMBER + position))
        off = {**LEFT_TO_THE_BOOK, LayoutParam.BOOK_PAGE_NUMBERS: False}

        measured = await fx_kit.databases.open(book_id).read(
            lambda repos: BOOK.measured(BookContent(repos), Stage.LAYOUT, [LEFT_TO_THE_BOOK, off], {})
        )

        assert list(measured.steps) == [{LayoutParam.PAGE_NUMBER_PLACES: FOUND}, {}]

    async def test_a_run_over_every_page_finds_the_places_again(self, fx_kit: ProcessingKit) -> None:
        """Find the places from what the pages read when the run goes over every page, and keep them on a run of one.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        earlier: dict[str, object] = {LayoutParam.PAGE_NUMBER_PLACES: [EARLIER.model_dump(mode='json')]}
        book_id, pages = await seed_layouts(
            fx_kit, lambda position: str(FIRST_NUMBER + position), {**LEFT_TO_THE_BOOK, **earlier}, earlier
        )
        every = [page.id for page in pages]

        whole = await fx_kit.databases.open(book_id).read(
            lambda repos: BOOK.for_run(BookContent(repos), Stage.LAYOUT, [LEFT_TO_THE_BOOK], {}, every)
        )
        one = await fx_kit.databases.open(book_id).read(
            lambda repos: BOOK.for_run(BookContent(repos), Stage.LAYOUT, [LEFT_TO_THE_BOOK], {}, every[:1])
        )

        assert list(whole) == [{LayoutParam.PAGE_NUMBER_PLACES: FOUND}]
        assert list(one) == [earlier]

    async def test_a_run_of_a_few_pages_keeps_the_places_most_pages_were_given(self, fx_kit: ProcessingKit) -> None:
        """Keep the places most pages were given, where a page whose run failed holds an older version of other places.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        given: dict[str, object] = {LayoutParam.PAGE_NUMBER_PLACES: FOUND}
        earlier: dict[str, object] = {LayoutParam.PAGE_NUMBER_PLACES: [EARLIER.model_dump(mode='json')]}
        book_id, pages = await seed_layouts(
            fx_kit, lambda position: str(FIRST_NUMBER + position), {**LEFT_TO_THE_BOOK, **given}, given
        )

        def keep_older(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Make the current version of the first page an older one, of the earlier places.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            stage = next(s for s in repos.page_stages.list_for_page(pages[0].id) if s.stage is Stage.LAYOUT)
            assert stage.head_version_id is not None
            older = make_page_version(page_id=pages[0].id, minutes=-1)

            version = evolve(
                repos.page_versions.get(stage.head_version_id),
                id=older.id,
                created_at=older.created_at,
                params={**LEFT_TO_THE_BOOK, **earlier},
                book=earlier,
            )

            repos.page_versions.add(version)
            repos.page_stages.save(evolve(stage, head_version_id=version.id))

        await fx_kit.databases.open(book_id).change(keep_older)
        one = await fx_kit.databases.open(book_id).read(
            lambda repos: BOOK.for_run(BookContent(repos), Stage.LAYOUT, [LEFT_TO_THE_BOOK], {}, [pages[1].id])
        )

        assert list(one) == [given]

    async def test_the_fresh_versions_of_a_run_stand_in_for_the_current_ones(self, fx_kit: ProcessingKit) -> None:
        """Find the places from what the first pass of a run read, where the current versions read no printed number.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, pages = await seed_layouts(fx_kit, lambda position: str(position + 1))
        positions = {page.id: position for position, page in enumerate(pages)}

        def run(content: BookContent) -> MetadataMap:
            """Run the step over every page with versions that read the printed numbers.

            :param content: The book of the transaction.
            :type content: BookContent
            :returns: What the book gives the step.
            :rtype: MetadataMap
            """
            fresh = {
                version.page_id: evolve(
                    version,
                    data={
                        **version.data,
                        VersionData.NUMBER_READS: [
                            {
                                PageNumbers.RECT_KEY: FOOT.to_data(),
                                PageNumbers.READ_KEY: str(FIRST_NUMBER + positions[version.page_id]),
                            }
                        ],
                    },
                )
                for version in content.pages.made_by(Stage.LAYOUT, LAYOUT_KEY)
            }
            return BOOK.for_run(content, Stage.LAYOUT, [LEFT_TO_THE_BOOK], fresh, list(positions))[0]

        assert await asked(fx_kit, book_id, run) == {LayoutParam.PAGE_NUMBER_PLACES: FOUND}
