"""The editions of a book: the pages the Typesetting stage set, bound into a PDF or an EPUB, and their files.

Binding is a job: the route records it and answers 202 with it, and the end of the job reaches the browser as an event.
The book keeps the last edition of each format, which the list tells as current while it shows the pages as they are
set now, and whose file is served as an attachment in the media type of its format.
"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka, inject
from fastapi import APIRouter, Body, Depends, Path, status
from fastapi.responses import FileResponse

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import CACHE_CONTROL_HEADER, REVALIDATE, fresh_book
from bookreviver.api.schemas.editions import EditionForm, EditionSchema
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.domain.editions import EditionFormat
from bookreviver.domain.ids import BookId
from bookreviver.services.editions import EditionFile, Editions

FORMAT_DESCRIPTION: str = 'Format of the edition'
EDITION_MEDIA_TYPES: dict[EditionFormat, str] = {
    EditionFormat.PDF: 'application/pdf',
    EditionFormat.EPUB: 'application/epub+zip',
    EditionFormat.DJVU: 'image/vnd.djvu',
}
# The address of the file of an edition stays when the book is bound again, so the browser asks before it reuses a copy
EDITION_CACHE: dict[str, str] = {CACHE_CONTROL_HEADER: REVALIDATE}

router = APIRouter(prefix='/books', tags=['editions'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


@inject
async def opened_edition(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    edition_format: Annotated[EditionFormat, Path(alias='format', description=FORMAT_DESCRIPTION)],
    editions: FromDishka[Editions],
) -> AsyncIterator[EditionFile]:
    """Keep the file of the edition of a format open until the response carrying it has been sent.

    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param edition_format: The format, from the path.
    :type edition_format: EditionFormat
    :param editions: The editions of books.
    :type editions: Editions
    :returns: Iterator yielding once the file and its name, and closing the file afterwards.
    :rtype: AsyncIterator[EditionFile]
    :raises NotFoundError: If the book has no edition of the format.
    """
    book = await access.book(book_id)
    # try/finally rather than a context manager around the yield, because FastAPI drives this generator
    opened = AsyncExitStack()
    try:
        yield await opened.enter_async_context(editions.opened(book, edition_format))
    finally:
        await opened.aclose()


@router.get('/{book_id}/editions')
async def list_editions(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    editions: FromDishka[Editions],
) -> list[EditionSchema]:
    """List the editions the book keeps, the last of each format, with whether each shows the pages as set now.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param editions: The editions of books.
    :type editions: Editions
    :returns: The editions, in the order they were bound.
    :rtype: list[EditionSchema]
    """
    book = await access.book(book_id)
    return [EditionSchema.of(edition) for edition in await editions.editions(book)]


@router.post('/{book_id}/editions', status_code=status.HTTP_202_ACCEPTED)
async def bind_edition(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    form: Annotated[EditionForm, Body()],
    editions: FromDishka[Editions],
) -> JobSchema:
    """Bind an edition of the book in the background, and answer with the queued job.

    The pages kept in the book are bound in book order from the current version of their Typesetting stage, with the
    numbering of the book: a PDF keeps its page labels, an EPUB the page list of the paper book and a DjVu the titles
    of its pages. A page not set, or whose setting is out of date or failed, is bound as an empty page. The answer is
    409 when no page kept in the book is set, or the server has no tools for the format. The job waits behind a job of
    the book that is queued or running, and its edition takes the place of the last one of its format.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param form: The format to bind.
    :type form: EditionForm
    :param editions: The editions of books.
    :type editions: Editions
    :returns: The queued job.
    :rtype: JobSchema
    """
    book = await access.book(book_id)
    return JobSchema.model_validate(await editions.start(book, form.format))


@router.get(
    '/{book_id}/editions/{format}/file',
    response_class=FileResponse,
    responses={
        status.HTTP_200_OK: {
            'content': {media_type: {} for media_type in EDITION_MEDIA_TYPES.values()},
            'description': 'The file of the edition',
        }
    },
)
async def edition_file(
    edition_format: Annotated[EditionFormat, Path(alias='format', description=FORMAT_DESCRIPTION)],
    file: Annotated[EditionFile, Depends(opened_edition)],
) -> FileResponse:
    """Send the file of the last edition of a format the book was bound in, as a file named after the book.

    \N{FORM FEED}
    :param edition_format: The format, from the path.
    :type edition_format: EditionFormat
    :param file: The file, kept open until the response has been sent, and its name.
    :type file: EditionFile
    :returns: The file.
    :rtype: FileResponse
    """
    return FileResponse(
        file.path, media_type=EDITION_MEDIA_TYPES[edition_format], filename=file.name, headers=EDITION_CACHE
    )
