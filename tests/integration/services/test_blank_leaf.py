"""Tests for the choice of the image of a blank page: its scan, a white leaf, or a leaf of the paper of the book.

A leaf is a version of the page order that ``pages.blank`` makes, in place of the scan of a blank page, and the scan of
the page stays. The tests run the real processor on real images, through the page service, the way a request and the
``prepare-pages`` job of a worker would.
"""

from typing import TYPE_CHECKING, NamedTuple

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.adapters.persistence.sqlalchemy.book_database import SqlAlchemyBookDatabase
from bookreviver.core.book import Book
from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.books import BookResource
from bookreviver.domain.changes import PageChanges
from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.events import BookChanged, PageVersionReady
from bookreviver.domain.ids import PageVersionId
from bookreviver.domain.images import Rendition, Renditions
from bookreviver.domain.jobs import JobKind, JobState
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.pages import BlankFill, NewPage, NewPageOrigin, PageKind, PageOrigin, RecipeKind
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage, StageState, StaleReason
from bookreviver.domain.step_settings import BlankParam, PaperFill
from bookreviver.domain.versions import ProcessorRef, VersionData, VersionState
from bookreviver.plugins.geometry.deskew import Deskew
from bookreviver.plugins.pages.blank import BlankPage
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.services.stage_upkeep import StageUpkeep
from tests.harness.adapters.manual_board import ManualJobBoard
from tests.harness.adapters.storage import book_directory
from tests.harness.builders.domain import (
    EPOCH,
    PAGES_BLANK,
    make_page,
    make_page_stage,
    make_page_version,
    make_recipe,
    make_record,
    make_scan,
    make_source,
    open_for,
)
from tests.harness.builders.page_services import make_base_versions, make_page_service
from tests.harness.builders.seeding import store_book
from tests.harness.fakes.processors import BookSizedProcessor
from tests.harness.images.samples import pixel, ruled_page, same_colour

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookDirectoryName, BookId, PageId
    from bookreviver.domain.jobs import Job, JobEnd
    from bookreviver.domain.pages import Page, PageOverview
    from bookreviver.domain.stages import PageStage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.imaging import RenditionWriter
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.ports.runtime import JobControl
    from bookreviver.services.pages import PageService
    from tests.harness.adapters.imaging import WriterSpies
    from tests.harness.adapters.page_writes import PageWrites
    from tests.harness.adapters.recording_events import RecordingEventBus
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

PAPER: tuple[int, int, int] = (205, 185, 140)
INK: tuple[int, int, int] = (25, 20, 20)
SCAN_WIDTH_PX: int = 120
SCAN_HEIGHT_PX: int = 160
SCAN_DPI: float = 100.0
NORMALIZED_SIZE: tuple[int, int] = (300, 420)
GEOMETRY_VERSION_ID: PageVersionId = PageVersionId('fedcba9876543210')
NORMALIZE_KEY: str = 'geometry.normalize'
RGB: str = 'RGB'
BILEVEL: str = '1'
PNG: str = 'PNG'


def leaf_params(width_px: int, height_px: int) -> dict[str, object]:
    """Build the parameters of a white leaf of a size, which the resolution of the book is given to.

    :param width_px: Width of the leaf in pixels.
    :type width_px: int
    :param height_px: Height of the leaf in pixels.
    :type height_px: int
    :returns: The size and the resolution of the scans.
    :rtype: dict[str, object]
    """
    return {VersionData.WIDTH_PX: width_px, VersionData.HEIGHT_PX: height_px, VersionData.DPI: SCAN_DPI}


class LeafBook(NamedTuple):
    """A book of pages cut from scans whose images are stored.

    :ivar book_id: Identifier of the book.
    :ivar pages: The pages in book order, with the kinds the book was committed with.
    :ivar versions: The ready base versions of the pages, in the same order.
    """

    book_id: BookId
    pages: list[Page]
    versions: list[PageVersion]


class LeafDesk:
    """What the tests of the choice of leaves share: the database, the stores, the services and what they reported.

    :ivar stores: Opens the catalogue databases, the databases and the file stores of the books of the test.
    :ivar open_catalogue: Function opening a new catalogue database over the database the requests and the jobs share.
    :ivar databases: Opens the databases of the books of the test.
    :ivar files: Opens the source store and the asset store of a book of the test.
    :ivar actor: Account acting.
    :ivar board: Board recording the jobs the service puts on it, which runs them when a test says so.
    :ivar events: Bus recording what the service published.
    :ivar storage_root: Directory the asset store keeps its files under.
    """

    def __init__(
        self,
        stores: BookOpener,
        actor: Actor,
        runtime: tuple[RecordingEventBus, ManualJobBoard],
        storage_root: Path,
    ) -> None:
        """Keep the parts a request is built from.

        :param stores: Opens the catalogue databases and the databases of the books of the test.
        :type stores: BookOpener
        :param actor: Account the service acts for.
        :type actor: Actor
        :param runtime: The recording bus and the job board.
        :type runtime: tuple[RecordingEventBus, ManualJobBoard]
        :param storage_root: Directory the asset store keeps its files under.
        :type storage_root: Path
        """
        self.stores = stores
        self.open_catalogue = stores.catalogue
        self.databases = stores.databases
        self.storage_root = storage_root
        self.files = stores.files
        self.actor = actor
        self.events, self.board = runtime
        self._runtime = runtime

    def service(self, *, renditions: RenditionWriter | None = None) -> PageService:
        """Build the page service for one request or job.

        :param renditions: Writer of the files of a version, or None for the libvips writer.
        :type renditions: RenditionWriter | None
        :returns: A service over a new catalogue database.
        :rtype: PageService
        """
        return make_page_service(self._runtime, renditions=renditions)

    async def book(self, kinds: Sequence[PageKind]) -> LeafBook:
        """Commit a book with a page of each kind, cut from a scan of text on yellowed paper, and store the images.

        :param kinds: Kind of each page, in book order.
        :type kinds: Sequence[PageKind]
        :returns: The stored book.
        :rtype: LeafBook
        """
        source = make_source()
        scans, pages, versions = [], [], []
        for number, kind in enumerate(kinds):
            scan = make_scan(source=source, number=number)
            facts = evolve(scan.facts, width_px=SCAN_WIDTH_PX, height_px=SCAN_HEIGHT_PX, dpi_x=SCAN_DPI, dpi_y=SCAN_DPI)
            scan = evolve(scan, facts=facts, renditions=Renditions(ready=True, full=Rendition.FULL_PNG))
            page = make_page(order_key=f'a{number}', scan=scan, kind=kind)
            scans.append(scan)
            pages.append(page)
            versions.append(
                make_base_versions().split_none(page=page, scan=scan, state=VersionState.READY, moment=EPOCH)
            )
        book_id = await store_book(
            self.open_catalogue(),
            make_record(),
            *pages,
            owner=self.actor.account_id,
            sources=[source],
            scans=scans,
            versions=versions,
            databases=self.databases,
        )

        def save_heads(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Make the base version of each page the current version of the page split, as the import does.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            """
            for page, version in zip(pages, versions, strict=True):
                repos.page_stages.save(
                    make_page_stage(page_id=page.id, stage=Stage.PAGE_SPLIT, head_version_id=version.id)
                )

        await self.databases.open(book_id).change(save_heads)
        for version in versions:
            async with self.files.assets(book_id).writable(
                BookKeys.version_rendition(version, Rendition.FULL_PNG)
            ) as target:
                ruled_page((SCAN_WIDTH_PX, SCAN_HEIGHT_PX), PAPER, INK).save(target, format=PNG)
        return LeafBook(book_id=book_id, pages=pages, versions=versions)

    async def choose(self, book: LeafBook, positions: Sequence[int], fill: BlankFill) -> None:
        """Choose the image of the pages at the positions, as the route does.

        :param book: The book.
        :type book: LeafBook
        :param positions: Positions of the pages, from zero.
        :type positions: Sequence[int]
        :param fill: What their image becomes.
        :type fill: BlankFill
        """
        ids = [book.pages[position].id for position in positions]
        await self.service().set_blank_fill(open_for(self.actor, book.book_id), ids, fill)

    async def add_blank_page(self, book: LeafBook) -> PageOverview:
        """Add a generated blank page at the end of the book, which asks for a ``prepare-pages`` job as a request does.

        :param book: The book.
        :type book: LeafBook
        :returns: The page added.
        :rtype: PageOverview
        """
        new_page = NewPage(origin=NewPageOrigin.BLANK, kind=PageKind.BLANK)
        return await self.service().add(open_for(self.actor, book.book_id), new_page)

    def prepare_jobs(self) -> list[Job]:
        """Read the ``prepare-pages`` jobs put on the board, as the board holds them now, in the order they were put.

        :returns: The jobs, queued, running or ended.
        :rtype: list[Job]
        """
        return [self.board.get(job.id) for job in self.board.put_jobs if job.kind is JobKind.PREPARE_PAGES]

    async def prepare(self) -> None:
        """Run the queues of the board, which runs every ``prepare-pages`` job put on it through a page service."""
        await self.board.run_queued()

    async def prepare_with(self, book_id: BookId, renditions: RenditionWriter) -> Job:
        """Run the ``prepare-pages`` job that was put last through a page service that writes with the given writer.

        The job runs on a board of its own, so the jobs the service puts meanwhile stay on the board of the desk.

        :param book_id: The book of the job.
        :type book_id: BookId
        :param renditions: Writer of the files of a version the job uses.
        :type renditions: RenditionWriter
        :returns: The job as it ended.
        :rtype: Job
        """
        job = self.prepare_jobs()[-1]

        async def run(dir_name: BookDirectoryName, queued: Job, control: JobControl) -> JobEnd:
            """Run the job over a page service whose files are written by the given writer.

            :param dir_name: Name of the directory of the book whose queue the job was taken from.
            :type dir_name: BookDirectoryName
            :param queued: The job the board took from its queue.
            :type queued: Job
            :param control: What the job reports through.
            :type control: JobControl
            :returns: How the job ended.
            :rtype: JobEnd
            """
            return await self.service(renditions=renditions).prepare_images(Book(dir_name), queued, control)

        board = ManualJobBoard(runner=run)
        board.put(book_id, job)
        await board.run_queued()
        return board.get(job.id)

    async def page(self, book_id: BookId, page: Page) -> Page:
        """Read the committed state of a page.

        :param book_id: Identifier of the book of the page.

        :type book_id: BookId

        :param page: The page.
        :type page: Page
        :returns: The page as committed.
        :rtype: Page
        """
        return await self.databases.open(book_id).read(lambda repos: repos.pages.get(page.id))

    async def versions(self, book_id: BookId, page: Page) -> list[PageVersion]:
        """Read every committed version of a page, the earliest first.

        :param book_id: Identifier of the book of the page.

        :type book_id: BookId

        :param page: The page.
        :type page: Page
        :returns: Its versions.
        :rtype: list[PageVersion]
        """
        return list(await self.databases.open(book_id).read(lambda repos: repos.page_versions.list_for_page(page.id)))

    async def leaves(self, book_id: BookId, page: Page) -> list[PageVersion]:
        """Read the committed versions of a page that ``pages.blank`` made, the earliest first.

        :param book_id: Identifier of the book of the page.

        :type book_id: BookId

        :param page: The page.
        :type page: Page
        :returns: Its leaves.
        :rtype: list[PageVersion]
        """
        found = [version for version in await self.versions(book_id, page) if version.processor == PAGES_BLANK]
        return sorted(found, key=lambda version: (version.created_at, version.id))

    async def heads(self, book_id: BookId, page: Page) -> dict[Stage, PageStage]:
        """Read the committed records of the stages of a page.

        :param book_id: Identifier of the book of the page.

        :type book_id: BookId

        :param page: The page.
        :type page: Page
        :returns: Its records by stage.
        :rtype: dict[Stage, PageStage]
        """
        records = await self.databases.open(book_id).read(lambda repos: repos.page_stages.list_for_page(page.id))
        return {record.stage: record for record in records}

    def image(self, book: LeafBook, version: PageVersion) -> Image.Image:
        """Open the stored ``full`` image of a version.

        :param book: The book owning the page of the version.
        :type book: LeafBook
        :param version: A ready version with an image.
        :type version: PageVersion
        :returns: The image, loaded.
        :rtype: Image.Image
        """
        assert version.renditions is not None
        key = BookKeys.version_rendition(version, version.renditions.full)
        with Image.open(book_directory(self.storage_root, book.book_id) / key) as image:
            return image.copy()


@pytest.fixture
def fx_desk(
    fx_open_book: BookOpener,
    fx_actor: Actor,
    fx_runtime: tuple[RecordingEventBus, ManualJobBoard],
    fx_storage_root: Path,
) -> LeafDesk:
    """Build the desk of a test over its database, its asset store and the account acting.

    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :param fx_actor: Account the service acts for.
    :type fx_actor: Actor
    :param fx_runtime: The recording bus and the job board.
    :type fx_runtime: tuple[RecordingEventBus, ManualJobBoard]
    :param fx_storage_root: Storage root of the test.
    :type fx_storage_root: Path
    :returns: The desk.
    :rtype: LeafDesk
    """
    return LeafDesk(fx_open_book, fx_actor, fx_runtime, fx_storage_root)


class TestChooseALeaf:
    """Tests for PageService.set_blank_fill() choosing a white leaf or the paper of the book."""

    async def test_a_white_leaf_is_a_pending_version_of_the_page_order_of_the_size_of_the_book(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify the page keeps its scan and gets a pending leaf of the median size and one job.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK, PageKind.TEXT])
        blank = book.pages[1]

        await fx_desk.choose(book, [1], BlankFill.WHITE)

        [leaf] = await fx_desk.leaves(book.book_id, blank)
        stored = await fx_desk.page(book.book_id, blank)
        expect((stored.blank_fill, stored.origin, stored.scan_id) == (BlankFill.WHITE, PageOrigin.SCAN, blank.scan_id))
        expect((leaf.stage, leaf.state, leaf.input_id) == (Stage.PAGE_ORDER, VersionState.PENDING, None))
        expect(leaf.params == leaf_params(SCAN_WIDTH_PX, SCAN_HEIGHT_PX))
        expect(len(fx_desk.prepare_jobs()) == 1)
        # The base version of the scan stays as it was
        expect(book.versions[1] in await fx_desk.versions(book.book_id, blank))
        assert_expectations()

    async def test_the_job_draws_the_leaf_and_the_page_shows_it(
        self, fx_desk: LeafDesk, fx_open_book: BookOpener
    ) -> None:
        """Verify the version is ready with a white 1-bit image, current in the page order, and shown by the page.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)

        await fx_desk.prepare()

        [leaf] = await fx_desk.leaves(book.book_id, blank)
        shown = await fx_desk.service().get(fx_open_book(fx_desk.actor, book.book_id), blank.id)
        image = fx_desk.image(book, leaf)
        expect(leaf.state is VersionState.READY)
        expect((await fx_desk.heads(book.book_id, blank))[Stage.PAGE_ORDER].head_version_id == leaf.id)
        expect(shown.image_version is not None and shown.image_version.id == leaf.id)
        expect((image.mode, image.size) == (BILEVEL, (SCAN_WIDTH_PX, SCAN_HEIGHT_PX)))
        assert_expectations()

    async def test_the_paper_of_the_book_is_taken_from_the_nearest_pages_of_text_only(self, fx_desk: LeafDesk) -> None:
        """Verify the leaf is made from the pages of text beside it, not from a cover or from another blank page.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        kinds = [PageKind.COVER, PageKind.TEXT, PageKind.BLANK, PageKind.TEXT, PageKind.BLANK, PageKind.TITLE]
        book = await fx_desk.book(kinds)
        blank = book.pages[2]

        await fx_desk.choose(book, [2], BlankFill.PAPER)
        await fx_desk.prepare()

        [leaf] = await fx_desk.leaves(book.book_id, blank)
        wanted = sorted(book.versions[position].id for position in (1, 3, 5))
        image = fx_desk.image(book, leaf)
        expect(leaf.params[BlankParam.FILL] == PaperFill.PAPER)
        expect(leaf.params[BlankParam.PAPER_FROM] == wanted)
        expect((image.mode, image.size) == (RGB, (SCAN_WIDTH_PX, SCAN_HEIGHT_PX)))
        expect(same_colour(pixel(image, (0, 0)), PAPER) and same_colour(pixel(image, (SCAN_WIDTH_PX - 1, 5)), PAPER))
        assert_expectations()

    async def test_several_pages_change_in_one_transaction_with_one_change_and_one_job(
        self, fx_desk: LeafDesk, fx_book_changes: RecordingEventBus
    ) -> None:
        """Verify every page gets its leaf in one change of the book, which the browser is told of once.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        """
        book = await fx_desk.book([PageKind.BLANK, PageKind.TEXT, PageKind.BLANK])
        fx_book_changes.published.clear()

        await fx_desk.choose(book, [0, 2], BlankFill.WHITE)

        [change] = fx_book_changes.published
        expect(isinstance(change, BookChanged) and BookResource.PAGES in change.resources)
        expect([len(await fx_desk.leaves(book.book_id, book.pages[position])) for position in range(3)] == [1, 0, 1])
        expect(len(fx_desk.prepare_jobs()) == 1)
        assert_expectations()

    async def test_a_page_that_has_the_choice_already_is_left_alone(
        self, fx_desk: LeafDesk, fx_page_writes: PageWrites, fx_book_changes: RecordingEventBus
    ) -> None:
        """Verify a repeated choice writes nothing, changes nothing the browser is told of and queues no second job.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_page_writes: Record of the pages the page repository writes.
        :type fx_page_writes: PageWrites
        :param fx_book_changes: Where the test collects the changes of the books.
        :type fx_book_changes: RecordingEventBus
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        fx_page_writes.start()
        fx_book_changes.published.clear()

        await fx_desk.choose(book, [1], BlankFill.WHITE)

        expect(fx_page_writes.page_ids == set())
        expect(fx_book_changes.published == [])
        expect(len(fx_desk.prepare_jobs()) == 1)
        assert_expectations()

    async def test_a_leaf_has_the_size_the_normalize_step_gives_the_pages_once_the_book_is_measured(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify the size of the normalize step of the recipe for blank pages wins over the median, and a step that is off does not.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK, PageKind.BLANK])
        recipe = make_recipe(kind=RecipeKind.BLANK)
        width, height = NORMALIZED_SIZE
        step = Step(
            processor_key=NORMALIZE_KEY, params={NormalizeParam.PAGE_WIDTH: width, NormalizeParam.PAGE_HEIGHT: height}
        )
        await fx_desk.databases.open(book.book_id).change(
            lambda repos, _book_record: repos.recipes.add(evolve(recipe, steps=(step,)))
        )

        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.databases.open(book.book_id).change(
            lambda repos, _book_record: repos.recipes.update(evolve(recipe, steps=(evolve(step, enabled=False),))),
        )
        await fx_desk.choose(book, [2], BlankFill.WHITE)

        [normalized] = await fx_desk.leaves(book.book_id, book.pages[1])
        [median] = await fx_desk.leaves(book.book_id, book.pages[2])
        expect(normalized.params == leaf_params(width, height))
        expect(median.params == leaf_params(SCAN_WIDTH_PX, SCAN_HEIGHT_PX))
        assert_expectations()

    async def test_a_leaf_does_not_change_the_size_a_new_blank_page_takes_from_the_book(
        self, fx_desk: LeafDesk, fx_open_book: BookOpener
    ) -> None:
        """Verify the leaves drawn in place of scans are no pages of the book to take a median size from.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        recipe = make_recipe(kind=RecipeKind.BLANK)
        step = Step(
            processor_key=NORMALIZE_KEY, params={NormalizeParam.PAGE_WIDTH: 500, NormalizeParam.PAGE_HEIGHT: 600}
        )
        await fx_open_book.databases.open(book.book_id).change(
            lambda repos, _book_record: repos.recipes.add(evolve(recipe, steps=(step,)))
        )
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.prepare()
        await fx_open_book.databases.open(book.book_id).change(
            lambda repos, _book_record: repos.recipes.update(evolve(recipe, steps=(evolve(step, enabled=False),))),
        )

        added = await fx_desk.service().add(
            fx_open_book(fx_desk.actor, book.book_id), NewPage(origin=NewPageOrigin.BLANK, kind=PageKind.BLANK)
        )

        [made] = await fx_desk.leaves(book.book_id, added.page)
        assert made.params == leaf_params(SCAN_WIDTH_PX, SCAN_HEIGHT_PX)


class TestGetTheScanBack:
    """Tests for PageService.set_blank_fill() choosing the scan, and for a change of kind."""

    async def test_choosing_the_scan_removes_the_leaf_from_the_page_order_and_keeps_the_scan(
        self, fx_desk: LeafDesk, fx_open_book: BookOpener
    ) -> None:
        """Verify the page order has no current version again, and the page shows the scan it keeps.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.prepare()

        await fx_desk.choose(book, [1], BlankFill.SCAN)

        shown = await fx_desk.service().get(fx_open_book(fx_desk.actor, book.book_id), blank.id)
        stored = await fx_desk.page(book.book_id, blank)
        expect((stored.blank_fill, stored.scan_id, stored.origin) == (BlankFill.SCAN, blank.scan_id, PageOrigin.SCAN))
        expect(Stage.PAGE_ORDER not in await fx_desk.heads(book.book_id, blank))
        expect(shown.image_version is not None and shown.image_version.id == book.versions[1].id)
        assert_expectations()

    async def test_the_stages_after_the_page_order_become_stale_when_the_image_changes(self, fx_desk: LeafDesk) -> None:
        """Verify the result of a later stage, made from the old image, is out of date both ways.

        The record of the geometry stage is saved with no basis, so the upkeep takes what the stage reads then as what
        its version was made from, as it does for a version a run accepts.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        geometry = evolve(
            make_page_version(page_id=blank.id),
            id=GEOMETRY_VERSION_ID,
            stage=Stage.GEOMETRY,
            state=VersionState.READY,
        )

        def add_geometry(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Add the recipe of the geometry stage, a version of the stage and the record that names it as current.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.recipes.add(make_recipe(kind=blank.recipe_kind))
            repos.page_versions.add(geometry)
            repos.page_stages.save(make_page_stage(page_id=blank.id, head_version_id=geometry.id))

        processors = ProcessorCatalog([SplitNone(), BlankPage(), BookSizedProcessor(), Deskew()])
        fx_desk.databases.keep_with(StageUpkeep(processors=processors).keep)
        await fx_desk.databases.open(book.book_id).change(add_geometry)

        await fx_desk.choose(book, [1], BlankFill.WHITE)
        chosen = (await fx_desk.heads(book.book_id, blank))[Stage.GEOMETRY]
        await fx_desk.prepare()
        made = (await fx_desk.heads(book.book_id, blank))[Stage.GEOMETRY]

        await fx_desk.databases.open(book.book_id).change(
            lambda repos, _book_record: repos.page_stages.save(
                make_page_stage(page_id=blank.id, head_version_id=geometry.id)
            ),
        )

        await fx_desk.choose(book, [1], BlankFill.SCAN)
        scan = (await fx_desk.heads(book.book_id, blank))[Stage.GEOMETRY]

        stale = (StageState.STALE, StaleReason.UPSTREAM)
        expect((chosen.state, chosen.stale_reason) == stale)
        expect((made.state, made.stale_reason) == stale)
        expect((scan.state, scan.stale_reason) == stale)
        assert_expectations()

    async def test_the_leaf_is_found_again_when_it_is_chosen_again(self, fx_desk: LeafDesk) -> None:
        """Verify choosing the leaf after the scan makes the leaf made before current at once, with no job.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.prepare()
        [leaf] = await fx_desk.leaves(book.book_id, blank)
        await fx_desk.choose(book, [1], BlankFill.SCAN)

        await fx_desk.choose(book, [1], BlankFill.WHITE)

        expect(await fx_desk.leaves(book.book_id, blank) == [leaf])
        expect((await fx_desk.heads(book.book_id, blank))[Stage.PAGE_ORDER].head_version_id == leaf.id)
        expect(len(fx_desk.prepare_jobs()) == 1)
        assert_expectations()

    async def test_a_leaf_still_pending_when_the_scan_is_chosen_is_dropped_by_the_job(self, fx_desk: LeafDesk) -> None:
        """Verify the job makes no leaf the page no longer shows, removes it, and ends succeeded with nothing pending.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.choose(book, [1], BlankFill.SCAN)

        await fx_desk.prepare()

        [job] = fx_desk.prepare_jobs()
        expect(await fx_desk.leaves(book.book_id, blank) == [])
        expect(Stage.PAGE_ORDER not in await fx_desk.heads(book.book_id, blank))
        expect(job.state is JobState.SUCCEEDED)
        assert_expectations()

    async def test_a_white_leaf_still_pending_when_the_paper_is_chosen_is_dropped_for_the_paper(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify only the leaf of the choice the page has now is made.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.choose(book, [1], BlankFill.PAPER)

        await fx_desk.prepare()

        [leaf] = await fx_desk.leaves(book.book_id, blank)
        expect(leaf.params[BlankParam.FILL] == PaperFill.PAPER)
        expect((await fx_desk.heads(book.book_id, blank))[Stage.PAGE_ORDER].head_version_id == leaf.id)
        assert_expectations()

    async def test_a_page_that_stops_being_blank_gets_its_scan_back(
        self, fx_desk: LeafDesk, fx_open_book: BookOpener
    ) -> None:
        """Verify changing the kind drops the leaf, as the choice of the scan does, and reports the page as changed.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.prepare()

        changed = await fx_desk.service().update(
            fx_open_book(fx_desk.actor, book.book_id), blank.id, PageChanges(kind=PageKind.TEXT)
        )

        expect((changed.page.kind, changed.page.blank_fill) == (PageKind.TEXT, BlankFill.SCAN))
        stored = await fx_desk.page(book.book_id, blank)
        expect((stored.kind, stored.blank_fill) == (PageKind.TEXT, BlankFill.SCAN))
        expect(Stage.PAGE_ORDER not in await fx_desk.heads(book.book_id, blank))
        expect(changed.image_version is not None and changed.image_version.id == book.versions[1].id)
        assert_expectations()

    async def test_a_page_that_stays_blank_keeps_its_leaf_when_its_notes_change(
        self, fx_desk: LeafDesk, fx_open_book: BookOpener
    ) -> None:
        """Verify a change that leaves the kind alone leaves the leaf in place.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.prepare()

        await fx_desk.service().update(
            fx_open_book(fx_desk.actor, book.book_id), blank.id, PageChanges(notes='Verso is clean')
        )

        expect((await fx_desk.page(book.book_id, blank)).blank_fill is BlankFill.WHITE)
        expect(Stage.PAGE_ORDER in await fx_desk.heads(book.book_id, blank))
        assert_expectations()


class TestRemakeOutdatedLeaves:
    """Tests for PageService.remake_outdated_leaves() making the leaves of a replaced version again in a book."""

    async def outdate(self, desk: LeafDesk, book: LeafBook, position: int) -> None:
        """Turn the leaf the page shows into one that the version 1 of the processor made, and mark its stage stale.

        The version 1 drew the paper of a book as a white leaf, so the old leaf is a white image under the old identifier.

        :param desk: What the tests of the choice of leaves share.
        :type desk: LeafDesk
        :param book: The book.
        :type book: LeafBook
        :param position: Position of the page, from zero.
        :type position: int
        """
        page = book.pages[position]
        [leaf] = await desk.leaves(book.book_id, page)
        old = evolve(
            leaf, id=PageVersionId(f'{position:016x}'), processor=ProcessorRef(key=PAGES_BLANK.key, version='1')
        )
        stale = evolve(
            (await desk.heads(book.book_id, page))[Stage.PAGE_ORDER],
            head_version_id=old.id,
            state=StageState.STALE,
        )

        def replace_leaf(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Add the old leaf, point the record of the stage at it, and delete the leaf the job made.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.page_versions.add(old)
            repos.page_stages.save(stale)
            repos.page_versions.delete_many([leaf.id])

        await desk.databases.open(book.book_id).change(replace_leaf)
        assert old.renditions is not None
        async with desk.files.assets(book.book_id).writable(
            BookKeys.version_rendition(old, old.renditions.full)
        ) as target:
            Image.new(BILEVEL, (SCAN_WIDTH_PX, SCAN_HEIGHT_PX), 1).save(target, format=PNG)

    async def test_a_leaf_of_an_older_version_is_drawn_again_with_the_paper_and_its_stage_is_fresh(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify a stale record an earlier start left gets the leaf of the current version, by the next job.

        The service is given nothing but the database, so the page is found from its record alone. The start queues
        no job, so the pending leaf is written by the job that the next request for a blank page puts on the board.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK, PageKind.TEXT])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.PAPER)
        await fx_desk.prepare()
        await self.outdate(fx_desk, book, 1)
        queued = len(fx_desk.prepare_jobs())

        await fx_desk.service().remake_outdated_leaves(open_for(fx_desk.actor, book.book_id))
        expect(len(fx_desk.prepare_jobs()) == queued)
        await fx_desk.add_blank_page(book)
        await fx_desk.prepare()

        [leaf] = await fx_desk.leaves(book.book_id, blank)
        record = (await fx_desk.heads(book.book_id, blank))[Stage.PAGE_ORDER]
        image = fx_desk.image(book, leaf)
        expect(len(fx_desk.prepare_jobs()) == queued + 1)
        expect((record.head_version_id, record.state) == (leaf.id, StageState.FRESH))
        expect((leaf.state, leaf.params[BlankParam.FILL]) == (VersionState.READY, PaperFill.PAPER))
        expect(same_colour(pixel(image, (0, 0)), PAPER))
        expect((await fx_desk.page(book.book_id, blank)).blank_fill is BlankFill.PAPER)
        assert_expectations()

    async def test_a_start_that_ended_before_the_job_ran_is_finished_by_the_next_one(self, fx_desk: LeafDesk) -> None:
        """Verify the pending leaf stays the only one when a start ends before it was written, and the next job writes it.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK, PageKind.TEXT])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.PAPER)
        await fx_desk.prepare()

        await self.outdate(fx_desk, book, 1)
        await fx_desk.service().remake_outdated_leaves(open_for(fx_desk.actor, book.book_id))
        [pending] = await fx_desk.leaves(book.book_id, blank)

        await fx_desk.service().remake_outdated_leaves(open_for(fx_desk.actor, book.book_id))
        await fx_desk.add_blank_page(book)
        await fx_desk.prepare()

        [leaf] = await fx_desk.leaves(book.book_id, blank)
        expect((leaf.id, leaf.state) == (pending.id, VersionState.READY))
        expect((await fx_desk.heads(book.book_id, blank))[Stage.PAGE_ORDER].state is StageState.FRESH)
        assert_expectations()

    async def test_a_leaf_of_the_current_version_and_a_stage_that_is_not_a_leaf_are_left_alone(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify no version is added and no job is queued when every leaf is of the installed version.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.prepare()
        queued, leaves = len(fx_desk.prepare_jobs()), await fx_desk.leaves(book.book_id, blank)

        await fx_desk.service().remake_outdated_leaves(open_for(fx_desk.actor, book.book_id))

        expect(len(fx_desk.prepare_jobs()) == queued)
        expect(await fx_desk.leaves(book.book_id, blank) == leaves)
        assert_expectations()


OTHER_SHEET: tuple[int, int] = (280, 400)
NORMALIZE_REF: ProcessorRef = ProcessorRef(key=NORMALIZE_KEY, version='1')


async def place(desk: LeafDesk, book: LeafBook, positions: Sequence[int], size: tuple[int, int]) -> None:
    """Record pages as placed by the normalize step on a sheet, as a run that left the sheet to the book records them.

    :param desk: What the tests of the choice of leaves share.
    :type desk: LeafDesk
    :param book: The book.
    :type book: LeafBook
    :param positions: Positions of the pages placed.
    :type positions: Sequence[int]
    :param size: The width and the height of the sheet in pixels.
    :type size: tuple[int, int]
    """
    width, height = size
    versions = [
        evolve(
            make_page_version(page_id=book.pages[position].id),
            stage=Stage.GEOMETRY,
            processor=NORMALIZE_REF,
            params={NormalizeParam.PAGE_WIDTH: width, NormalizeParam.PAGE_HEIGHT: height},
            state=VersionState.READY,
        )
        for position in positions
    ]

    def work(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Store the versions and the records that name them as current.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: The record of the book as the change finds it, which the work does not need.
        :type _book_record: BookRecord
        """
        for version in versions:
            repos.page_versions.add(version)
            repos.page_stages.save(make_page_stage(page_id=version.page_id, head_version_id=version.id))

    await desk.databases.open(book.book_id).change(work)


async def leave_the_sheet_to_the_book(desk: LeafDesk, book: LeafBook) -> None:
    """Give the book a recipe of blank pages whose normalize step leaves the sheet to the book.

    :param desk: What the tests of the choice of leaves share.
    :type desk: LeafDesk
    :param book: The book.
    :type book: LeafBook
    """
    recipe = evolve(make_recipe(kind=RecipeKind.BLANK), steps=(Step(processor_key=NORMALIZE_KEY),))
    await desk.databases.open(book.book_id).change(lambda repos, _book_record: repos.recipes.add(recipe))


class TestFollowSheet:
    """Tests for the size of a leaf once the book has a sheet, and for PageService.follow_sheet()."""

    async def test_a_leaf_chosen_once_the_book_has_a_sheet_is_drawn_of_the_sheet_most_pages_were_placed_on(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify a leaf takes the sheet the book left to its pages, and not the median of the scans.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.TEXT, PageKind.TEXT, PageKind.BLANK])
        await leave_the_sheet_to_the_book(fx_desk, book)
        await place(fx_desk, book, [0, 1], NORMALIZED_SIZE)
        await place(fx_desk, book, [2], OTHER_SHEET)

        await fx_desk.choose(book, [3], BlankFill.WHITE)

        [leaf] = await fx_desk.leaves(book.book_id, book.pages[3])
        assert leaf.params == leaf_params(*NORMALIZED_SIZE)

    async def test_every_leaf_of_another_size_becomes_the_same_leaf_on_the_sheet(self, fx_desk: LeafDesk) -> None:
        """Verify a chosen leaf and an added one get the sheet and keep their resolution, fill and pages of the paper.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        await leave_the_sheet_to_the_book(fx_desk, book)
        await fx_desk.choose(book, [1], BlankFill.PAPER)
        added = (await fx_desk.add_blank_page(book)).page
        await fx_desk.prepare()

        [chosen_before] = await fx_desk.leaves(book.book_id, book.pages[1])
        jobs = len(fx_desk.prepare_jobs())

        await place(fx_desk, book, [0], NORMALIZED_SIZE)
        redraw = await fx_desk.service().follow_sheet(open_for(fx_desk.actor, book.book_id), None)
        queued = len(fx_desk.prepare_jobs())
        fx_desk.service().prepare_next(open_for(fx_desk.actor, book.book_id))
        await fx_desk.prepare()

        chosen = (await fx_desk.leaves(book.book_id, book.pages[1]))[-1]
        made = (await fx_desk.leaves(book.book_id, added))[-1]
        heads = [(await fx_desk.heads(book.book_id, page))[Stage.PAGE_ORDER] for page in (book.pages[1], added)]

        expect(sorted(redraw.pages) == sorted([book.pages[1].id, added.id]))
        expect(redraw.pending)
        expect(queued == jobs)
        expect(
            [(leaf.data[VersionData.WIDTH_PX], leaf.data[VersionData.HEIGHT_PX]) for leaf in (chosen, made)]
            == [NORMALIZED_SIZE, NORMALIZED_SIZE]
        )
        expect([leaf.data[VersionData.DPI] for leaf in (chosen, made)] == [SCAN_DPI, SCAN_DPI])
        expect([head.head_version_id for head in heads] == [chosen.id, made.id])

        expect(chosen.params[BlankParam.FILL] == PaperFill.PAPER.value)
        expect(chosen.params[BlankParam.PAPER_FROM] == chosen_before.params[BlankParam.PAPER_FROM])
        expect(BlankParam.FILL not in made.params)
        assert_expectations()

    async def test_a_leaf_still_waiting_for_its_job_is_replaced_by_the_leaf_of_the_sheet(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify a pending leaf of another size is deleted, so the job draws only the leaf of the sheet.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        await leave_the_sheet_to_the_book(fx_desk, book)
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await place(fx_desk, book, [0], NORMALIZED_SIZE)

        redraw = await fx_desk.service().follow_sheet(open_for(fx_desk.actor, book.book_id), None)

        leaves = await fx_desk.leaves(book.book_id, book.pages[1])
        expect(redraw.pages == (book.pages[1].id,))
        expect([version.state for version in redraw.dropped] == [VersionState.PENDING])
        expect(
            [(leaf.state, leaf.params) for leaf in leaves] == [(VersionState.PENDING, leaf_params(*NORMALIZED_SIZE))]
        )
        assert_expectations()

    async def test_a_leaf_whose_pages_of_the_paper_are_gone_takes_the_paper_of_the_nearest_pages_again(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify a leaf of the paper is not drawn white because a collection deleted the versions it took it from.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        await leave_the_sheet_to_the_book(fx_desk, book)
        await fx_desk.choose(book, [1], BlankFill.PAPER)
        await fx_desk.prepare()

        [before] = await fx_desk.leaves(book.book_id, book.pages[1])
        gone = PageVersionId('0123456789abcdef')
        lost = evolve(before, params={**before.params, BlankParam.PAPER_FROM: [gone]})
        await fx_desk.databases.open(book.book_id).change(lambda repos, _book_record: repos.page_versions.update(lost))

        await place(fx_desk, book, [0], NORMALIZED_SIZE)
        await fx_desk.service().follow_sheet(open_for(fx_desk.actor, book.book_id), None)

        leaf = (await fx_desk.leaves(book.book_id, book.pages[1]))[-1]
        assert leaf.params[BlankParam.PAPER_FROM] == before.params[BlankParam.PAPER_FROM]

    @pytest.mark.parametrize(
        'placed',
        [
            pytest.param(False, id='no-page-placed'),
            pytest.param(True, id='leaf-of-the-sheet'),
        ],
    )
    async def test_a_leaf_stays_while_the_book_has_no_other_sheet(self, fx_desk: LeafDesk, *, placed: bool) -> None:
        """Verify nothing is drawn before any page is placed, nor for a leaf of the sheet already.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param placed: Whether the pages were placed on the sheet of the median size the leaf has.
        :type placed: bool
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        await leave_the_sheet_to_the_book(fx_desk, book)
        await fx_desk.choose(book, [1], BlankFill.WHITE)
        await fx_desk.prepare()
        if placed:
            await place(fx_desk, book, [0], (SCAN_WIDTH_PX, SCAN_HEIGHT_PX))

        redraw = await fx_desk.service().follow_sheet(open_for(fx_desk.actor, book.book_id), None)

        expect(redraw.pages == ())
        expect(len(await fx_desk.leaves(book.book_id, book.pages[1])) == 1)
        assert_expectations()


class TestRefusals:
    """Tests for what PageService.set_blank_fill() refuses, which leaves every page as it was."""

    async def test_a_leaf_is_refused_for_a_page_that_is_not_blank_and_none_of_the_pages_change(
        self, fx_desk: LeafDesk
    ) -> None:
        """Verify one page of text among the blank ones stops the whole change.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.BLANK, PageKind.TEXT])
        fx_desk.events.published.clear()

        with pytest.raises(ConflictError, match='not a blank page'):
            await fx_desk.choose(book, [0, 1], BlankFill.WHITE)

        expect(
            [(await fx_desk.page(book.book_id, page)).blank_fill for page in book.pages]
            == [BlankFill.SCAN, BlankFill.SCAN]
        )
        expect(await fx_desk.leaves(book.book_id, book.pages[0]) == [])
        expect(fx_desk.events.published == [])
        expect(fx_desk.board.put_jobs == [])
        assert_expectations()

    @pytest.mark.parametrize('fill', [BlankFill.WHITE, BlankFill.SCAN])
    async def test_a_page_not_cut_from_a_scan_has_no_scan_to_replace_or_to_keep(
        self, fx_desk: LeafDesk, fill: BlankFill, fx_open_book: BookOpener
    ) -> None:
        """Verify a generated leaf and a placeholder are refused whichever choice is made.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fill: The choice that is refused.
        :type fill: BlankFill
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book = await fx_desk.book([PageKind.TEXT])
        generated = evolve(make_page(order_key='b0', kind=PageKind.BLANK), origin=PageOrigin.BLANK)
        waiting = make_page(order_key='b1', kind=PageKind.BLANK)
        await fx_open_book.databases.open(book.book_id).change(
            lambda repos, _book_record: repos.pages.add_many([generated, waiting])
        )

        for page in (generated, waiting):
            with pytest.raises(ConflictError, match='not cut from a scan'):
                await fx_desk.service().set_blank_fill(fx_open_book(fx_desk.actor, book.book_id), [page.id], fill)

    async def test_a_page_the_book_lacks_is_not_found(self, fx_desk: LeafDesk, fx_open_book: BookOpener) -> None:
        """Verify a page of another book answers not found, and no leaf is chosen.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        book = await fx_desk.book([PageKind.BLANK])
        stranger = make_page(kind=PageKind.BLANK)
        await store_book(
            fx_desk.open_catalogue(),
            make_record(),
            stranger,
            owner=fx_desk.actor.account_id,
            databases=fx_open_book.databases,
        )

        with pytest.raises(NotFoundError):
            await fx_desk.service().set_blank_fill(
                fx_open_book(fx_desk.actor, book.book_id), [stranger.id], BlankFill.WHITE
            )

        assert await fx_desk.leaves(book.book_id, book.pages[0]) == []

    async def test_a_book_without_a_recorded_size_has_no_size_to_give_the_leaf(self, fx_desk: LeafDesk) -> None:
        """Verify the answer is a conflict and nothing is stored when no page of the book records a size.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        """
        book = await fx_desk.book([PageKind.BLANK])
        await fx_desk.databases.open(book.book_id).change(
            lambda repos, _book_record: repos.page_versions.update(evolve(book.versions[0], data={})),
        )
        fx_desk.events.published.clear()

        with pytest.raises(ConflictError, match='no size'):
            await fx_desk.choose(book, [0], BlankFill.WHITE)

        expect((await fx_desk.page(book.book_id, book.pages[0])).blank_fill is BlankFill.SCAN)
        expect(fx_desk.events.published == [])
        assert_expectations()


class TestJobsReCheckWhatTheyApply:
    """Tests for the steps of the jobs that store a result, which read again what the result depends on."""

    async def test_a_leaf_whose_choice_was_taken_back_while_it_was_written_is_not_made_current(
        self, fx_desk: LeafDesk, fx_writers: WriterSpies
    ) -> None:
        """Verify the job deletes a leaf the page does not show any longer instead of storing it, and ends alone.

        The page gets its scan back while the job writes the files of the leaf. The job holds no transaction then, so
        the request is served at once, and the change that stores the leaf finds the choice changed and deletes it, as
        a job deletes an outdated leaf it meets before writing. No pending leaf is left, so no second job is queued.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param fx_writers: Builds the libvips writers the test makes fail or act.
        :type fx_writers: WriterSpies
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.WHITE)

        async def take_the_scan_back(_: PageId) -> None:
            """Choose the scan again for the page the job is writing the leaf of, as a request would.

            :param _: Page whose leaf is written, which is the only blank page of the book.
            :type _: PageId
            """
            await fx_desk.choose(book, [1], BlankFill.SCAN)

        job = await fx_desk.prepare_with(book.book_id, fx_writers.acting_on_first(take_the_scan_back))

        expect(job.state is JobState.SUCCEEDED)
        expect(await fx_desk.leaves(book.book_id, blank) == [])
        expect(Stage.PAGE_ORDER not in await fx_desk.heads(book.book_id, blank))
        expect(not any(isinstance(event, PageVersionReady) for event in fx_desk.events.published))
        assert_expectations()

    async def test_the_pass_of_the_start_writes_no_leaf_for_a_page_that_got_its_scan_back_meanwhile(
        self, fx_desk: LeafDesk, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify ``remake_outdated_leaves`` adds nothing and queues nothing for a page it finds changed in its change.

        The records are read to find the book of the page, and the choice of the scan is made after that read and
        before the ``Book.change`` of the book opens, so the pass has to find the choice in the change and leave the
        page alone.

        :param fx_desk: What the tests of the choice of leaves share.
        :type fx_desk: LeafDesk
        :param monkeypatch: Fixture that restores the patched catalogue database after the test.
        :type monkeypatch: pytest.MonkeyPatch
        """
        book = await fx_desk.book([PageKind.TEXT, PageKind.BLANK, PageKind.TEXT])
        blank = book.pages[1]
        await fx_desk.choose(book, [1], BlankFill.PAPER)
        await fx_desk.prepare()
        await TestRemakeOutdatedLeaves().outdate(fx_desk, book, 1)
        queued, leaves = len(fx_desk.prepare_jobs()), await fx_desk.leaves(book.book_id, blank)
        read = SqlAlchemyBookDatabase.read
        raced = False

        async def read_then_take_the_scan_back[T](
            database: SqlAlchemyBookDatabase, work: Callable[[BookRepositories], T]
        ) -> T:
            """Read as the book database does, then choose the scan for the page in a change of another one, once.

            :param database: The book database that is read.
            :type database: SqlAlchemyBookDatabase
            :param work: Function over the repositories of the transaction.
            :type work: Callable[[BookRepositories], T]
            :returns: What the work returned, as it read before the choice.
            :rtype: T
            """
            nonlocal raced
            result = await read(database, work)
            if not raced:
                raced = True
                await fx_desk.choose(book, [1], BlankFill.SCAN)
            return result

        monkeypatch.setattr(SqlAlchemyBookDatabase, 'read', read_then_take_the_scan_back)
        await fx_desk.service().remake_outdated_leaves(open_for(fx_desk.actor, book.book_id))

        expect(len(fx_desk.prepare_jobs()) == queued)
        expect(await fx_desk.leaves(book.book_id, blank) == leaves)
        expect((await fx_desk.page(book.book_id, blank)).blank_fill is BlankFill.SCAN)
        assert_expectations()
