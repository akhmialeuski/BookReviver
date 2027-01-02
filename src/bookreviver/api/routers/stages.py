"""The stages of a book as a whole: their summary, the pages of one stage, and the runs, previews and measures of one.

The summary is what every stage bar draws from, and the pages of a stage are its strip. These two only read, and each
answers for the whole book in one request, so the interface never asks page by page. The impact of a run only reads as
well: it counts the pages a run would take work from before it is sent. A run, a preview and a measure are
jobs: the route records the job and answers 202 with it, and the result reaches the browser as events, since a request
handler never blocks on CPU-bound work.
"""

from dataclasses import dataclass
from functools import partial
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path, Query, Request, status
from fastapi_pagination import Page, Params

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import ManifestPage, ManifestParams, Pager
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.processing import (
    RunImpactSchema,
    StageRunBody,
    StepPreviewBody,
)
from bookreviver.api.schemas.stages import StageRowSchema, StageSummarySchema
from bookreviver.domain.ids import BookId, StepId
from bookreviver.domain.stage_summaries import StageRow, StageSummary
from bookreviver.domain.stages import Stage
from bookreviver.services.processing import ProcessingService
from bookreviver.services.run_plans import RunImpactService
from bookreviver.services.stage_summaries import StageSummaries

STAGE_DESCRIPTION: str = 'Stage of the pipeline'


@dataclass(frozen=True)
class StagePath:
    """The identifiers in the address of one stage of a book, read together so a route keeps to a few parameters.

    :ivar book_id: Identifier of the book.
    :ivar stage: The stage.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    stage: Annotated[Stage, Path(description=STAGE_DESCRIPTION)]


@dataclass(frozen=True)
class StageRowsPath(StagePath):
    """The address of the rows of a stage, with the request, whose application knows the route that serves the images.

    :ivar book_id: Identifier of the book, which names its images in their addresses.
    :ivar request: The request.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    request: Request


router = APIRouter(prefix='/books', tags=['stages'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


@router.get('/{book_id}/stages')
async def list_stages(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    params: Annotated[Params, Depends()],
    stages: FromDishka[StageSummaries],
) -> Page[StageSummarySchema]:
    """List the stages of a book in the order the book puts them in, each summed over the pages of the book.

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
) -> ManifestPage[StageRowSchema]:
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
    :rtype: ManifestPage[StageRowSchema]
    """
    book = await access.book(address.book_id)
    to_schema = partial(StageRowSchema.of, book_id=address.book_id, request=address.request)
    pager = Pager[StageRow, StageRowSchema](params, to_schema)
    return pager.page(await stages.rows(book, address.stage, pager.request, step))


@router.post('/{book_id}/stages/{stage}/run', status_code=status.HTTP_202_ACCEPTED)
async def run_stage(
    access: AccessDep,
    address: Annotated[StagePath, Depends()],
    body: StageRunBody,
    processing: FromDishka[ProcessingService],
) -> JobSchema:
    """Run a stage over some pages, each by the recipe of its kind, in the background, and answer with the queued job.

    The job makes a version for every step on every page and reports one step of progress for each page. A book runs
    one job at a time in the order they were asked for, so a run asked for while another is queued or running waits
    behind it and reads what it made. A preview of the book is cancelled. A run keeps the settings the pages
    changed for its steps and the manual edits they read. A mode that takes the edits or the settings away answers 409
    until the body confirms it, when it would take them from any page.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names and owns the job.
    :type access: Access
    :param address: Identifiers of the book and the stage.
    :type address: StagePath
    :param body: The pages, or every page with an image, and the mode.
    :type body: StageRunBody
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The queued job.
    :rtype: JobSchema
    """
    book = await access.book(address.book_id)
    run = body.to_run(address.stage)
    return JobSchema.model_validate(await processing.start_run(book, address.stage, run, asker=access.actor))


@router.post('/{book_id}/stages/{stage}/run-impact')
async def run_impact(
    access: AccessDep,
    address: Annotated[StagePath, Depends()],
    body: StageRunBody,
    impact: FromDishka[RunImpactService],
) -> RunImpactSchema:
    """Count the pages a run would take work from, so the user can confirm the run before it is sent.

    The body is the one of the run. A run that keeps the settings and edits of the pages takes work from none. A run
    that drops the work of the pages takes the manual edits of the steps it goes over and the fields the pages changed
    for them. Nothing is written and nothing is queued.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and the stage.
    :type address: StagePath
    :param body: The run, with its mode.
    :type body: StageRunBody
    :param impact: Run impact service of the request.
    :type impact: RunImpactService
    :returns: The pages the run goes over and the pages that lose work to its mode.
    :rtype: RunImpactSchema
    """
    book = await access.book(address.book_id)
    counted = await impact.impact(book, body.to_run(address.stage))
    return RunImpactSchema.model_validate(counted)


@router.post('/{book_id}/stages/{stage}/preview', status_code=status.HTTP_202_ACCEPTED)
async def preview_step(
    access: AccessDep,
    address: Annotated[StagePath, Depends()],
    body: StepPreviewBody,
    processing: FromDishka[ProcessingService],
) -> JobSchema:
    """Preview the steps of a form on one page, in the background, and answer with the queued job.

    The result is a version of the preview scale, announced as ``page-version-ready``, which never becomes the current
    version of the stage.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names and owns the job.
    :type access: Access
    :param address: Identifiers of the book and the stage.
    :type address: StagePath
    :param body: The page, the steps as the form has them, and the step whose result is wanted.
    :type body: StepPreviewBody
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The queued job.
    :rtype: JobSchema
    """
    book = await access.book(address.book_id)
    preview = body.to_preview(address.stage)
    return JobSchema.model_validate(await processing.start_preview(book, preview, asker=access.actor))


@router.post('/{book_id}/stages/{stage}/measure', status_code=status.HTTP_202_ACCEPTED)
async def measure_book(
    access: AccessDep, address: Annotated[StagePath, Depends()], processing: FromDishka[ProcessingService]
) -> JobSchema:
    """Measure the book for a stage in the background, and answer with the queued job.

    The job asks each step of the stage whose plugin reads the whole book what the pages of the stage give it, and
    writes the answer into the parameters of that step in every recipe of the stage, which marks the pages of those
    recipes stale. On Geometry that is the median line height and a page size of the median block with its margins,
    written into the ``geometry.normalize`` step. A preview of the book is cancelled, and the measure waits behind a job
    of the book that is queued or running.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and the stage.
    :type address: StagePath
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :returns: The queued job.
    :rtype: JobSchema
    """
    book = await access.book(address.book_id)
    return JobSchema.model_validate(await processing.start_measure(book, address.stage))
