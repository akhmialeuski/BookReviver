"""One step on one page: the edit it reads there, and the history of its changes with the undo of them.

An edit is a frame, an angle, a split line or a mask that the processor of the step reads as an input. It is saved for
the step on the page, replacing the one it had, and is sent as a form because it may come with a mask the user painted.
Saving or deleting an edit marks the stage of the page stale and processes nothing. The shape is checked against the
editor of the processor before the route runs.

The history lists every change of the step on the page, the newest first, and tells which of them were taken back. An
undo takes back the newest change that stands, or every change back to a chosen one. It writes the undos as new changes
and marks the stage of the page stale, and processes nothing. A clear deletes the history of the step on the page, takes
its settings and its edit away, and deletes its results with the results that read them. It is a job of the book: the
route answers 202 with it, and the job waits behind the jobs the book has queued or running.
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
from bookreviver.api.schemas.jobs import JobSchema
from bookreviver.api.schemas.page_history import PageHistoryEntrySchema, UndoForm, UndoneSchema
from bookreviver.domain.history import PageHistoryEntry
from bookreviver.domain.ids import BookId, PageId, StepId
from bookreviver.domain.page_steps import PageStepAddress
from bookreviver.domain.slices import Slice
from bookreviver.services.edits import EditService
from bookreviver.services.page_carry import CarryOverService
from bookreviver.services.page_history import PageHistoryService

router = APIRouter(prefix='/books', tags=['page-steps'], route_class=DishkaRoute, dependencies=[Depends(fresh_book)])


# The form may hold a file, so the schema says it is a multipart form, and the generated client sends it as one
MULTIPART_FORM: str = 'multipart/form-data'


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


@dataclass(frozen=True)
class StepPath:
    """The identifiers in the address of the history of one step on one page.

    :ivar page_id: Identifier of the page.
    :ivar step_id: Identifier of the step of a recipe, which is unique in the book and so names its stage.
    """

    page_id: Annotated[PageId, Path(description='Identifier of the page')]
    step_id: Annotated[StepId, Path(description='Identifier of the step of a recipe')]

    @property
    def step(self) -> PageStepAddress:
        """The page and the step the history belongs to."""
        return PageStepAddress(self.page_id, self.step_id)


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


@router.get('/{book_id}/pages/{page_id}/steps/{step_id}/history')
async def list_history(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    address: Annotated[StepPath, Depends()],
    params: Annotated[Params, Depends()],
    history: FromDishka[PageHistoryService],
) -> Page[PageHistoryEntrySchema]:
    """List the changes of a step on a page, the newest first, with which of them were taken back.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param address: Identifiers of the page and the step.
    :type address: StepPath
    :param params: Page number and size from the query.
    :type params: Params
    :param history: Page history service of the request.
    :type history: PageHistoryService
    :returns: One page of the changes.
    :rtype: Page[PageHistoryEntrySchema]
    """
    book = await access.book(book_id)
    found = await history.list(book, address.step)
    undone = found.undone

    def to_schema(change: PageHistoryEntry) -> PageHistoryEntrySchema:
        """Build the schema of one change, marked when a later change took it back.

        :param change: The change.
        :type change: PageHistoryEntry
        :returns: The schema.
        :rtype: PageHistoryEntrySchema
        """
        return PageHistoryEntrySchema.model_validate(change).model_copy(update={'undone': change.id in undone})

    pager = Pager[PageHistoryEntry, PageHistoryEntrySchema](params, to_schema)
    newest_first = found.changes[::-1]
    window = newest_first[pager.request.offset : pager.request.offset + pager.request.limit]
    return pager.page(Slice(items=window, total=len(newest_first)))


@router.post('/{book_id}/pages/{page_id}/steps/{step_id}/history/undo')
async def undo_change(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    address: Annotated[StepPath, Depends()],
    form: UndoForm,
    history: FromDishka[PageHistoryService],
) -> UndoneSchema:
    """Take back the newest change of a step on a page, or every change back to a chosen one, and mark the stage stale.

    A change of a batch is taken back with the rest of its batch, on every page the batch reached. The answer is 409
    when a layer changed after the change that is taken back, and 200 with no changes when there is nothing to take
    back.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param address: Identifiers of the page and the step.
    :type address: StepPath
    :param form: The oldest change to take back, or none for the newest change alone.
    :type form: UndoForm
    :param history: Page history service of the request.
    :type history: PageHistoryService
    :returns: The undos that were written.
    :rtype: UndoneSchema
    """
    book = await access.book(book_id)
    written = await history.undo(book, address.step, form.change_id)
    return UndoneSchema(changes=[PageHistoryEntrySchema.model_validate(change) for change in written])


@router.delete('/{book_id}/pages/{page_id}/steps/{step_id}/history', status_code=status.HTTP_202_ACCEPTED)
async def clear_history(
    access: AccessDep,
    book_id: Annotated[BookId, Path(description=BOOK_ID_DESCRIPTION)],
    address: Annotated[StepPath, Depends()],
    history: FromDishka[PageHistoryService],
) -> JobSchema:
    """Return a step to its initial state on a page in the background, and answer with the queued job.

    The job deletes the history of the step on the page, its settings, its edit and its results: the versions the step
    made on the page and the versions that read them, with their files and their marks. The stage of the page stands
    on the version the step read, marked stale, and has no current version when the step is the first of its recipe.
    The clear writes nothing to the history, so nothing of it can be undone. The changes of a batch on other pages
    stay. A book runs one job at a time in the order they were asked for, so a clear asked for while a run, a measure
    of the book, a tile cutting or a collection is queued or running waits behind it. A preview of the book is
    cancelled. The answer is 404 when no recipe of the stage of the step holds it, and nothing is queued then.

    \N{FORM FEED}
    :param access: Access of the signed-in account, which opens the book the path names.
    :type access: Access
    :param book_id: Identifier of the book, from the path.
    :type book_id: BookId
    :param address: Identifiers of the page and the step.
    :type address: StepPath
    :param history: Page history service of the request.
    :type history: PageHistoryService
    :returns: The queued job.
    :rtype: JobSchema
    :raises NotFoundError: If the actor has no such book, the book has no such page or step, or no recipe of the
                           stage of the step holds it.
    """
    book = await access.book(book_id)
    return JobSchema.model_validate(await history.start_clear(book, address.step))
