"""The export of the layout of a page, the blocks the Layout stage found or a person corrected, in a format of layouts.

The export reads the current version of the Layout stage of the page, while it is up to date. Its blocks are in the
pixels of the image the version passed on, so the export gives the size of that image and names it by the position of
the page among all the pages of the book. The document is named the same way, and whoever saves the image of the page
beside it saves it under the name the document gives, as eScriptorium and Kraken pair the two by name.
"""

from pathlib import PurePath
from typing import TYPE_CHECKING, ClassVar

from bookreviver.core.content import BookContent
from bookreviver.domain.editions import PAGE_NAME
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import LayoutRegion
from bookreviver.domain.images import Renditions
from bookreviver.domain.page_layout import LayoutDocument, PageLayout
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.versions import VersionData, VersionState

if TYPE_CHECKING:
    from collections.abc import Mapping

    from bookreviver.core.book import Book
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.page_layout import LayoutFormat
    from bookreviver.ports.imaging import LayoutWriter
    from bookreviver.ports.persistence import BookRepositories

NO_LAYOUT: str = 'The page {page_id} has no finished layout yet. Run the Layout stage on it first.'
# Why a layout the page still holds is not exported, by the state of its stage
NOT_EXPORTED: dict[StageState, str] = {
    StageState.STALE: 'The layout of the page {page_id} no longer matches the page. Run the Layout stage on it again.',
    StageState.FAILED: 'The last run of the Layout stage on the page {page_id} failed. Run it on the page again.',
}
# The keys of the size of the image the blocks lie on
IMAGE_SIZE: tuple[VersionData, VersionData] = (VersionData.SOURCE_WIDTH_PX, VersionData.SOURCE_HEIGHT_PX)
# The keys of the size a leaf the program drew keeps, which on any other page hold the size from before Geometry
LEAF_SIZE: tuple[VersionData, VersionData] = (VersionData.WIDTH_PX, VersionData.HEIGHT_PX)


class LayoutExport:
    """Writes the layout of a page of the book it is given, in one of the formats it has a writer for.

    :cvar NAME: The name of the document and of the image of a page without their extensions, from the position of the
                page in the book counted from 1.
    """

    NAME: ClassVar[str] = PAGE_NAME

    def __init__(self, *, writers: Mapping[LayoutFormat, LayoutWriter]) -> None:
        """Hold one writer for each format.

        :param writers: The writer of each format.
        :type writers: Mapping[LayoutFormat, LayoutWriter]
        """
        self._writers = writers

    async def page_layout(self, book: Book, page_id: PageId, layout_format: LayoutFormat) -> LayoutDocument:
        """Write the current layout of a page.

        :param book: The open book.
        :type book: Book
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :param layout_format: The format to write it in.
        :type layout_format: LayoutFormat
        :returns: The document of the format and its name.
        :rtype: LayoutDocument
        :raises NotFoundError: If the book has no such page.
        :raises ConflictError: If the Layout stage has no finished version on the page, or it is out of date or failed.
        """
        name, layout = await book.read(lambda repos: self._layout(repos, page_id))
        return LayoutDocument(name=name, content=await self._writers[layout_format].write(layout))

    def _layout(self, repos: BookRepositories, page_id: PageId) -> tuple[str, PageLayout]:
        """Read the blocks of the current Layout version of the page and the image they lie on.

        A leaf the program drew passes the stage unchanged, so its version holds no blocks and keeps the size the leaf
        was drawn at, and it is exported as a page without blocks.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :returns: The name of the document and the layout of the page.
        :rtype: tuple[str, PageLayout]
        :raises NotFoundError: If the book has no such page.
        :raises ConflictError: If the Layout stage has no finished version on the page, or it is out of date or failed.
        """
        page = BookContent(repos).pages.get(page_id)
        record = page.stage(Stage.LAYOUT)

        if record is not None and record.state in NOT_EXPORTED:
            raise ConflictError(NOT_EXPORTED[record.state].format(page_id=page_id))

        head = page.head(Stage.LAYOUT)
        data = {} if head is None else head.data
        leaf = data.get(VersionData.SKIPPED_LEAF) is True
        blocks = [] if leaf else data.get(VersionData.BLOCKS)
        width_key, height_key = LEAF_SIZE if leaf else IMAGE_SIZE

        if head is None or head.state is not VersionState.READY or not isinstance(blocks, list):
            raise ConflictError(NO_LAYOUT.format(page_id=page_id))

        name = self.NAME.format(position=repos.pages.count_before(page.page) + 1)
        full = (head.renditions or Renditions()).full
        return name, PageLayout(
            image_name=f'{name}{PurePath(full.value).suffix}',
            width=data[width_key],
            height=data[height_key],
            blocks=tuple(LayoutRegion.from_data(block) for block in blocks),
            created=head.created_at,
        )
