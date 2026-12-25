"""The manual edits of a page: a frame, an angle, a split line or a mask that a processor reads as an input.

An edit is saved for one step of a recipe on one page, replacing the one it had, and is sent as a form
because it may come with a mask the user painted. Saving or deleting an edit marks the stage of the page stale and
processes nothing. The shape is checked against the editor of the processor before the route runs.
"""

from dataclasses import dataclass
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, Form, Path, Request, status
from fastapi_pagination import Page, Params

from bookreviver.api.access import BOOK_ID_DESCRIPTION, AccessDep
from bookreviver.api.freshness import fresh_book
from bookreviver.api.pagination import Pager
from bookreviver.api.schemas.edits import CarryForm, CarryOverSchema, EditForm, PageEditSchema
from bookreviver.api.schemas.page_history import PageHistoryEntrySchema
from bookreviver.domain.ids import BookId, PageId, StepId
from bookreviver.domain.page_steps import PageEdit, PageStepAddress
from bookreviver.domain.slices import Slice
from bookreviver.domain.stages import Stage
from bookreviver.services.edits import EditService
from bookreviver.services.page_carry import CarryOverService

router = APIRouter(prefix='/books', tags=['edits'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])

# The form may hold a file, so the schema says it is a multipart form, and the generated client sends it as one
MULTIPART_FORM: str = 'multipart/form-data'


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
class EditPath:
    """The identifiers in the address of the edit one step of a recipe reads on one page.

    :ivar book_id: Identifier of the book.
    :ivar page_id: Identifier of the page.
    :ivar step_id: Identifier of the step, which is unique in the book and so names its stage.
    """

    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)]
    page_id: Annotated[PageId, Path(description='Identifier of the page')]
    step_id: Annotated[StepId, Path(description='Identifier of the step of a recipe that reads the edit')]

    @property
    def step(self) -> PageStepAddress:
        """The page and the step the edit belongs to."""
        return PageStepAddress(self.page_id, self.step_id)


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


@router.put('/{book_id}/pages/{page_id}/steps/{step_id}/edit')
async def put_edit(
    access: AccessDep,
    address: Annotated[EditPath, Depends()],
    form: Annotated[EditForm, Form(media_type=MULTIPART_FORM)],
    request: Request,
    edits: FromDishka[EditService],
) -> PageEditSchema:
    """Save the edit a step of a recipe reads, replacing the one it had, and mark the stage of the page stale.

    The form carries the editor that drew the edit, its shape as JSON text, and the mask as a file for a brush edit. The
    answer is 422 for an edit the processor of the step does not read, and nothing is processed by this request.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the page and the step.
    :type address: EditPath
    :param form: The editor, the shape and the mask.
    :type form: EditForm
    :param request: The request, whose application knows the route that serves a mask.
    :type request: Request
    :param edits: Edit service of the request.
    :type edits: EditService
    :returns: The edit as stored, with its hash.
    :rtype: PageEditSchema
    """
    book = await access.book(address.book_id)
    stored = await edits.save(book, address.step, form.to_edit(), form.mask)
    return PageEditSchema.of(stored, address.book_id, request)


@router.delete('/{book_id}/pages/{page_id}/steps/{step_id}/edit', status_code=status.HTTP_204_NO_CONTENT)
async def delete_edit(
    access: AccessDep, address: Annotated[EditPath, Depends()], edits: FromDishka[EditService]
) -> None:
    """Delete the edit a step of a recipe reads, and mark the stage of the page stale.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the page and the step.
    :type address: EditPath
    :param edits: Edit service of the request.
    :type edits: EditService
    """
    book = await access.book(address.book_id)
    await edits.delete(book, address.step)


@router.post('/{book_id}/pages/{page_id}/steps/{step_id}/edit/carry-over')
async def carry_over_edit(
    access: AccessDep, address: Annotated[EditPath, Depends()], form: CarryForm, carry: FromDishka[CarryOverService]
) -> CarryOverSchema:
    """Carry the shape this page has set by hand for a step over to other pages, as one batch, and mark them stale.

    The pages are the following ones, the selected ones, or every page of the kind of the step. The whole shape is
    carried and not a part of it, and the settings of each page stay as they are. A page that has a shape of its own set
    by hand is left as it is and listed as skipped, unless the form asks to write over it, and a page that has the same
    shape is neither written nor listed. The changes share a batch, so one undo takes the shape back from every page.
    The answer is 404 when this page has no shape set by hand for the step, and 422 for an edit that is a mask, which
    belongs to one page, and for a carry-over to the selected pages that names none.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param address: Identifiers of the book, the source page and the step.
    :type address: EditPath
    :param form: The pages to carry the shape to, and whether to write over a shape of their own.
    :type form: CarryForm
    :param carry: Carry-over service of the request.
    :type carry: CarryOverService
    :returns: The batch, the changes written and the pages skipped.
    :rtype: CarryOverSchema
    """
    book = await access.book(address.book_id)
    carried = await carry.carry(book, form.to_request(address.step))
    return CarryOverSchema(
        batch_id=carried.batch_id,
        changes=[PageHistoryEntrySchema.model_validate(change) for change in carried.changes],
        skipped=list(carried.skipped),
    )
