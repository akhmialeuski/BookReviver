"""Recipes, runs, previews, the stages of a page and its versions.

A stage has one recipe for each kind of page, and a page is processed by the recipe of its kind. Editing a recipe marks
the pages it processed stale and runs nothing. A run and a preview are jobs:
the route records the job and answers 202 with it, and the result reaches the browser as events, since a request
handler never blocks on CPU-bound work. A page keeps every version it was ever given, a stage points at the current
one, and the user may make another ready version the current one, which is a job as well, so it waits behind the jobs
that may read the versions.
"""

from dataclasses import dataclass
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path, Request, status
from fastapi_pagination import Page, Params

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import Pager
from bookreviver.api.routers.pages import PagePath
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.processing import (
    CollectionReportSchema,
    HeadChoice,
    PageStageSchema,
    PageVersionSchema,
    RecipeBody,
    RecipeSchema,
    RunImpactSchema,
    StageRunBody,
    StepPreviewBody,
    StepTypeBody,
    VersionQuery,
)
from bookreviver.domain.ids import BookId, PageId, PageVersionId, RecipeId, StepId
from bookreviver.domain.page_steps import PageStepAddress
from bookreviver.domain.recipes import Recipe, RecipeKey
from bookreviver.domain.stages import PageStage, Stage
from bookreviver.domain.versions import PageVersion
from bookreviver.services.processing import ProcessingService
from bookreviver.services.recipe_order import RecipeOrder
from bookreviver.services.recipe_profiles import RecipeProfiles
from bookreviver.services.run_plans import RunImpactService

PAGE_ID_DESCRIPTION: str = 'Identifier of the page'
STAGE_DESCRIPTION: str = 'Stage of the pipeline'
RECIPE_ID_DESCRIPTION: str = 'Identifier of the recipe'
STEP_ID_DESCRIPTION: str = 'Identifier of the step'
VERSION_ID_DESCRIPTION: str = 'Identifier of the page version'

router = APIRouter(prefix='/books', tags=['processing'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


@dataclass(frozen=True)
class StagePath:
    """The identifiers in the address of one stage of a book, read together so a route keeps to a few parameters.

    :ivar book_id: Identifier of the book.
    :ivar stage: The stage.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    stage: Annotated[Stage, Path(description=STAGE_DESCRIPTION)]


@dataclass(frozen=True)
class RecipePath:
    """The identifiers in the address of one recipe of a stage of a book.

    :ivar book_id: Identifier of the book.
    :ivar stage: The stage.
    :ivar recipe_id: Identifier of the recipe.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    stage: Annotated[Stage, Path(description=STAGE_DESCRIPTION)]
    recipe_id: Annotated[RecipeId, Path(description=RECIPE_ID_DESCRIPTION)]


@dataclass(frozen=True)
class StepPath:
    """The identifiers in the address of one step of a book, which the recipes of its stage hold.

    :ivar book_id: Identifier of the book.
    :ivar step_id: Identifier of the step, which is unique in the book and so names its stage.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    step_id: Annotated[StepId, Path(description=STEP_ID_DESCRIPTION)]


@dataclass(frozen=True)
class PageStepPath(StepPath):
    """The identifiers in the address of one step of a book on one of its pages, where its edit and history live.

    :ivar page_id: Identifier of the page.
    """

    page_id: Annotated[PageId, Path(description=PAGE_ID_DESCRIPTION)]

    @property
    def step(self) -> PageStepAddress:
        """The step on the page the request names."""
        return PageStepAddress(self.page_id, self.step_id)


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
class VersionPath:
    """The identifiers in the address of one version of a page of a book.

    :ivar book_id: Identifier of the book.
    :ivar page_id: Identifier of the page.
    :ivar version_id: Identifier of the version.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    page_id: Annotated[PageId, Path(description=PAGE_ID_DESCRIPTION)]
    version_id: Annotated[PageVersionId, Path(description=VERSION_ID_DESCRIPTION, pattern=r'^[0-9a-f]{16}$')]


@router.get('/{book_id}/stages/{stage}/recipes')
async def list_recipes(
    access: AccessDep,
    address: Annotated[StagePath, Depends()],
    params: Annotated[Params, Depends()],
    processing: FromDishka[ProcessingService],
    order: FromDishka[RecipeOrder],
) -> Page[RecipeSchema]:
    """List the recipes of a stage, one for each kind of page, which a book creates the first time it is asked.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and the stage.
    :type address: StagePath
    :param params: Page number and size from the query.
    :type params: Params
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :param order: Finder of the steps that stand off the place their processors ask for.
    :type order: RecipeOrder
    :returns: One page of the recipes of the stage, in the order of the kinds.
    :rtype: Page[RecipeSchema]
    """
    book = await access.book(address.book_id)
    pager = Pager[Recipe, RecipeSchema](params, lambda recipe: RecipeSchema.of(recipe, order))
    return pager.page(await processing.recipes(book, address.stage, pager.request))


@router.put('/{book_id}/stages/{stage}/recipes/{recipe_id}')
async def put_recipe(
    access: AccessDep,
    address: Annotated[RecipePath, Depends()],
    body: RecipeBody,
    processing: FromDishka[ProcessingService],
    order: FromDishka[RecipeOrder],
) -> RecipeSchema:
    """Replace the steps of a recipe of a stage, which marks the pages it processed stale.

    No page is processed again by this request; the stage is run by ``POST .../run``. A step whose processor is unknown
    or of another stage, or whose parameters do not fit, answers 422, and so do a step that stands where it cannot work
    and a recipe without a switched-on step every recipe of the stage keeps, unless the body asks for the free order.
    A step that stands off its usual place is saved and named in the answer. A step the recipe keeps under another
    processor answers 409: its type is replaced by ``PUT /books/{book_id}/steps/{step_id}/type``.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the stage and the recipe.
    :type address: RecipePath
    :param body: The steps and the order to keep.
    :type body: RecipeBody
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :param order: Finder of the steps that stand off the place their processors ask for.
    :type order: RecipeOrder
    :returns: The recipe as stored, with the defaults of each processor filled in, and the steps that are out of their
              place.
    :rtype: RecipeSchema
    """
    book = await access.book(address.book_id)
    saved = await processing.save_recipe(book, RecipeKey(address.stage, address.recipe_id), body.to_draft())
    return RecipeSchema.of(saved, order)


@router.put('/{book_id}/steps/{step_id}/type')
async def replace_step_type(
    access: AccessDep,
    address: Annotated[StepPath, Depends()],
    body: StepTypeBody,
    processing: FromDishka[ProcessingService],
    order: FromDishka[RecipeOrder],
) -> list[RecipeSchema]:
    """Give a step another type, in every recipe of its stage that holds the step.

    The step keeps its identifier and its place. Each recipe runs it with the parameters it kept for the new type, or
    the defaults of the processor, and keeps those of the earlier type, which come back with it, as do the settings,
    the edits and the values the pages keep for that type. The history of every page that keeps a setting or an edit of
    the step under either type gains the replacement, as one batch whose undo brings the earlier type back. The pages
    that run the step are marked stale and none is processed. A processor that is unknown or of another stage answers
    422, and so does one that would stand where it cannot work or take the place of the step every recipe of the stage
    keeps, unless the body asks for the free order. A step the book does not have, or that no recipe holds, answers
    404. A recipe saved with another processor for a step it keeps answers 409, so this is the one way to change a
    type.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and the step.
    :type address: StepPath
    :param body: The new type and the order to keep.
    :type body: StepTypeBody
    :param processing: Processing service of the request.
    :type processing: ProcessingService
    :param order: Finder of the steps that stand off the place their processors ask for.
    :type order: RecipeOrder
    :returns: The recipes that hold the step as stored, each with the steps that are out of their place.
    :rtype: list[RecipeSchema]
    """
    book = await access.book(address.book_id)
    replaced = await processing.replace_step_type(book, address.step_id, body.processor_key, body.order)
    return [RecipeSchema.of(recipe, order) for recipe in replaced]


@router.post('/{book_id}/stages/{stage}/recipes/{recipe_id}/reset')
async def reset_recipe(
    access: AccessDep,
    address: Annotated[RecipePath, Depends()],
    profiles: FromDishka[RecipeProfiles],
    order: FromDishka[RecipeOrder],
) -> RecipeSchema:
    """Put the steps a stage starts with back into a recipe, which marks the pages it processed stale.

    The steps are those of the built-in template of the kind. The recipe keeps its identifier and its kind, and every
    step in it is new. The answer is 404 for a stage that has no steps by default.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the stage and the recipe.
    :type address: RecipePath
    :param profiles: Recipe profile service of the request, which also puts the built-in steps back.
    :type profiles: RecipeProfiles
    :param order: Finder of the steps that stand off the place their processors ask for.
    :type order: RecipeOrder
    :returns: The recipe as stored, with the steps that are out of their place.
    :rtype: RecipeSchema
    """
    book = await access.book(address.book_id)
    reset = await profiles.reset(book, RecipeKey(address.stage, address.recipe_id))
    return RecipeSchema.of(reset, order)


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
    :param access: Access of the signed-in account, which opens the book the path names.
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
    return JobSchema.model_validate(await processing.start_run(book, address.stage, body.to_run(address.stage)))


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
    :param access: Access of the signed-in account, which opens the book the path names.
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
    return JobSchema.model_validate(await processing.start_preview(book, body.to_preview(address.stage)))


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


@router.get('/{book_id}/pages/{page_id}/stages')
async def list_page_stages(
    access: AccessDep,
    address: Annotated[PagePath, Depends()],
    params: Annotated[Params, Depends()],
    processing: FromDishka[ProcessingService],
) -> Page[PageStageSchema]:
    """List the stages a page has been through, with the current version and the state of each.

    The stages come in the order the book puts its stages in.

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
