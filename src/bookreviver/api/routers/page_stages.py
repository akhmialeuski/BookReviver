"""The stages of one page: the version each holds, and the edits and the settings its steps read on the page.

A page keeps every version it was ever given, a stage points at the current one, and the user may make another ready
version the current one, which is a job, so it waits behind the jobs that may read the versions. The edits and the
settings of a stage are listed for all its steps at once, so the interface reads a stage of a page in one request.
"""

from dataclasses import dataclass
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path, Request, status
from fastapi_pagination import Page, Params

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import Pager
from bookreviver.api.routers.pages import PAGE_ID_DESCRIPTION, PagePath
from bookreviver.api.routers.stages import STAGE_DESCRIPTION
from bookreviver.api.schemas.edits import PageEditSchema
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.page_settings import (
    PageStepSettingsSchema,
)
from bookreviver.api.schemas.processing import (
    HeadChoice,
    PageStageSchema,
)
from bookreviver.domain.ids import BookId, PageId
from bookreviver.domain.page_steps import PageEdit
from bookreviver.domain.slices import Slice
from bookreviver.domain.stages import PageStage, Stage
from bookreviver.domain.step_values import PageStepSettings
from bookreviver.services.edits import EditService
from bookreviver.services.page_settings import PageSettingsService
from bookreviver.services.processing import ProcessingService

router = APIRouter(prefix='/books', tags=['page-stages'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


@dataclass(frozen=True)
class PageStagePath:
    """The identifiers in the address of one stage of one page of a book.

    :ivar book_id: Identifier of the book.
    :ivar page_id: Identifier of the page.
    :ivar stage: The stage.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    page_id: Annotated[PageId, Path(description=PAGE_ID_DESCRIPTION)]
    stage: Annotated[Stage, Path(description=STAGE_DESCRIPTION)]


@dataclass(frozen=True)
class EditsPath:
    """The identifiers in the address of the edits of one stage of one page.

    :ivar book_id: Identifier of the book.
    :ivar page_id: Identifier of the page.
    :ivar stage: The stage.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    page_id: Annotated[PageId, Path(description='Identifier of the page')]
    stage: Annotated[Stage, Path(description='Stage of the steps that read the edits')]


@dataclass(frozen=True)
class SettingsPath:
    """The identifiers in the address of the settings of one stage of one page.

    :ivar page_id: Identifier of the page.
    :ivar stage: The stage.
    """

    page_id: Annotated[PageId, Path(description='Identifier of the page')]
    stage: Annotated[Stage, Path(description='Stage of the steps the settings are for')]


@router.get('/{book_id}/pages/{page_id}/stages')
async def list_page_stages(
    access: AccessDep,
    address: Annotated[PagePath, Depends()],
    params: Annotated[Params, Depends()],
    processing: FromDishka[ProcessingService],
) -> Page[PageStageSchema]:
    """List the stages a page has been through, with the current version and the state of each, in pipeline order.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and of the page.
    :type address: PagePath
    :param params: Page number and size from the query.
    :type params: Params
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: One page of the stage records.
    :rtype: Page[PageStageSchema]
    """
    book = await access.book(address.book_id)
    pager = Pager[PageStage, PageStageSchema](params, PageStageSchema.of)
    return pager.page(await processing.page_stages(book, address.page_id, pager.request))


@router.put('/{book_id}/pages/{page_id}/stages/{stage}', status_code=status.HTTP_202_ACCEPTED)
async def choose_version(
    access: AccessDep,
    address: Annotated[PageStagePath, Depends()],
    body: HeadChoice,
    processing: FromDishka[ProcessingService],
) -> JobSchema:
    """Make a version the current one of a stage of a page in the background, and answer with the queued job.

    The job marks the later stages of the page stale. The version must be ready and made by a full run of this page in
    this stage: the answer is 409 for one that is not, and nothing is queued then. A book runs one job at a time in the
    order they were asked for, so a choice asked for while a run, a measure of the book, a tile cutting or a collection
    is queued or running waits behind it, and the job fails with nothing written when the version stopped being one
    that can be chosen by its turn. A preview of the book is cancelled.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the page and the stage.
    :type address: PageStagePath
    :param body: The version to make current.
    :type body: HeadChoice
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The queued job.
    :rtype: JobSchema
    """
    book = await access.book(address.book_id)
    return JobSchema.model_validate(
        await processing.choose_version(book, address.page_id, address.stage, body.version_id)
    )


@router.get('/{book_id}/pages/{page_id}/stages/{stage}/edits')
async def list_edits(
    access: AccessDep,
    address: Annotated[EditsPath, Depends()],
    params: Annotated[Params, Depends()],
    request: Request,
    edits: FromDishka[EditService],
) -> Page[PageEditSchema]:
    """List the manual edits of one stage of a page, by processor.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the page and the stage.
    :type address: EditsPath
    :param params: Page number and size from the query.
    :type params: Params
    :param request: The request, whose application knows the route that serves a mask.
    :type request: Request
    :param edits: Edit service of the request.
    :type edits: EditService
    :returns: One page of the edits.
    :rtype: Page[PageEditSchema]
    """
    book = await access.book(address.book_id)

    def to_schema(edit: PageEdit) -> PageEditSchema:
        """Build the schema of one edit.

        :param edit: The edit.
        :type edit: PageEdit
        :returns: The schema.
        :rtype: PageEditSchema
        """
        return PageEditSchema.of(edit, address.book_id, request)

    pager = Pager[PageEdit, PageEditSchema](params, to_schema)
    found = await edits.list(book, address.page_id, address.stage)
    window = found[pager.request.offset : pager.request.offset + pager.request.limit]
    return pager.page(Slice(items=window, total=len(found)))


@router.get('/{book_id}/pages/{page_id}/stages/{stage}/settings')
async def list_settings(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    address: Annotated[SettingsPath, Depends()],
    params: Annotated[Params, Depends()],
    settings: FromDishka[PageSettingsService],
) -> Page[PageStepSettingsSchema]:
    """List the steps of one stage of a page that have values of the page or of a part of the pages.

    Each step comes with the fields the page changes for itself, with the values of the odd pages, the even pages and
    the groups for the step, and with the parameters the step runs with on the page.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param address: Identifiers of the book, the page and the stage.
    :type address: SettingsPath
    :param params: Page number and size from the query.
    :type params: Params
    :param settings: Page settings service of the request.
    :type settings: PageSettingsService
    :returns: One page of the settings, by step.
    :rtype: Page[PageStepSettingsSchema]
    """
    book = await access.book(book_id)

    def to_schema(entry: PageStepSettings) -> PageStepSettingsSchema:
        """Build the schema of the settings of one step.

        :param entry: What the page runs the step with.
        :type entry: PageStepSettings
        :returns: The schema.
        :rtype: PageStepSettingsSchema
        """
        return PageStepSettingsSchema.model_validate(entry)

    pager = Pager[PageStepSettings, PageStepSettingsSchema](params, to_schema)
    found = await settings.list(book, address.page_id, address.stage)
    window = found[pager.request.offset : pager.request.offset + pager.request.limit]
    return pager.page(Slice(items=window, total=len(found)))
