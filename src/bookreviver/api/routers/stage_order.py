"""The order a book puts its image stages in, after Geometry, which says what each of them reads.

FastAPI publishes a route's docstring as the description of its operation, up to a form feed. Each route docstring
puts a form feed before its reST fields, so the parameter lists stay in the code and out of the OpenAPI schema.
"""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Body, Depends, Path

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.schemas.stage_order import StageOrderForm, StageOrderSchema
from bookreviver.domain.ids import BookId
from bookreviver.services.stage_order import StageOrdering

router = APIRouter(prefix='/books', tags=['stage-order'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


@router.get('/{book_id}/stage-order')
async def get_stage_order(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    ordering: FromDishka[StageOrdering],
) -> StageOrderSchema:
    """Return the order of the stages of a book, with the steps of its recipes that read a stage it puts later.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param ordering: The order of the stages of books.
    :type ordering: StageOrdering
    :returns: The order and its issues.
    :rtype: StageOrderSchema
    """
    book = await access.book(book_id)
    return StageOrderSchema.of(await ordering.read(book))


@router.put('/{book_id}/stage-order')
async def put_stage_order(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    form: Annotated[StageOrderForm, Body()],
    ordering: FromDishka[StageOrdering],
) -> StageOrderSchema:
    """Put the image stages of a book in another order, which takes the results of the stages it moves out of date.

    The answer is 422 when a step of a recipe cannot work in the order, with the reason its processor gives, or when the
    order does not name Layout, Background and Cleanup each once. An order a step only usually avoids is kept and
    answered with its issues.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param form: The new order.
    :type form: StageOrderForm
    :param ordering: The order of the stages of books.
    :type ordering: StageOrdering
    :returns: The order the book keeps now, with its issues.
    :rtype: StageOrderSchema
    """
    book = await access.book(book_id)
    return StageOrderSchema.of(await ordering.change(book, form.to_order()))
