"""The steps of the recipes of a book, each named by its identifier, which is unique in the book.

A step can take another type, and a field of its parameters can take a value for a part of the pages: the open page, the
pages the user selected, the odd pages, the even pages, or a group. Setting or taking back a value marks the stage of
each page whose parameters change stale, and processes nothing, and the value is checked against the parameters of the
processor of the step on each page it reaches before the route answers, so a field the processor does not have, or a
value out of its range, is a 422. A page takes each field from its own value, else from the value of its group, else
from the value of the odd or the even pages, else from the step of the recipe. The changes are one batch of the
history, so one undo takes the value back from every page it reached.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path, Query, status

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.routers.pages import PAGE_ID_DESCRIPTION
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.page_history import PageHistoryEntrySchema
from bookreviver.api.schemas.page_settings import (
    ValueChangesSchema,
    ValueForm,
    ValueTargetModel,
)
from bookreviver.api.schemas.processing import (
    RecipeSchema,
    StepTypeBody,
)
from bookreviver.domain.ids import BookId, PageId, StepId
from bookreviver.domain.page_steps import PageStepAddress
from bookreviver.domain.step_values import ValueField
from bookreviver.services.model_installs import ModelInstalls
from bookreviver.services.page_settings import PageSettingsService
from bookreviver.services.processing import ProcessingService
from bookreviver.services.recipe_order import RecipeOrder

if TYPE_CHECKING:
    from bookreviver.domain.step_values import ValueTarget

STEP_ID_DESCRIPTION: str = 'Identifier of the step'


router = APIRouter(prefix='/books', tags=['steps'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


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
class FieldPath(StepPath):
    """The identifiers in the address of one field of one step of a recipe.

    :ivar name: Name of the field in the parameters of the step.
    """

    name: Annotated[str, Path(description='Name of the field in the parameters of the step', min_length=1)]

    def of(self, target: ValueTarget) -> ValueField:
        """Name the field together with the pages a value of it is for.

        :param target: The pages the value is for.
        :type target: ValueTarget
        :returns: The field the service works on.
        :rtype: ValueField
        """
        return ValueField(step_id=self.step_id, name=self.name, target=target)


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


@router.post('/{book_id}/steps/{step_id}/model-installation', status_code=status.HTTP_202_ACCEPTED)
async def install_step_model(
    access: AccessDep, address: Annotated[StepPath, Depends()], models: FromDishka[ModelInstalls]
) -> JobSchema:
    """Queue a job that installs the model the step reads with, which its parameters in the recipes choose.

    The model is installed once for the machine, so every book whose steps choose it can read with it afterwards. A
    model of a provider in the cloud, which nothing installs, makes the job fail with the reason, and so does a server
    of the local models that does not answer. A step whose processor reads with one model of its own answers 422, and a
    step the book does not have 404.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book and the step.
    :type address: StepPath
    :param models: Lister and installer of the models of the steps.
    :type models: ModelInstalls
    :returns: The queued job.
    :rtype: JobSchema
    """
    book = await access.book(address.book_id)
    return JobSchema.model_validate(await models.start(book, address.step_id))


@router.put('/{book_id}/steps/{step_id}/values/{name}')
async def put_value(
    access: AccessDep,
    address: Annotated[FieldPath, Depends()],
    form: ValueForm,
    settings: FromDishka[PageSettingsService],
) -> ValueChangesSchema:
    """Set the value pages use for one field of a step, and mark the stage of each page whose parameters change stale.

    The pages are the open page or the pages the user selected, the odd pages, the even pages, or the pages of a group.
    The other pages keep what they had, and so do these pages for every other field. A page that takes the field from
    a stronger part, which is its own value or its group, is left as it is. The answer is 422 for a field the processor
    of the step does not have and for a value out of its range, and 404 for a step no recipe of its stage holds, and
    nothing is processed by this request.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the step and the field.
    :type address: FieldPath
    :param form: The pages and the value.
    :type form: ValueForm
    :param settings: Page settings service of the request.
    :type settings: PageSettingsService
    :returns: The batch and the changes written, one on each page whose parameters change.
    :rtype: ValueChangesSchema
    """
    book = await access.book(address.book_id)
    done = await settings.change(book, address.of(form.to_target()), form.value)
    return ValueChangesSchema(
        batch_id=done.batch_id, changes=[PageHistoryEntrySchema.model_validate(change) for change in done.changes]
    )


@router.delete('/{book_id}/steps/{step_id}/values/{name}')
async def delete_value(
    access: AccessDep,
    address: Annotated[FieldPath, Depends()],
    target: Annotated[ValueTargetModel, Query()],
    settings: FromDishka[PageSettingsService],
) -> ValueChangesSchema:
    """Take a field back from the pages, so they take it from the next part, and mark their stages stale.

    The answer is 404 when none of the pages has a value of its own for the field, or the book has no such step, or
    no recipe of its stage holds it.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the step and the field.
    :type address: FieldPath
    :param target: The pages, the odd pages, the even pages or the group the value was set for.
    :type target: ValueTargetModel
    :param settings: Page settings service of the request.
    :type settings: PageSettingsService
    :returns: The batch and the changes written, one on each page whose parameters change.
    :rtype: ValueChangesSchema
    """
    book = await access.book(address.book_id)
    done = await settings.reset(book, address.of(target.to_target()))
    return ValueChangesSchema(
        batch_id=done.batch_id, changes=[PageHistoryEntrySchema.model_validate(change) for change in done.changes]
    )
