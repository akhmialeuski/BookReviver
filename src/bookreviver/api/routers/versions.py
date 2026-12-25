"""The versions of the pages of a book, which are their results: read, judged, cut into tiles and collected.

A page keeps every version it was ever given. A mark and a comment are notes of the user on a result: setting them
changes no file, no identifier and no stage record, and the answer is the version with both. Cutting the tiles of a
version and collecting the versions no stage reads any more are jobs, which the route answers with 202.
"""

from dataclasses import dataclass
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path, Request, status
from fastapi_pagination import Page

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import Pager
from bookreviver.api.routers.pages import PAGE_ID_DESCRIPTION, PagePath
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.processing import (
    CollectionReportSchema,
    PageVersionSchema,
    VersionQuery,
)
from bookreviver.api.schemas.result_marks import ResultMarkForm
from bookreviver.domain.ids import BookId, PageId, PageVersionId
from bookreviver.domain.versions import PageVersion
from bookreviver.services.processing import ProcessingService
from bookreviver.services.result_marks import ResultMarksService

VERSION_ID_DESCRIPTION: str = 'Identifier of the page version'


router = APIRouter(prefix='/books', tags=['versions'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


@dataclass(frozen=True)
class VersionPath:
    """The identifiers in the address of one version of a page of a book.

    :ivar book_id: Identifier of the book.
    :ivar page_id: Identifier of the page.
    :ivar version_id: Identifier of the version.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    page_id: Annotated[PageId, Path(description=PAGE_ID_DESCRIPTION)]
    version_id: Annotated[PageVersionId, Path(description=VERSION_ID_DESCRIPTION, pattern=r'^[0-9a-f]{16}$')]


@router.get('/{book_id}/pages/{page_id}/versions')
async def list_versions(
    access: AccessDep,
    address: Annotated[PagePath, Depends()],
    query: Annotated[VersionQuery, Depends()],
    request: Request,
    processing: FromDishka[ProcessingService],
) -> Page[PageVersionSchema]:
    """List the versions of a page, the earliest first, of one stage, step, scale and mark or of all.

    With ``step`` the list holds the results of that step of the stage on the page, which needs ``stage``; a step no
    recipe of the stage has is a 404. With ``mark`` it holds the versions carrying that mark only.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and of the page.
    :type address: PagePath
    :param query: Page number and size, and the stage, the step, the scale and the mark to list.
    :type query: VersionQuery
    :param request: The request, whose application knows the route that serves the images.
    :type request: Request
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: One page of the versions, each with the paths of its images once they are written.
    :rtype: Page[PageVersionSchema]
    """
    book = await access.book(address.book_id)

    def to_schema(version: PageVersion) -> PageVersionSchema:
        """Build the schema of one version of this book.

        :param version: The version.
        :type version: PageVersion
        :returns: The schema.
        :rtype: PageVersionSchema
        """
        return PageVersionSchema.of(version, address.book_id, request)

    pager = Pager[PageVersion, PageVersionSchema](query, to_schema)
    found = await processing.versions(book, address.page_id, query.to_filter(), pager.request)
    return pager.page(found)


@router.get('/{book_id}/pages/{page_id}/versions/{version_id}')
async def get_version(
    access: AccessDep,
    address: Annotated[VersionPath, Depends()],
    request: Request,
    processing: FromDishka[ProcessingService],
) -> PageVersionSchema:
    """Return one version of a page, with its provenance, its transform and the paths of its images.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the page and the version.
    :type address: VersionPath
    :param request: The request, whose application knows the route that serves the images.
    :type request: Request
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The version.
    :rtype: PageVersionSchema
    """
    book = await access.book(address.book_id)
    version = await processing.version(book, address.page_id, address.version_id)
    return PageVersionSchema.of(version, address.book_id, request)


@router.post('/{book_id}/pages/{page_id}/versions/{version_id}/tiles', status_code=status.HTTP_202_ACCEPTED)
async def cut_version_tiles(
    access: AccessDep, address: Annotated[VersionPath, Depends()], processing: FromDishka[ProcessingService]
) -> JobSchema:
    """Cut the tile pyramid of a version in the background, which a viewer asks for when a version has none.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the page and the version.
    :type address: VersionPath
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The queued job; its end is announced as ``page-version-ready``.
    :rtype: JobSchema
    """
    book = await access.book(address.book_id)
    return JobSchema.model_validate(await processing.start_tiles(book, address.page_id, address.version_id))


@router.put('/{book_id}/pages/{page_id}/versions/{version_id}/mark')
async def put_mark(
    access: AccessDep,
    address: Annotated[VersionPath, Depends()],
    form: ResultMarkForm,
    request: Request,
    marks: FromDishka[ResultMarksService],
) -> PageVersionSchema:
    """Replace the mark and the comment of a result.

    Both are replaced together, so a body without a mark takes the mark off and an empty comment takes the comment off.
    A body equal to what is stored writes nothing. The answer is 409 for a preview.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the page and the version.
    :type address: VersionPath
    :param form: The mark and the comment.
    :type form: ResultMarkForm
    :param request: The request, whose application knows the route that serves the images.
    :type request: Request
    :param marks: Result marks service of the request.
    :type marks: ResultMarksService
    :returns: The version with its mark and comment.
    :rtype: PageVersionSchema
    """
    book = await access.book(address.book_id)
    version = await marks.set(book, address.page_id, address.version_id, form.to_note())
    return PageVersionSchema.of(version, address.book_id, request)


@router.get('/{book_id}/versions/collectable')
async def collectable_versions(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    processing: FromDishka[ProcessingService],
) -> CollectionReportSchema:
    """Count the versions a collection would delete now and the space their files take, and change nothing.

    The versions are the ones ``POST /books/{book_id}/versions/collect`` deletes, chosen by the same rule.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The number of versions and the bytes their files take.
    :rtype: CollectionReportSchema
    """
    book = await access.book(book_id)
    return CollectionReportSchema.model_validate(await processing.collection_report(book))


@router.post('/{book_id}/versions/collect', status_code=status.HTTP_202_ACCEPTED)
async def collect_versions(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    processing: FromDishka[ProcessingService],
) -> JobSchema:
    """Delete the versions nothing needs, in the background, and answer with the queued job.

    A version goes when it is not current, not in the chain of inputs of a current version, not a base version, not
    marked Good and without a comment, and, for a preview, older than its retention period. It goes with its files and
    its row. A collection that is queued already is the answer. A run queues one by itself when it ends.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The queued job.
    :rtype: JobSchema
    """
    book = await access.book(book_id)
    return JobSchema.model_validate(await processing.start_collection(book))
