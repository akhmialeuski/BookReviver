"""The stages of a book as a whole: the summary of every stage, the pages of a stage, and the steps of a page.

The stage bar draws the summary, the strip the pages of a stage, and the step bar the steps of the open page. The
recipes, the runs and the previews of a stage live in the processing router. These routes only read. The summary and
the strip each answer for the whole book in one request, so the interface never asks page by page, and the steps of
the open page answer for every step of its bar in one request, so a page turn never asks step by step.
"""

from dataclasses import dataclass
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi_pagination import Page, Params

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import ManifestPage, ManifestParams, Pager
from bookreviver.api.routers.processing import StagePath
from bookreviver.api.schemas.stages import StagePageSchema, StageSummarySchema, StepPageSchema
from bookreviver.api.schemas.types import RECIPE_STEPS_MAX_LENGTH
from bookreviver.domain.ids import BookId, PageId, StepId
from bookreviver.domain.stage_summaries import StageRow, StageSummary, StepRow
from bookreviver.services.stage_summaries import StageSummaries


@dataclass(frozen=True)
class StageRowsPath(StagePath):
    """The address of the rows of a stage, with the request, whose application knows the route that serves the images.

    :ivar book_id: Identifier of the book, which names its images in their addresses.
    :ivar request: The request.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    request: Request


@dataclass(frozen=True)
class PageStepsPath(StageRowsPath):
    """The address of one page of a book in a stage, whose rows at the steps of the stage are read.

    :ivar page_id: Identifier of the page.
    """

    page_id: Annotated[PageId, Path(description='Identifier of the page')]


router = APIRouter(prefix='/books', tags=['stages'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


@router.get('/{book_id}/stages')
async def list_stages(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    params: Annotated[Params, Depends()],
    stages: FromDishka[StageSummaries],
) -> Page[StageSummarySchema]:
    """List the stages of a book in the order of the pipeline, each summed over the pages of the book.

    A stage is available when it is done by hand or a processor of it is installed. The counts of a stage done by hand
    are zero.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param params: Page number and size from the query; the ten stages fit one page of the default size.
    :type params: Params
    :param stages: Stage summaries of the request.
    :type stages: StageSummaries
    :returns: One page of the stages.
    :rtype: Page[StageSummarySchema]
    """
    book = await access.book(book_id)
    pager = Pager[StageSummary, StageSummarySchema](params, StageSummarySchema.model_validate)
    return pager.page(await stages.stages(book, pager.request))


@router.get('/{book_id}/stages/{stage}/pages')
async def list_stage_pages(
    access: AccessDep,
    address: Annotated[StageRowsPath, Depends()],
    params: Annotated[ManifestParams, Depends()],
    stages: FromDishka[StageSummaries],
    step: Annotated[StepId | None, Query(description='A step of a recipe of the stage to place every page at')] = None,
) -> ManifestPage[StagePageSchema]:
    """List the pages of a book in book order, each with where it stands in a stage and the version that is its result.

    A page the stage has not run on has the status ``not-run`` and no version. A page holds up to a thousand rows, as
    the page manifest does, so a strip of a whole book takes few requests. With ``step`` every row also says what that
    step read and made on its page and where the shape of the step comes from; a step no recipe of the stage has is a
    404. Every row has a ``picture``, the version that stands for the page at the place asked for: the version the step
    reads, or the last version of the stage before it for a page that has not come as far, or else what the stage reads;
    without ``step`` the current version of the stage, else what the stage reads. A strip and a canvas draw it alike.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and the stage, and the request.
    :type address: StageRowsPath
    :param params: Page number and size from the query, the size up to a thousand.
    :type params: ManifestParams
    :param stages: Stage summaries of the request.
    :type stages: StageSummaries
    :param step: The step to place every page at, or None for the rows of the stage alone.
    :type step: StepId | None
    :returns: One page of the rows of the stage.
    :rtype: ManifestPage[StagePageSchema]
    """
    book = await access.book(address.book_id)
    to_schema = partial(StagePageSchema.of, book_id=address.book_id, request=address.request)
    pager = Pager[StageRow, StagePageSchema](params, to_schema)
    return pager.page(await stages.rows(book, address.stage, pager.request, step))


@router.get('/{book_id}/stages/{stage}/pages/{page_id}/steps')
async def list_page_steps(
    access: AccessDep,
    address: Annotated[PageStepsPath, Depends()],
    params: Annotated[Params, Depends()],
    stages: FromDishka[StageSummaries],
    step: Annotated[
        list[StepId],
        Query(
            min_length=1,
            max_length=RECIPE_STEPS_MAX_LENGTH,
            description='The steps of a recipe of the stage to place the page at, in the order of the rows',
        ),
    ],
) -> Page[StepPageSchema]:
    """List where one page stands at each of some steps of a stage, as the rows of the stage at each step hold it.

    A row says what the step read and made on the page and where the shape of the step comes from, and the rows come in
    the order the steps are asked for. A step no recipe of the stage has is a 404, as is a page the book does not hold.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the stage and the page, and the request.
    :type address: PageStepsPath
    :param params: Page number and size from the query.
    :type params: Params
    :param stages: Stage summaries of the request.
    :type stages: StageSummaries
    :param step: The steps to place the page at.
    :type step: list[StepId]
    :returns: One page of the rows of the page at the steps.
    :rtype: Page[StepPageSchema]
    """
    book = await access.book(address.book_id)
    to_schema = partial(StepPageSchema.of, book_id=address.book_id, request=address.request)
    pager = Pager[StepRow, StepPageSchema](params, to_schema)
    return pager.page(await stages.page_steps(book, address.stage, address.page_id, step, pager.request))
