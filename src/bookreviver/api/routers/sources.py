"""The sources a book was assembled from and their scans, the records of where the book came from that an upload makes.

``POST /books/{book_id}/sources`` takes any number of files, whether chosen one by one or as a whole directory,
puts an import job on the board and answers 202 with it at once. The files are imported in the background, and the job
and the events of the book tell the browser how it goes. Every file of an upload is a source with a status, and the
rejected and skipped ones are the report of the import. The list shows the imported sources unless it is asked for the
others, and the report is closed by deleting them all.

FastAPI parses a declared body before it runs any dependency, so a route with a ``File()`` parameter would spool the
upload to disk before the caller is known to be signed in, to own the book or to be allowed another import. The
upload route therefore declares no body. A dependency reads the form after the actor and the book have been checked,
and the schema of the body is given to OpenAPI by ``openapi_extra``. Starlette's parser stops at 1000 files and answers
a 400 of its own, so it is given no ceiling. The one limit is then ``max_upload_files``, which
``ImportService.start_import`` enforces and answers with its 413 problem for any number of files past it.

A source is deleted here, with its files and its scans, and the pages of the book stay with their own images. That is
also how a user gets out of an import that keeps failing on one scan: the source is deleted by hand.
"""

import math
from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka, inject
from fastapi import APIRouter, Depends, Path, Query, Request, UploadFile, status
from fastapi.exceptions import RequestValidationError
from fastapi_pagination import Page, Params
from pydantic import ValidationError

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import Pager
from bookreviver.api.schemas.imports import UploadForm
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.pages import PageAnchorBody
from bookreviver.api.schemas.sources import ScanQuery, ScanSchema, SourceSchema
from bookreviver.domain.ids import BookId, SourceId
from bookreviver.domain.sources import Scan, Source, SourceStatus
from bookreviver.services.imports import ImportService
from bookreviver.services.pages import PageService
from bookreviver.services.sources import SourceService

SOURCE_ID_DESCRIPTION: str = 'Identifier of the source'


STATUS_DESCRIPTION: str = 'List the files in these statuses; the imported sources by default'


# The statuses the list shows when it is asked for none, which are the sources of the book and not the import report
IMPORTED_ONLY: frozenset[SourceStatus] = frozenset({SourceStatus.IMPORTED})


# Starlette's parser takes a float limit, and infinity leaves the count of files to the service
MULTIPART_FILES_UNLIMITED: float = math.inf


MULTIPART_MEDIA_TYPE: str = 'multipart/form-data'


FILES_FIELD: str = 'files'


@inject
async def read_upload(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    request: Request,
    imports: FromDishka[ImportService],
) -> AsyncIterator[list[UploadFile]]:
    """Read the uploaded files of the request, once the caller may import into the book.

    The form is closed when the response has been sent, which removes the temporary files it spooled.

    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param request: The request, whose multipart body holds the files.
    :type request: Request
    :param imports: Import service of the request.
    :type imports: ImportService
    :returns: Iterator yielding once the uploaded files, and closing the form afterwards.
    :rtype: AsyncIterator[list[UploadFile]]
    :raises RequestValidationError: If the form holds no file, or a ``files`` field that is not one.
    """
    book = await access.book(book_id)
    await imports.authorize_upload(book)
    form = await request.form(max_files=MULTIPART_FILES_UNLIMITED)
    # try/finally rather than a context manager around the yield, because FastAPI drives this generator
    try:
        try:
            yield UploadForm.model_validate({FILES_FIELD: form.getlist(FILES_FIELD)}).files
        except ValidationError as error:
            raise RequestValidationError(error.errors()) from error
    finally:
        await form.close()


router = APIRouter(prefix='/books', tags=['sources'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


# The statuses are a parameter of their own beside the page parameters, not a field of a query model: a list field of a
# model taken with ``Depends()`` is read as a body, and a model taken with ``Query()`` beside the page parameters is
# published as one opaque object
@router.get('/{book_id}/sources')
async def list_sources(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    params: Annotated[Params, Depends()],
    sources: FromDishka[SourceService],
    status: Annotated[frozenset[SourceStatus], Query(description=STATUS_DESCRIPTION)] = IMPORTED_ONLY,
) -> Page[SourceSchema]:
    """List the sources of a book in the order they were recorded, the imported ones unless ``status`` says more.

    The rejected and skipped files are the report of an import: the files no check let through, with their reasons, and
    the files a cancelled import never reached.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param params: Page number and size.
    :type params: Params
    :param sources: Source service of the request.
    :type sources: SourceService
    :param status: Statuses of the files to list.
    :type status: frozenset[SourceStatus]
    :returns: One page of the book's files in the statuses.
    :rtype: Page[SourceSchema]
    """
    book = await access.book(book_id)
    pager = Pager[Source, SourceSchema](params, SourceSchema.model_validate)
    return pager.page(await sources.list(book, pager.request, statuses=status))


@router.post(
    '/{book_id}/sources',
    status_code=status.HTTP_202_ACCEPTED,
    openapi_extra={
        'requestBody': {
            'required': True,
            'content': {MULTIPART_MEDIA_TYPE: {'schema': UploadForm.model_json_schema()}},
        }
    },
)
async def upload_sources(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    files: Annotated[list[UploadFile], Depends(read_upload)],
    imports: FromDishka[ImportService],
) -> JobSchema:
    """Receive the files of an upload and import them in the background, each one as a source of the book.

    The response is the queued job. Every file of the upload becomes a source of the book, and the ones the import
    rejected, with the reason, or skipped when it was cancelled, are listed by the sources of the book until the
    reader closes the report. A book imports one upload at a time.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param files: The uploaded files, read once the caller was checked.
    :type files: list[UploadFile]
    :param imports: Import service of the request.
    :type imports: ImportService
    :returns: The queued import job.
    :rtype: JobSchema
    """
    book = await access.book(book_id)
    return JobSchema.model_validate(await imports.start_import(book, files))


@router.delete('/{book_id}/sources/unimported', status_code=status.HTTP_204_NO_CONTENT)
async def delete_unimported_sources(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    sources: FromDishka[SourceService],
) -> None:
    """Delete the rejected and skipped files of a book, which is closing the report of an import.

    The imported sources stay. The book answers 409 while it imports.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param sources: Source service of the request.
    :type sources: SourceService
    """
    book = await access.book(book_id)
    await sources.delete_unimported(book)


@router.get('/{book_id}/sources/{source_id}')
async def get_source(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    source_id: Annotated[SourceId, Path(description=SOURCE_ID_DESCRIPTION)],
    sources: FromDishka[SourceService],
) -> SourceSchema:
    """Return one source of a book.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param source_id: Identifier of the source.
    :type source_id: SourceId
    :param sources: Source service of the request.
    :type sources: SourceService
    :returns: The source.
    :rtype: SourceSchema
    """
    book = await access.book(book_id)
    return SourceSchema.model_validate(await sources.get(book, source_id))


@router.delete('/{book_id}/sources/{source_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    source_id: Annotated[SourceId, Path(description=SOURCE_ID_DESCRIPTION)],
    sources: FromDishka[SourceService],
) -> None:
    """Delete a source with its files and its scans, leaving the pages of the book with their own images.

    The pages made from the source lose only the reference to their scan. The book answers 409 while it imports.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param source_id: Identifier of the source.
    :type source_id: SourceId
    :param sources: Source service of the request.
    :type sources: SourceService
    """
    book = await access.book(book_id)
    await sources.delete(book, source_id)


@router.get('/{book_id}/scans')
async def list_scans(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    request: Request,
    query: Annotated[ScanQuery, Depends()],
    sources: FromDishka[SourceService],
) -> Page[ScanSchema]:
    """List the scans of a book source by source, or of one source, with the paths of their images once cut.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param request: The request, whose application knows the route that serves the images.
    :type request: Request
    :param query: Page number and size, and the source to list the scans of, if any.
    :type query: ScanQuery
    :param sources: Source service of the request.
    :type sources: SourceService
    :returns: One page of scans.
    :rtype: Page[ScanSchema]
    """
    book = await access.book(book_id)
    pager = Pager[Scan, ScanSchema](query, partial(ScanSchema.from_scan, request=request, book_id=book_id))
    return pager.page(await sources.scans(book, pager.request, source_id=query.source_id))


@router.post('/{book_id}/sources/{source_id}/pages/move', status_code=status.HTTP_204_NO_CONTENT)
async def move_source_pages(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    source_id: Annotated[SourceId, Path(description=SOURCE_ID_DESCRIPTION)],
    body: PageAnchorBody,
    pages: FromDishka[PageService],
) -> None:
    """Put every page of one source in a run before or after a page, which places a missing part of the book at once.

    The answer is 409 when the anchor is a page of the source. The new order reaches the browser as a ``book-changed``
    event, so the answer has no body.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param source_id: Identifier of the source whose pages are moved.
    :type source_id: SourceId
    :param body: The page to put them next to, and the side.
    :type body: PageAnchorBody
    :param pages: Page service of the request.
    :type pages: PageService
    """
    book = await access.book(book_id)
    await pages.move_source(book, source_id, body.anchor)
