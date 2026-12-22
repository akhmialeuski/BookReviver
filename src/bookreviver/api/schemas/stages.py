"""Schemas of the stages of a book as a whole: the summary of each stage, the row of a page in one, the progress.

The stage bar draws itself from the summaries, the strip of pages from the rows, and the book list from the progress,
so each comes from one request instead of one for each page. The row of a page carries the current version of the
stage whole, in the same schema as the versions of a page, so the strip shows the result of this very stage with the
same image paths, data and review mark as everywhere else. The row also carries the picture of the page at the place the
list was asked for, which the server picks, so the strip and the canvas of a step never choose a version each.
"""

from typing import TYPE_CHECKING, Self

from bookreviver.api.schemas.base import ResponseModel
from bookreviver.api.schemas.processing import PageVersionSchema
from bookreviver.domain.ids import PageId, RecipeId, StepId
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.stages import (
    FigureState,
    PageStageStatus,
    ReviewReason,
    Stage,
    StageStatus,
    StaleReason,
    StepFlag,
)

if TYPE_CHECKING:
    from starlette.requests import Request

    from bookreviver.domain.ids import BookId
    from bookreviver.domain.stage_summaries import StageRow, StepRow


class KindRecipeSchema(ResponseModel):
    """The recipe of one kind of page of a stage, with how many pages of the book are of the kind.

    :ivar kind: The kind of page, which is also the name of the recipe.
    :ivar recipe_id: The recipe.
    :ivar pages: Pages with an image that are of the kind, which are the pages the recipe processes.
    """

    kind: RecipeKind
    recipe_id: RecipeId
    pages: int


class StepPagesSchema(ResponseModel):
    """How many pages of a stage a run stopped at one step.

    :ivar through_step_id: The last step the pages were run through.
    :ivar pages: Pages with an image, not failed, that stopped at the step.
    """

    through_step_id: StepId
    pages: int


class StageSummarySchema(ResponseModel):
    """One stage of a book summed over its pages.

    :ivar stage: The stage.
    :ivar available: Whether the stage can be worked in: a stage done by hand always can, and any other when a
                     processor of the stage is installed.
    :ivar manual: Whether the user does the stage by hand, so it has no counts.
    :ivar pages: Number of pages of the book with an image, which a run of the stage goes over.
    :ivar fresh: Pages whose result of the stage is up to date.
    :ivar stale: Pages whose result is out of date.
    :ivar failed: Pages the stage failed on.
    :ivar not_run: Pages the stage has not run on.
    :ivar review: Pages, not failed, whose result asks for a second look.
    :ivar check: Pages the strip lists under Check: stale, failed or marked, each counted once.
    :ivar partial: Pages, not failed, that were run through some of the steps of their recipe only.
    :ivar recipes: The recipe of each kind of page the stage has, in the order of the kinds, each with the number of
                   pages of the kind. Empty before the stage is first used.
    :ivar stopped: How many pages stopped at each step, the first step first.
    """

    stage: Stage
    available: bool
    manual: bool
    pages: int
    fresh: int
    stale: int
    failed: int
    not_run: int
    review: int
    check: int
    partial: int
    recipes: list[KindRecipeSchema]
    stopped: list[StepPagesSchema]


class StepPageSchema(ResponseModel):
    """One page of a book at one step of a stage: what the step read and made, and where its shape comes from.

    :ivar step_id: The step of the recipe.
    :ivar state: Where the shape of the step on the page comes from: the default, found by the step, set by hand, or
                 skipped because the page is a leaf the program drew.
    :ivar input_version: The version the step reads on the page, which the canvas of the step shows, or None when the
                         page has not come as far as the step or is not run.
    :ivar version: The version the step made on the page, or None when the page was not run through the step.
    :ivar flags: Why the page asks for a look at the step: the step is unsure of it, what it found departs from the
                 book, it is set by hand, or it is a leaf the program drew and was skipped. The strip of the open step
                 lists pages by these.
    """

    step_id: StepId
    state: FigureState
    input_version: PageVersionSchema | None
    version: PageVersionSchema | None
    flags: list[StepFlag]

    @classmethod
    def of(cls, row: StepRow, book_id: BookId, request: Request) -> Self:
        """Build the schema of the row of a page at a step.

        :param row: The row.
        :type row: StepRow
        :param book_id: Book owning the page, whose keys place the files of the versions.
        :type book_id: BookId
        :param request: The request, whose application knows the route that serves the images.
        :type request: Request
        :returns: The schema.
        :rtype: Self
        """
        return cls(
            step_id=row.step_id,
            state=row.state,
            input_version=None
            if row.input_version is None
            else PageVersionSchema.of(row.input_version, book_id, request),
            version=None if row.version is None else PageVersionSchema.of(row.version, book_id, request),
            flags=list(row.flags),
        )


class StagePageSchema(ResponseModel):
    """One page of a book in one stage: where it stands there and the version that is its result.

    :ivar page_id: The page.
    :ivar stale_reason: What took the result out of date, when known.
    :ivar status: The state of the stage on the page, or ``not-run`` when the stage has not run on it.
    :ivar review: Why the result asks for a second look, or None.
    :ivar recipe_id: Recipe the page was processed by, or None.
    :ivar kind: The kind of the page, by which the recipe that processes it in the stage is chosen.
    :ivar version: The current version of the stage on the page with its data and images, or None.
    :ivar through_step_id: The last step of the recipe the page was run through when that is before the last step that
                           is on, so the page is not ready for the next stage, or None.
    :ivar review_processor: Key of the processor of the first step of this stage that marked the page, or None.
    :ivar step: The page at the step the list was asked for, or None for a list of the stage alone.
    :ivar marked_bad: Whether the user marked bad the result the row stands on: the version of the step the list was
                      asked for, else the current version of the stage.
    :ivar picture: The version that stands for the page at the place the list was asked for, so the strip and the canvas
                   draw the same picture. With ``step`` it is the version the step reads on the page; a page that has
                   not come as far as the step has the last version of the stage before it, and one the stage has not
                   run on, or whose recipe has no such step switched on, has the version the stage reads. Without
                   ``step`` it is the current version of the stage, else the version the stage reads. It is never the
                   result of the step or of a later one, nor a version of a later stage. None when the page has no image
                   to draw, such as a placeholder.
    """

    page_id: PageId
    status: PageStageStatus
    stale_reason: StaleReason | None
    review: ReviewReason | None
    recipe_id: RecipeId | None
    kind: RecipeKind
    version: PageVersionSchema | None
    through_step_id: StepId | None
    review_processor: str | None
    step: StepPageSchema | None
    marked_bad: bool
    picture: PageVersionSchema | None

    @classmethod
    def of(cls, row: StageRow, book_id: BookId, request: Request) -> Self:
        """Build the schema of the row of a page.

        :param row: The row.
        :type row: StageRow
        :param book_id: Book owning the page, whose keys place the files of the version.
        :type book_id: BookId
        :param request: The request, whose application knows the route that serves the images.
        :type request: Request
        :returns: The schema.
        :rtype: Self
        """
        version = None if row.head_version is None else PageVersionSchema.of(row.head_version, book_id, request)
        return cls(
            page_id=row.page_id,
            status=row.status,
            stale_reason=row.stale_reason,
            review=row.review,
            recipe_id=row.recipe_id,
            kind=row.kind,
            version=version,
            through_step_id=row.through_step_id,
            review_processor=row.review_processor,
            step=None if row.step is None else StepPageSchema.of(row.step, book_id, request),
            marked_bad=row.marked_bad,
            picture=None if row.picture is None else PageVersionSchema.of(row.picture, book_id, request),
        )


class StageProgressSchema(ResponseModel):
    """The status of one stage of a book in the book list.

    :ivar stage: The stage.
    :ivar status: Where the stage stands: done, needs a look, running, waiting, or not available yet.
    """

    stage: Stage
    status: StageStatus
