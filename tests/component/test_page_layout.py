"""Tests for the export of the layout of a page as PAGE XML, through the API on the SQLite files of the test."""

from typing import TYPE_CHECKING, NamedTuple
from uuid import uuid4

import pytest
from attrs import evolve
from defusedxml.ElementTree import fromstring
from fastapi import status

from bookreviver.adapters.imaging.page_xml import PAGE_NAMESPACE
from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.images import Renditions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.page_layout import LayoutFormat
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.versions import VersionData, VersionState
from tests.harness.builders.domain import make_page_stage, make_page_version
from tests.harness.builders.seeding import BaseVersion, BookLayout, PageLayout, seed_book

if TYPE_CHECKING:
    from collections.abc import Mapping

    import httpx

    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories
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
# A version of Layout from before its versions kept the size of the image they lie on
SIZELESS_DATA: dict[str, object] = {VersionData.BLOCKS: LAID_OUT_DATA[VersionData.BLOCKS]}


class Seeding(NamedTuple):
    """What the Layout stage of the laid out page holds.

    :ivar data: What its current version holds.
    :ivar state: The state of its record.
    """

    data: dict[str, object] = LAID_OUT_DATA
    state: StageState = StageState.FRESH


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


def _layout_version(after: PageVersion, data: Mapping[str, object]) -> PageVersion:
    """Build the finished Layout version of a page.

    :param after: The version the Layout stage read.
    :type after: PageVersion
    :param data: What the version holds.
    :type data: Mapping[str, object]
    :returns: The version.
    :rtype: PageVersion
    """
    return evolve(
        make_page_version(page_id=after.page_id),
        stage=Stage.LAYOUT,
        input_id=after.id,
        renditions=Renditions(ready=True),
        state=VersionState.READY,
        data=data,
    )


@pytest.fixture
def fx_seeding() -> Seeding:
    """Give the finished, up to date layout the tests of a laid out page read, unless a test overrides it.

    :returns: What the Layout stage of the page holds.
    :rtype: Seeding
    """
    return Seeding()


@pytest.fixture
async def fx_book(
    fx_catalogue: CatalogueDatabaseFactory, fx_actor: Actor, fx_databases: BookDatabasesFactory, fx_seeding: Seeding
) -> Book:
    """Commit the book for the signed-in account, with the Layout version of its second page as the current one.

    :param fx_catalogue: Function opening a new catalogue database over the database of the test.
    :type fx_catalogue: CatalogueDatabaseFactory
    :param fx_actor: The signed-in account.
    :type fx_actor: Actor
    :param fx_databases: Function opening a new opener of the databases of the books of the test.
    :type fx_databases: BookDatabasesFactory
    :param fx_seeding: What the Layout stage of the second page holds.
    :type fx_seeding: Seeding
    :returns: The stored book.
    :rtype: Book
    """
    databases = fx_databases()
    layout = BookLayout(pages=tuple(PageLayout(version=BaseVersion.RENDERED) for _ in range(PAGES)))
    book = await seed_book(fx_catalogue(), layout, owner=fx_actor.account_id, databases=databases)
    version = _layout_version(book.versions[LAID_OUT], fx_seeding.data)

    def save_layout(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Add the Layout version and the record of the stage that names it as current.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        repos.page_versions.add(version)
        repos.page_stages.save(
            make_page_stage(
                page_id=version.page_id, stage=Stage.LAYOUT, head_version_id=version.id, state=fx_seeding.state
            )
        )

    await databases.open(book.book_id).change(save_layout)
    return Book(book_id=book.book_id, pages=list(book.pages))


class TestPageLayout:
    """Tests for GET /books/{book_id}/pages/{page_id}/layout."""

    async def test_the_layout_of_a_page_is_page_xml_of_its_image(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify the export names the image of the page by its position, gives its size and every block in order.

        :param fx_client: Client of the running application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: Book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.get(fx_book.layout_path(LAID_OUT), params={FORMAT_PARAMETER: LayoutFormat.PAGE_XML})

        assert response.status_code == status.HTTP_200_OK
        assert response.headers['content-type'].startswith(PAGE_MEDIA_TYPE)
        assert response.headers['content-disposition'] == f'attachment; filename="page-{LAID_OUT + 1:04d}.xml"'
        page = fromstring(response.content).find('pc:Page', NAMESPACES)
        assert (page.get('imageFilename'), page.get('imageWidth'), page.get('imageHeight')) == (
            f'page-{LAID_OUT + 1:04d}.jpg',
            str(WIDTH),
            str(HEIGHT),
        )
        regions = [region.get('type') for region in page if region.find('pc:Coords', NAMESPACES) is not None]
        assert regions == ['heading', 'paragraph', 'page-number']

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
            pytest.param(Seeding(state=StageState.STALE), 'no longer matches', id='stale'),
            pytest.param(Seeding(state=StageState.FAILED), 'failed', id='failed'),
            pytest.param(Seeding(data=SIZELESS_DATA), 'no finished layout', id='without-the-size-of-its-image'),
        ],
    )
    async def test_a_layout_that_cannot_be_placed_on_the_page_is_a_conflict(
        self, fx_client: httpx.AsyncClient, fx_book: Book, message: str
    ) -> None:
        """Verify a layout out of date, or one that does not say the size of its image, answers 409.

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
