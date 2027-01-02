"""Schemas of the processing framework: processors, recipes, runs and previews, stages of a page and page versions.

A processor tells the interface its parameters as a JSON Schema, from which the interface builds the form, so the
schema of a processor is a free-form object here. A recipe is the steps of one stage for one kind of page. A run and a
preview start a job and answer with it, so their bodies only say what
to run. A page version carries its provenance, its transform and, once its files are written, the paths of its images,
which are those of the IIIF route as for every other image; a preview has only the path of its preview image.
"""

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Self

from attrs import evolve
from fastapi import Query
from fastapi_pagination import Params
from pydantic import Field, model_validator

from bookreviver.api.schemas.base import RequestModel, ResponseModel
from bookreviver.api.schemas.images import ImagePathsSchema, iiif_path
from bookreviver.api.schemas.types import (
    RECIPE_STEPS_MAX_LENGTH,
    PageIdList,
    ProcessorKeyText,
    VersionIdentifier,
)
from bookreviver.domain.geometry import EditorKind, TransformKind
from bookreviver.domain.ids import PageId, PageVersionId, RecipeId, RecipeProfileId, StepId
from bookreviver.domain.images import Rendition
from bookreviver.domain.jobs import StageRun, StepPreview
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import ModelState, OrderRuleKind, ProcessorScope, VersionOutput, WorkerPool
from bookreviver.domain.recipes import OrderMode, RecipeDraft, Step
from bookreviver.domain.runs import RunMode
from bookreviver.domain.stages import ReviewReason, Stage, StageState
from bookreviver.domain.versions import (
    ResultMark,
    VersionData,
    VersionFilter,
    VersionOrigin,
    VersionScale,
    VersionState,
)

if TYPE_CHECKING:
    from starlette.requests import Request

    from bookreviver.domain.ids import BookId
    from bookreviver.domain.recipes import Recipe
    from bookreviver.domain.stages import PageStage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.services.recipe_order import RecipeOrder

STEP_INDEX_OUT_OF_RANGE: str = 'The step index must name one of the steps.'


class OrderRuleSchema(ResponseModel):
    """The place a processor asks for relative to the steps of another processor.

    :ivar processor_key: Key of the other processor.
    :ivar reason: One sentence that says why the place matters.
    """

    processor_key: str
    reason: str


class ProcessorSchema(ResponseModel):
    """A processor a recipe can use.

    :ivar key: Key of the processor, such as ``geometry.deskew``.
    :ivar version: Version of its algorithm.
    :ivar title: Name the interface shows.
    :ivar summary: One line that says what the step does, which the catalogue of steps shows, or an empty string.
    :ivar stage: Stage whose recipe it can be put into.
    :ivar scope: Whether it makes one output for a page or one for each part of a scan.
    :ivar outputs: What it writes.
    :ivar parameters: JSON Schema of its parameters, from which the interface builds the form.
    :ivar editor: Editor of the manual edit it reads.
    :ivar pool: Class of worker it runs on.
    :ivar after: Processors whose steps its step usually stands after.
    :ivar before: Processors whose steps its step usually stands before.
    :ivar requires_after: Processors whose steps its step must stand after, which the interface keeps it from leaving.
    :ivar required_in_recipe: Why every recipe of its stage keeps a step of it switched on, or an empty string for a
                              step a recipe may go without.
    :ivar book_fields: Names of the settings that the value 0, an empty text or an empty list leaves to the book, so
                       the interface offers the measure of the book beside them. Empty for a step that needs one page
                       only.
    :ivar paper_tools: Whether the regions editor supports paper sampling and correction strokes.
    :ivar reading_order: Whether it finds the blocks of a page in reading order, which the editor of its regions draws.
    :ivar model_parameter: Name of the parameter that chooses the model its step reads with, which the panel lists with
                           whether each is ready and installs on request, or an empty string for a step without a
                           choice of model.
    """

    key: str
    version: str
    title: str
    summary: str = ''
    stage: Stage
    scope: ProcessorScope
    outputs: list[VersionOutput]
    parameters: dict[str, Any]
    editor: EditorKind
    pool: WorkerPool
    after: list[OrderRuleSchema]
    before: list[OrderRuleSchema]
    requires_after: list[OrderRuleSchema]
    required_in_recipe: str
    book_fields: list[str]
    paper_tools: bool
    reading_order: bool
    model_parameter: str


class ModelChoiceSchema(ResponseModel):
    """One model a step of a processor can read with.

    :ivar name: Value of the parameter of the step that chooses the model.
    :ivar title: Name the interface shows.
    :ivar state: Whether the model is ready on this machine, missing, waiting for the key of its provider, or on a
                 server that does not answer.
    :ivar installable: Whether the application can install it, which it does for a missing model only.
    """

    name: str
    title: str
    state: ModelState
    installable: bool


class StepSchema(ResponseModel):
    """One step of a recipe: a processor and the parameters it runs with.

    :ivar processor_key: Key of the processor.
    :ivar params: Parameters of the step, with the defaults of the processor filled in.
    :ivar enabled: Whether a run and a preview run the step; a step that is off keeps its parameters.
    :ivar step_id: Identifier of the step, which stays as the step is moved and saved and which its manual edits name.
    :ivar origin_step_id: The step of a profile the step was made from, by which the step is matched with the profile,
                          or None.
    """

    processor_key: str
    params: dict[str, Any]
    enabled: bool
    step_id: StepId
    origin_step_id: StepId | None = None


class OrderIssueSchema(ResponseModel):
    """A step that stands where its processor does not want it.

    :ivar step_id: The step that is out of place.
    :ivar processor_key: Key of its processor.
    :ivar kind: Whether the place is the usual one, which the step may leave, or a required one.
    :ivar other_step_id: The step it is compared with.
    :ivar other_key: Key of the processor of that step.
    :ivar reason: One sentence that says why the place matters.
    """

    step_id: StepId
    processor_key: str
    kind: OrderRuleKind
    other_step_id: StepId
    other_key: str
    reason: str


class MissingStepSchema(ResponseModel):
    """A processor every recipe of its stage keeps a step of, which a recipe goes without.

    :ivar processor_key: Key of the processor.
    :ivar reason: One sentence that says why every recipe keeps its step.
    """

    processor_key: str
    reason: str


class RecipeSchema(ResponseModel):
    """A recipe: the ordered steps of one stage for one kind of page.

    :ivar id: Identifier of the recipe.
    :ivar stage: Stage the recipe processes.
    :ivar kind: Kind of the pages the recipe processes, which is also its name.
    :ivar steps: The steps in the order they run.
    :ivar profile_id: The profile of the book the recipe was made from, or null for a recipe that was not.
    :ivar created_at: When the recipe was created.
    :ivar updated_at: When the recipe was last changed.
    :ivar order_issues: The steps that stand off the place their processors ask for, none for a recipe in its usual
                        order. A required place appears here only for a recipe saved in the free order.
    :ivar missing_steps: The processors every recipe of the stage keeps a step of, which this one goes without, none
                         for a recipe saved in the usual order since the stage asked for them.
    """

    id: RecipeId
    stage: Stage
    kind: RecipeKind
    steps: list[StepSchema]
    profile_id: RecipeProfileId | None
    created_at: datetime
    updated_at: datetime
    order_issues: list[OrderIssueSchema] = Field(default_factory=list)
    missing_steps: list[MissingStepSchema] = Field(default_factory=list)

    @classmethod
    def of(cls, recipe: Recipe, order: RecipeOrder) -> Self:
        """Build the schema of a recipe with the order issues its steps have and the required steps it goes without.

        :param recipe: The recipe.
        :type recipe: Recipe
        :param order: The rules the processors give the order and the steps of a recipe.
        :type order: RecipeOrder
        :returns: The schema.
        :rtype: Self
        """
        return cls.model_validate(recipe).model_copy(
            update={
                'order_issues': [OrderIssueSchema.model_validate(issue) for issue in order.issues(recipe.steps)],
                'missing_steps': [
                    MissingStepSchema.model_validate(step) for step in order.missing(recipe.stage, recipe.steps)
                ],
            }
        )


class StepBody(RequestModel):
    """A step of a recipe or of a preview as the interface sends it.

    :ivar processor_key: Key of the processor.
    :ivar params: Parameters of the step, which the processor checks and fills in.
    :ivar enabled: Whether a run and a preview run the step, on unless the interface switches it off.
    :ivar step_id: Identifier of a step that already exists, which the interface sends back to keep its edits, or
                   omitted for a step that is added, which gets a new one.
    :ivar origin_step_id: The step of a profile the step is made from, which a recipe keeps for a step it stores for
                          the first time, or omitted. A profile keeps no origin of its steps.
    """

    processor_key: ProcessorKeyText
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    step_id: StepId | None = None
    origin_step_id: StepId | None = None

    def to_step(self) -> Step:
        """Return the step as the domain states it.

        :returns: The step, with the identifier it came with or a new one, and its origin.
        :rtype: Step
        """
        step = Step(
            processor_key=self.processor_key,
            params=self.params,
            enabled=self.enabled,
            origin_step_id=self.origin_step_id,
        )
        return step if self.step_id is None else evolve(step, step_id=self.step_id)


class RecipeBody(RequestModel):
    """The steps of a recipe, for a recipe of a book and for a profile alike.

    :ivar steps: Its steps in the order they run, each checked against its processor.
    :ivar order: ``usual`` refuses a step that stands where it cannot work, and steps without a switched-on step every
                 recipe of the stage keeps, with the reason as the detail of a 422, and ``free`` saves them and reports
                 them in the answer. A step off its usual place is saved either way.
    """

    steps: Annotated[list[StepBody], Field(min_length=1, max_length=RECIPE_STEPS_MAX_LENGTH)]
    order: OrderMode = OrderMode.USUAL

    def to_draft(self) -> RecipeDraft:
        """Return the steps and the order as the domain states them.

        :returns: The draft.
        :rtype: RecipeDraft
        """
        return RecipeDraft(steps=[step.to_step() for step in self.steps], order=self.order)


class StepTypeBody(RequestModel):
    """The type a step of a recipe is given in place of the one it has.

    :ivar processor_key: Key of the processor that becomes the type of the step, which must belong to the stage of the
                         recipe.
    :ivar order: ``usual`` refuses a type that would stand where it cannot work at the place of the step in a recipe
                 that holds it, or that would take the place of the step every recipe of the stage keeps, with the
                 reason as the detail of a 422, and ``free`` gives it and reports it in the answer.
    """

    processor_key: ProcessorKeyText
    order: OrderMode = OrderMode.USUAL


class StageRunBody(RequestModel):
    """What a run of a stage is asked to do; the stage is in the address.

    :ivar page_ids: Pages to run it on, or omitted for every page with an image.
    :ivar confirm_unsplit: Confirmation that undoing a page split deletes the right half of a spread, without which a
                           run that would do so leaves that page failed.
    :ivar through_step_id: The last step to run, which the recipe of every page of the run must hold, or omitted to run
                           through the last step that is on. The steps before it come from the cache of versions when
                           their inputs did not change.
    :ivar mode: What the run does with the settings the pages changed for its steps and with the manual edits they
                read: it keeps them, which is the usual run, or takes the edits or the settings away first.
    :ivar confirm_overwrite: Confirmation that a mode that takes work away does so on the pages it affects, without
                             which such a run is refused with 409. A run that keeps the work needs none.
    """

    page_ids: PageIdList | None = None
    confirm_unsplit: bool = False
    through_step_id: StepId | None = None
    mode: RunMode = RunMode.KEEP
    confirm_overwrite: bool = False

    def to_run(self, stage: Stage) -> StageRun:
        """Return the run as the domain states it.

        :param stage: Stage in the address of the request.
        :type stage: Stage
        :returns: The run.
        :rtype: StageRun
        """
        return StageRun(
            stage=stage,
            page_ids=None if self.page_ids is None else tuple(self.page_ids),
            confirm_unsplit=self.confirm_unsplit,
            through_step_id=self.through_step_id,
            mode=self.mode,
            confirm_overwrite=self.confirm_overwrite,
        )


class RunImpactSchema(ResponseModel):
    """How many pages a run would take work from, by its mode.

    :ivar mode: The mode of the run.
    :ivar pages: How many pages the run goes over.
    :ivar own_pages: How many of them have a manual edit or change at least one field on a step the run goes over,
                     which are the pages with work of their own.
    :ivar affected: How many pages lose work to the mode, which is none for a run that keeps the work.
    """

    mode: RunMode
    pages: int
    own_pages: int
    affected: int


class CollectionReportSchema(ResponseModel):
    """What a collection would delete from a book now.

    :ivar versions: How many versions it would delete, with their rows and the log of their marks.
    :ivar size_bytes: How many bytes the files of those versions take, which the collection frees.
    """

    versions: int
    size_bytes: int


class StepPreviewBody(RequestModel):
    """The steps of a form to preview on one page, up to one of them; the stage is in the address.

    :ivar page_id: Page to preview on.
    :ivar steps: The steps as the form has them.
    :ivar step_index: Index of the last step whose result is wanted.
    """

    page_id: PageId
    steps: Annotated[list[StepBody], Field(min_length=1, max_length=RECIPE_STEPS_MAX_LENGTH)]
    step_index: Annotated[int, Field(ge=0)]

    @model_validator(mode='after')
    def _index_names_a_step(self) -> Self:
        """Check that the index lies within the steps.

        :returns: The body unchanged.
        :rtype: Self
        :raises ValueError: If the index is past the last step.
        """
        if self.step_index >= len(self.steps):
            raise ValueError(STEP_INDEX_OUT_OF_RANGE)
        return self

    def to_preview(self, stage: Stage) -> StepPreview:
        """Return the preview as the domain states it.

        :param stage: Stage in the address of the request.
        :type stage: Stage
        :returns: The preview.
        :rtype: StepPreview
        """
        return StepPreview(
            page_id=self.page_id,
            stage=stage,
            steps=tuple(step.to_step() for step in self.steps),
            step_index=self.step_index,
        )


class PageStageSchema(ResponseModel):
    """The current version of a stage of a page and whether it is up to date; the data of a stage event too.

    :ivar page_id: Page the record belongs to.
    :ivar stage: The stage.
    :ivar recipe_id: Recipe the page was processed by, or None.
    :ivar head_version_id: The current version of the stage, or None.
    :ivar state: Whether the current version matches the inputs of the stage.
    :ivar through_step_id: The last step of the recipe the page was run through when that is before the last step that
                           is on, so the page is not ready for the next stage, or None.
    :ivar updated_at: When the record last changed.
    """

    page_id: PageId
    stage: Stage
    recipe_id: RecipeId | None
    head_version_id: PageVersionId | None
    state: StageState
    through_step_id: StepId | None
    updated_at: datetime

    @classmethod
    def of(cls, record: PageStage) -> Self:
        """Build the schema of a stage record.

        :param record: The record.
        :type record: PageStage
        :returns: The schema.
        :rtype: Self
        """
        return cls.model_validate(record)


class HeadChoice(RequestModel):
    """The version to make the current one of a stage.

    :ivar version_id: Identifier of the version, which must be ready and made by a full run of this page and stage.
    """

    version_id: VersionIdentifier


class VersionQuery(Params):
    """The query of the list of versions of a page: the page parameters, and the stage, step, scale and mark to list.

    :ivar page: Number of the page of the list, from one.
    :ivar size: Number of versions in one page of the list.
    :ivar stage: Stage whose versions are listed, or omitted for every stage.
    :ivar step: Step of a recipe of the stage whose versions are listed, which needs the stage, or omitted for every
                step.
    :ivar scale: Whether to list full runs or previews, or omitted for both.
    :ivar mark: List the versions with this mark only, or omitted for every version, marked or not.
    """

    stage: Stage | None = Query(default=None, description='List the versions of this stage only')
    step: StepId | None = Query(default=None, description='List the versions of this step of the stage only')
    scale: VersionScale | None = Query(default=None, description='List full runs or previews only')
    mark: ResultMark | None = Query(default=None, description='List the versions with this mark only')

    def to_filter(self) -> VersionFilter:
        """Return the filter as the domain states it.

        :returns: The stage, the step, the scale and the mark.
        :rtype: VersionFilter
        """
        return VersionFilter(stage=self.stage, step_id=self.step, scale=self.scale, mark=self.mark)


class PointSchema(ResponseModel):
    """A point in the pixels of an image.

    :ivar x: Distance from the left edge.
    :ivar y: Distance from the top edge.
    """

    x: float
    y: float


class QuadSchema(ResponseModel):
    """A quadrilateral in the pixels of an image.

    :ivar top_left: Corner at the top left.
    :ivar top_right: Corner at the top right.
    :ivar bottom_right: Corner at the bottom right.
    :ivar bottom_left: Corner at the bottom left.
    """

    top_left: PointSchema
    top_right: PointSchema
    bottom_right: PointSchema
    bottom_left: PointSchema


class TransformSchema(ResponseModel):
    """How a step moves the coordinates of its input image to its output image.

    :ivar kind: Kind of the transform.
    :ivar quad: Area of the input that becomes the output, for a crop or a perspective correction.
    :ivar angle: Angle of a rotation in degrees, counter-clockwise.
    :ivar mesh_key: Storage key of the mesh a dewarping follows.
    :ivar matrix: The nine numbers of the 3 by 3 matrix from the input to the output, in rows.
    """

    kind: TransformKind
    quad: QuadSchema | None
    angle: float | None
    mesh_key: str | None
    matrix: list[float] | None


class ProcessorRefSchema(ResponseModel):
    """The processor that made a version.

    :ivar key: Key of the processor.
    :ivar version: Version of its algorithm.
    """

    key: str
    version: str


class PageVersionSchema(ResponseModel):
    """The result of one processing step on one page.

    :ivar id: Identifier of the version, the hash of what produced it.
    :ivar page_id: Page the version belongs to.
    :ivar stage: Stage of the step.
    :ivar processor: Processor that ran the step.
    :ivar step_id: Step of a recipe whose run last made the version or found it made, or None for a base version, a
                   preview of a step the book does not keep, and a version made before the versions named their step.
    :ivar input_id: Version the step read, or None for a base version.
    :ivar params: Parameters of the step.
    :ivar transform: Transform of coordinates from the input.
    :ivar data: Data the step found, such as an angle or a confidence.
    :ivar review: Why the step asks for a second look at the page though it finished, or None when it was sure.
    :ivar state: Where the version is in its life cycle.
    :ivar scale: Whether the step ran on the full image or on a preview.
    :ivar edit_hash: Hash of the manual edit the step read, or empty.
    :ivar origin: How the result came about: made by the step, or set by hand through a manual edit.
    :ivar tiles_ready: Whether the tile pyramid is cut, which a client asks for when it is not.
    :ivar error: Why the version failed, or empty.
    :ivar images: Paths of the images of a ready full run that has an image, or None.
    :ivar preview: Path of the preview image of a preview run, or None.
    :ivar text: Path of the file of the text a step of Recognition read, as JSON of lines with their frames and words,
                or None for a version without one.
    :ivar created_at: When the version was created.
    :ivar mark: What the user judged of the result, or None while it is not judged.
    :ivar comment: What the user wrote about the result, or empty.
    """

    id: PageVersionId
    page_id: PageId
    stage: Stage
    processor: ProcessorRefSchema
    step_id: StepId | None
    input_id: PageVersionId | None
    params: dict[str, Any]
    transform: TransformSchema
    data: dict[str, Any]
    review: ReviewReason | None
    state: VersionState
    scale: VersionScale
    edit_hash: str
    origin: VersionOrigin
    tiles_ready: bool
    error: str
    images: ImagePathsSchema | None
    preview: str | None
    text: str | None
    created_at: datetime
    mark: ResultMark | None
    comment: str

    @classmethod
    def of(cls, version: PageVersion, book_id: BookId, request: Request) -> Self:
        """Build the schema of a version, with the paths of its images once they are written.

        :param version: The version.
        :type version: PageVersion
        :param book_id: Book owning the page, whose keys place the files.
        :type book_id: BookId
        :param request: The request, whose application knows the route that serves the images.
        :type request: Request
        :returns: The schema.
        :rtype: Self
        """
        ready = version.renditions is not None and version.renditions.ready
        images = None
        preview = None
        if version.renditions is not None and ready and version.scale is VersionScale.FULL:
            images = ImagePathsSchema.of(
                request,
                book_id,
                lambda rendition: BookKeys.version_rendition(version, rendition),
                full=version.renditions.full,
            )
        elif ready:
            preview = iiif_path(request, book_id, BookKeys.version_rendition(version, Rendition.PREVIEW))

        text = None

        if ready and VersionData.READ_LINES in version.data:
            text = iiif_path(request, book_id, BookKeys.version_rendition(version, Rendition.TEXT))

        return cls(
            id=version.id,
            page_id=version.page_id,
            stage=version.stage,
            processor=ProcessorRefSchema.model_validate(version.processor),
            step_id=version.step_id,
            input_id=version.input_id,
            params=dict(version.params),
            transform=TransformSchema.model_validate(version.transform),
            data=dict(version.data),
            review=version.review,
            state=version.state,
            scale=version.scale,
            edit_hash=version.edit_hash,
            origin=version.origin,
            tiles_ready=version.tiles_ready,
            error=str(version.data.get(VersionData.ERROR, '')),
            images=images,
            preview=preview,
            text=text,
            created_at=version.created_at,
            mark=version.mark,
            comment=version.comment,
        )
