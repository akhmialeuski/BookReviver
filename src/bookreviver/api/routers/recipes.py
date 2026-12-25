"""The recipes of a stage of a book, one for each kind of page, and the profile a recipe follows.

A page is processed by the recipe of its kind. Editing a recipe marks the pages it processed stale and runs nothing, and
so does putting it back to the steps it starts with. A recipe linked to a profile of the book follows that profile.
"""

from dataclasses import dataclass
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Path
from fastapi_pagination import Page, Params

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import Pager
from bookreviver.api.routers.stages import STAGE_DESCRIPTION, StagePath
from bookreviver.api.schemas.processing import (
    RecipeBody,
    RecipeSchema,
)
from bookreviver.api.schemas.profiles import (
    ProfileLinkBody,
)
from bookreviver.domain.ids import BookId, RecipeId
from bookreviver.domain.recipes import Recipe, RecipeKey
from bookreviver.domain.stages import Stage
from bookreviver.services.processing import ProcessingService
from bookreviver.services.recipe_order import RecipeOrder
from bookreviver.services.recipe_profiles import RecipeProfiles

RECIPE_ID_DESCRIPTION: str = 'Identifier of the recipe'


LINK_PATH: str = '/{book_id}/stages/{stage}/recipes/{recipe_id}/profile'


router = APIRouter(prefix='/books', tags=['recipes'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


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


@router.put(LINK_PATH)
async def put_recipe_profile(
    access: AccessDep,
    address: Annotated[RecipePath, Depends()],
    body: ProfileLinkBody,
    profiles: FromDishka[RecipeProfiles],
    order: FromDishka[RecipeOrder],
) -> RecipeSchema:
    """Record which profile a recipe of a book was made from, so the book can tell how its steps differ from it.

    The steps do not change and no page goes stale. A profile the book does not have answers 404, and so does a recipe
    the book does not have, and a profile of another stage answers 422.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the stage and the recipe.
    :type address: RecipePath
    :param body: The profile of the book, or null to unlink the recipe.
    :type body: ProfileLinkBody
    :param profiles: Profiles service of the request.
    :type profiles: RecipeProfiles
    :param order: Finder of the steps that stand off the place their processors ask for.
    :type order: RecipeOrder
    :returns: The recipe, with the steps that are out of their place.
    :rtype: RecipeSchema
    """
    book = await access.book(address.book_id)
    linked = await profiles.link(book, RecipeKey(address.stage, address.recipe_id), body.profile_id)
    return RecipeSchema.of(linked, order)
