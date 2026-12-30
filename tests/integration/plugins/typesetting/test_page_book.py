"""Tests for TypesetBook on the SQLite file of a book: the one body type the pages of the book are set in."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.images import Renditions
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.versions import ProcessorRef, VersionData, VersionState
from bookreviver.plugins.typesetting.page import KEY, TypesetPage
from bookreviver.plugins.typesetting.page_book import MAX_TYPE_SIZE, TYPE_SIZE, TypesetBook
from tests.harness.builders.domain import make_page_stage, make_page_version

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import Page
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

BOOK: TypesetBook = TypesetBook(KEY)
LEFT_TO_THE_BOOK: dict[str, object] = {TYPE_SIZE: 0.0}
GIVEN: dict[str, object] = {TYPE_SIZE: 11.0}
# What the pages of the book measured, the last one a page of no line of a few words
MEASURED: tuple[float, ...] = (10.0, 10.5, 9.75, 0.0)


async def seed_sets(kit: ProcessingKit, sizes: Sequence[float]) -> tuple[BookId, list[Page], list[PageVersion]]:
    """Store a book whose pages are set by the step, each measuring a body type.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param sizes: The body type each page measured, 0 for none.
    :type sizes: Sequence[float]
    :returns: The book, its pages and the current version of each.
    :rtype: tuple[BookId, list[Page], list[PageVersion]]
    """
    _, book_id = await kit.seed_book()
    pages = [(await kit.seed_scan_page(book_id, order_key=f'a{index}'))[0] for index in range(len(sizes))]
    bases = [await kit.seed_base_version(book_id, page) for page in pages]

    versions = [
        evolve(
            make_page_version(page_id=page.id),
            stage=Stage.TYPESETTING,
            processor=ProcessorRef(key=KEY, version=TypesetPage.spec.version),
            input_id=base.id,
            renditions=Renditions(ready=True),
            state=VersionState.READY,
            data={VersionData.MEASURED_BODY_SIZE: size},
        )
        for page, base, size in zip(pages, bases, sizes, strict=True)
    ]

    def save(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Add the versions and the records of the stage that name them as current.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        for version in versions:
            repos.page_versions.add(version)
            repos.page_stages.save(
                make_page_stage(
                    page_id=version.page_id,
                    stage=Stage.TYPESETTING,
                    head_version_id=version.id,
                    state=StageState.FRESH,
                )
            )

    await kit.databases.open(book_id).change(save)
    return book_id, pages, versions


async def asked[T](kit: ProcessingKit, book_id: BookId, ask: Callable[[BookContent], T]) -> T:
    """Ask the book step a question in a read of the book.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: The book.
    :type book_id: BookId
    :param ask: The question, given the content of the book.
    :type ask: Callable[[BookContent], T]
    :returns: The answer.
    :rtype: T
    """
    return await kit.databases.open(book_id).read(lambda repos: ask(BookContent(repos)))


class TestTypesetBook:
    """Tests for TypesetBook.from_book, TypesetBook.for_run and TypesetBook.measured."""

    async def test_the_book_takes_the_median_the_pages_measured(self, fx_kit: ProcessingKit) -> None:
        """Give a step that leaves the body type to the book the median of what its pages measured.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, _, _ = await seed_sets(fx_kit, MEASURED)

        given: MetadataMap = await asked(
            fx_kit, book_id, lambda book: BOOK.from_book(book, Stage.TYPESETTING, LEFT_TO_THE_BOOK, {})
        )

        assert given == {TYPE_SIZE: 10.0}

    async def test_a_step_with_its_own_size_is_given_nothing(self, fx_kit: ProcessingKit) -> None:
        """Give nothing to a step whose body type is set, so it keeps it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, _, _ = await seed_sets(fx_kit, MEASURED)

        given: Sequence[MetadataMap] = await asked(
            fx_kit,
            book_id,
            lambda book: BOOK.for_run(book, Stage.TYPESETTING, [LEFT_TO_THE_BOOK, GIVEN], {}, ()),
        )

        assert list(given) == [{TYPE_SIZE: 10.0}, {}]

    async def test_the_pages_of_a_run_stand_in_for_their_versions_in_the_book(self, fx_kit: ProcessingKit) -> None:
        """Read what the run has just measured on a page instead of what its current version measured.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, pages, versions = await seed_sets(fx_kit, MEASURED)
        fresh = {pages[0].id: evolve(versions[0], data={VersionData.MEASURED_BODY_SIZE: 12.0})}

        given: MetadataMap = await asked(
            fx_kit, book_id, lambda book: BOOK.from_book(book, Stage.TYPESETTING, LEFT_TO_THE_BOOK, fresh)
        )

        assert given == {TYPE_SIZE: 10.5}

    async def test_a_scan_that_states_a_low_resolution_gives_a_size_the_step_accepts(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Keep the body type within the range of the step for pages of a scan that states 72 dpi.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, _, _ = await seed_sets(fx_kit, (86.88, 86.88))

        [given] = await asked(
            fx_kit, book_id, lambda book: BOOK.for_run(book, Stage.TYPESETTING, [LEFT_TO_THE_BOOK], {}, ())
        )

        assert TypesetPage().validate_params({**LEFT_TO_THE_BOOK, **given})[TYPE_SIZE] == MAX_TYPE_SIZE

    async def test_a_measure_writes_the_body_type_into_every_step(self, fx_kit: ProcessingKit) -> None:
        """Write the median into the step of every recipe, and refuse to measure a book no page measured.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        book_id, _, _ = await seed_sets(fx_kit, MEASURED)
        empty_id, _, _ = await seed_sets(fx_kit, (0.0,))

        measured: Sequence[MetadataMap] = await asked(
            fx_kit, book_id, lambda book: BOOK.measured(book, Stage.TYPESETTING, [LEFT_TO_THE_BOOK, GIVEN], {}).steps
        )

        assert list(measured) == [{TYPE_SIZE: 10.0}, {TYPE_SIZE: 10.0}]
        with pytest.raises(ConflictError):
            await asked(fx_kit, empty_id, lambda book: BOOK.measured(book, Stage.TYPESETTING, [LEFT_TO_THE_BOOK], {}))

    def test_the_paper_keeps_its_size(self) -> None:
        """Bring no page to a size, since a set page keeps the size of its paper."""
        assert BOOK.page_size(LEFT_TO_THE_BOOK) is None
        assert BOOK.leaves_to_book(LEFT_TO_THE_BOOK)
        assert not BOOK.leaves_to_book(GIVEN)
