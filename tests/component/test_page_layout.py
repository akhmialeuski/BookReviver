"""Tests for the export of the layout of a page as PAGE XML, through the API on the SQLite files of the test."""

from typing import TYPE_CHECKING, NamedTuple
from uuid import uuid4

import pytest
from attrs import evolve
from defusedxml.ElementTree import fromstring
from delayed_assert import assert_expectations, expect
from fastapi import status

from bookreviver.adapters.imaging.page_xml import PAGE_NAMESPACE
from bookreviver.api.freshness import CACHE_CONTROL_HEADER, ETAG_HEADER, IF_NONE_MATCH_HEADER, REVALIDATE
from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.images import Rendition
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.page_layout import LayoutFormat
from bookreviver.domain.stages import PageStageKey, Stage, StageState
from bookreviver.domain.versions import VersionData
from tests.harness.builders.seeding import BaseVersion, BookLayout, PageLayout, seed_book
from tests.harness.builders.stage_heads import HeadSeed, seed_head

if TYPE_CHECKING:
    import httpx

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from tests.harness.adapters.database import BookDatabasesFactory, CatalogueDatabaseFactory

pytestmark = pytest.mark.anyio

BOOKS_PATH: str = '/api/v1/books'
LAYOUT_SUFFIX: str = '/layout'
FORMAT_PARAMETER: str = 'format'
PAGE_MEDIA_TYPE: str = 'application/vnd.prima.page+xml'
# The book has three pages, and the Layout stage finished only on the second, a page of 800 by 1200 pixels
PAGES: int = 3
LAID_OUT: int = 1
WIDTH, HEIGHT = 800, 1200
BLOCKS: tuple[LayoutRegion, ...] = (
    LayoutRegion(kind=BlockKind.SECTION_HEADER, rect=Rect(left=100, top=80, width=600, height=60)),
    LayoutRegion(kind=BlockKind.TEXT, rect=Rect(left=100, top=180, width=600, height=800)),
    LayoutRegion(kind=BlockKind.PAGE_NUMBER, rect=Rect(left=380, top=1100, width=40, height=30)),
)
NAMESPACES: dict[str, str] = {'pc': PAGE_NAMESPACE}
# What the Layout version holds: the blocks it found on an image of 800 by 1200 pixels
LAID_OUT_DATA: dict[str, object] = {
    VersionData.BLOCKS: [block.to_data() for block in BLOCKS],
    VersionData.SOURCE_WIDTH_PX: WIDTH,
    VersionData.SOURCE_HEIGHT_PX: HEIGHT,
}
# What the Layout version of a leaf the program drew holds: the input it passed on unchanged, a leaf of 100 by 140 pixels
LEAF_WIDTH, LEAF_HEIGHT = 100, 140
LEAF_DATA: dict[str, object] = {
    VersionData.WIDTH_PX: LEAF_WIDTH,
    VersionData.HEIGHT_PX: LEAF_HEIGHT,
    VersionData.SKIPPED: True,
    VersionData.SKIPPED_LEAF: True,
}
# The finished, up to date layout of the laid out page, which a test changes in part
LAID_OUT_HEAD: HeadSeed = HeadSeed(data=LAID_OUT_DATA)


class Book(NamedTuple):
    """A book of the signed-in account whose second page has a finished layout.

    :ivar book_id: Identifier of the book.
    :ivar pages: The pages in book order.
    """

    book_id: BookId
    pages: list[Page]

    def layout_path(self, index: int) -> str:
        """Give the path of the layout of a page.

        :param index: Position of the page in the book, counted from 0.
        :type index: int
        :returns: The path.
        :rtype: str
        """
        return f'{BOOKS_PATH}/{self.book_id}/pages/{self.pages[index].id}{LAYOUT_SUFFIX}'


@pytest.fixture
def fx_seeding() -> HeadSeed:
    """Give the finished, up to date layout the tests of a laid out page read, unless a test overrides it.

    :returns: What the Layout stage of the page holds.
    :rtype: HeadSeed
    """
    return LAID_OUT_HEAD


@pytest.fixture
async def fx_book(
    fx_catalogue: CatalogueDatabaseFactory, fx_actor: Actor, fx_databases: BookDatabasesFactory, fx_seeding: HeadSeed
) -> Book:
    """Commit the book for the signed-in account, with the Layout version of its second page as the current one.

    :param fx_catalogue: Function opening a new catalogue database over the database of the test.
    :type fx_catalogue: CatalogueDatabaseFactory
    :param fx_actor: The signed-in account.
    :type fx_actor: Actor
    :param fx_databases: Function opening a new opener of the databases of the books of the test.
    :type fx_databases: BookDatabasesFactory
    :param fx_seeding: What the Layout stage of the second page holds.
    :type fx_seeding: HeadSeed
    :returns: The stored book.
    :rtype: Book
    """
    databases = fx_databases()
    layout = BookLayout(pages=tuple(PageLayout(version=BaseVersion.RENDERED) for _ in range(PAGES)))
    book = await seed_book(fx_catalogue(), layout, owner=fx_actor.account_id, databases=databases)

    laid_out = book.versions[LAID_OUT]
    await seed_head(
        book.book_id,
        PageStageKey(laid_out.page_id, Stage.LAYOUT),
        after=laid_out,
        seed=fx_seeding,
        databases=databases,
    )

    return Book(book_id=book.book_id, pages=list(book.pages))


class TestPageLayout:
    """Tests for GET /books/{book_id}/pages/{page_id}/layout."""

    @pytest.mark.parametrize(
        ('fx_seeding', 'extension'),
        [
            pytest.param(evolve(LAID_OUT_HEAD, full=Rendition.FULL_JPEG), 'jpg', id='jpeg'),
            pytest.param(evolve(LAID_OUT_HEAD, full=Rendition.FULL_PNG), 'png', id='png'),
        ],
    )
    async def test_the_layout_of_a_page_is_page_xml_of_its_image(
        self, fx_client: httpx.AsyncClient, fx_book: Book, extension: str
    ) -> None:
        """Verify the export names the image of the page by its position and format, gives its size and every block.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        :param extension: The extension of the format the full image of the page is stored in.
        :type extension: str
        """
        response = await fx_client.get(fx_book.layout_path(LAID_OUT), params={FORMAT_PARAMETER: LayoutFormat.PAGE_XML})

        assert response.status_code == status.HTTP_200_OK
        assert response.headers['content-type'].startswith(PAGE_MEDIA_TYPE)
        assert response.headers['content-disposition'] == f'attachment; filename="page-{LAID_OUT + 1:04d}.xml"'

        page = fromstring(response.content).find('pc:Page', NAMESPACES)
        assert (page.get('imageFilename'), page.get('imageWidth'), page.get('imageHeight')) == (
            f'page-{LAID_OUT + 1:04d}.{extension}',
            str(WIDTH),
            str(HEIGHT),
        )

        regions = [region.get('type') for region in page if region.find('pc:Coords', NAMESPACES) is not None]
        assert regions == ['heading', 'paragraph', 'page-number']

    async def test_the_export_is_tagged_and_answered_304_while_the_book_holds(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify the export carries the tag and the caching of a read of a book, and sending the tag back gets 304.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        """
        path = fx_book.layout_path(LAID_OUT)
        response = await fx_client.get(path)
        tag = response.headers.get(ETAG_HEADER)

        again = await fx_client.get(path, headers={IF_NONE_MATCH_HEADER: tag or ''})

        expect(tag is not None)
        expect(response.headers.get(CACHE_CONTROL_HEADER) == REVALIDATE)
        expect(again.status_code == status.HTTP_304_NOT_MODIFIED)
        assert_expectations()

    async def test_page_xml_is_the_format_when_none_is_asked(self, fx_client: httpx.AsyncClient, fx_book: Book) -> None:
        """Verify a request without a format gets PAGE XML.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.get(fx_book.layout_path(LAID_OUT))

        assert response.status_code == status.HTTP_200_OK
        assert response.headers['content-type'].startswith(PAGE_MEDIA_TYPE)

    @pytest.mark.parametrize('fx_seeding', [HeadSeed(data=LEAF_DATA)])
    async def test_a_leaf_the_program_drew_is_a_page_without_blocks_of_its_own_size(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify a leaf the Layout stage passed on unchanged is exported with the size it was drawn at and no region.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account, whose laid out page is a leaf the program drew.
        :type fx_book: Book
        """
        response = await fx_client.get(fx_book.layout_path(LAID_OUT))

        assert response.status_code == status.HTTP_200_OK

        page = fromstring(response.content).find('pc:Page', NAMESPACES)
        expect((page.get('imageWidth'), page.get('imageHeight')) == (str(LEAF_WIDTH), str(LEAF_HEIGHT)))
        expect([region for region in page if region.find('pc:Coords', NAMESPACES) is not None] == [])
        assert_expectations()

    async def test_a_page_without_a_finished_layout_is_a_conflict(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify a page the Layout stage has not run on answers 409, naming the stage to run.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.get(fx_book.layout_path(0))

        assert response.status_code == status.HTTP_409_CONFLICT
        assert 'Layout stage' in response.json()['detail']

    @pytest.mark.parametrize(
        ('fx_seeding', 'message'),
        [
            pytest.param(evolve(LAID_OUT_HEAD, state=StageState.STALE), 'no longer matches', id='stale'),
            pytest.param(evolve(LAID_OUT_HEAD, state=StageState.FAILED), 'failed', id='failed'),
        ],
    )
    async def test_a_layout_that_cannot_be_placed_on_the_page_is_a_conflict(
        self, fx_client: httpx.AsyncClient, fx_book: Book, message: str
    ) -> None:
        """Verify a layout out of date or one whose last run failed answers 409.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account, whose laid out page holds the layout of the case.
        :type fx_book: Book
        :param message: What the problem says.
        :type message: str
        """
        response = await fx_client.get(fx_book.layout_path(LAID_OUT))

        assert response.status_code == status.HTTP_409_CONFLICT
        assert message in response.json()['detail']

    async def test_an_unknown_page_is_not_found(self, fx_client: httpx.AsyncClient, fx_book: Book) -> None:
        """Verify an identifier no page of the book has answers 404.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.get(f'{BOOKS_PATH}/{fx_book.book_id}/pages/{uuid4()}{LAYOUT_SUFFIX}')

        assert response.status_code == status.HTTP_404_NOT_FOUND

    async def test_an_unknown_format_is_refused(self, fx_client: httpx.AsyncClient, fx_book: Book) -> None:
        """Verify a format no writer has is refused before the route runs.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.get(fx_book.layout_path(LAID_OUT), params={FORMAT_PARAMETER: 'alto'})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
