"""The stages of the digitisation pipeline, and where each page and the whole book stand in them."""

from typing import TYPE_CHECKING

from attrs import evolve, field, frozen

from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from datetime import datetime

    from attrs import Attribute

    from bookreviver.domain.ids import PageId, PageVersionId, RecipeId, StepId


class Stage(LabeledStrEnum):
    """A step of the digitisation pipeline, in the order a book takes unless it puts its image stages in its own.

    The image of a page is read for its regions and its paper is evened before it is made black and white, so Layout
    finds pictures in the tones of the scan, Background removes the shadows the threshold would turn into ink, and
    Cleanup reads the corrected paper and the picture regions of Layout. A book may put these three in another order,
    which :class:`StageOrder` keeps.
    """

    IMPORT = 'import', 'Import'
    PAGE_SPLIT = 'page-split', 'Page split'
    PAGE_ORDER = 'page-order', 'Page order'
    GEOMETRY = 'geometry', 'Geometry'
    LAYOUT = 'layout', 'Layout'
    BACKGROUND = 'background', 'Background'
    CLEANUP = 'cleanup', 'Cleanup'
    RECOGNITION = 'recognition', 'Recognition'
    PROOFREADING = 'proofreading', 'Proofreading'
    TYPESETTING = 'typesetting', 'Typesetting'

    @property
    def manual(self) -> bool:
        """Whether the user does the stage by hand, so it is available whatever plugins are installed."""
        return self in {Stage.IMPORT, Stage.PAGE_ORDER}

    @classmethod
    def movable(cls) -> tuple[Stage, ...]:
        """Give the image stages a book may put in its own order, in the order a book takes by default.

        Geometry stands before them and is not one of them: every later stage reads the straightened page, and none of
        them moves its regions with the page, so a result laid on the page before Geometry would no longer fit it.
        Cleanup can change the size of the page too, when it makes it at another resolution, so its processors refuse
        to stand before the stages whose regions are drawn by hand while they do (``requires_after_stages``).

        :returns: Layout, Background and Cleanup.
        :rtype: tuple[Stage, ...]
        """
        return (cls.LAYOUT, cls.BACKGROUND, cls.CLEANUP)


def _stages_of(stages: list[Stage] | tuple[Stage, ...]) -> tuple[Stage, ...]:
    """Keep the stages an order is given in as a tuple, whatever sequence they were given in.

    attrs reads the signature of a converter when it builds the class, so the annotation names only types that exist
    at runtime.

    :param stages: The stages, in order.
    :type stages: list[Stage] | tuple[Stage, ...]
    :returns: The same stages, in the same order.
    :rtype: tuple[Stage, ...]
    """
    return tuple(stages)


def _holds_the_movable_stages(
    _order: StageOrder, _attribute: Attribute[tuple[Stage, ...]], image: tuple[Stage, ...]
) -> None:
    """Refuse an order that leaves out a movable stage, names one twice or names a stage that cannot move.

    :param _order: The order being built, which the check does not need.
    :type _order: StageOrder
    :param _attribute: The field checked, which the check does not need.
    :type _attribute: Attribute[tuple[Stage, ...]]
    :param image: The movable stages in the order given.
    :type image: tuple[Stage, ...]
    :raises ValueError: If the stages are not the movable stages, each once.
    """
    if sorted(image) != sorted(Stage.movable()) or len(set(image)) != len(image):
        message = (
            f'An order of the image stages names each of {", ".join(Stage.movable())} once, not {", ".join(image)}.'
        )
        raise ValueError(message)


@frozen
class StageOrder:
    """The order a book puts its stages in, which says the stage each stage reads its input from.

    The stages that prepare the pages come first, then Geometry, then the movable image stages in the order of the book,
    then the stages of the text. A stage reads the current version of the nearest earlier stage of the page, so the
    order decides what each image stage works on.

    :ivar image: The movable image stages in the order of the book.
    """

    image: tuple[Stage, ...] = field(factory=Stage.movable, converter=_stages_of, validator=_holds_the_movable_stages)

    @property
    def stages(self) -> tuple[Stage, ...]:
        """Every stage in the order of the book."""
        movable = set(Stage.movable())
        fixed = [stage for stage in Stage if stage not in movable]
        cut = fixed.index(Stage.GEOMETRY) + 1
        return (*fixed[:cut], *self.image, *fixed[cut:])

    def position(self, stage: Stage) -> int:
        """Give the place of a stage in the order of the book, from zero.

        :param stage: The stage.
        :type stage: Stage
        :returns: Its place, by which a stage is earlier or later than another.
        :rtype: int
        """
        return self.stages.index(stage)

    def earlier(self, stage: Stage) -> tuple[Stage, ...]:
        """Give the stages before a stage, the nearest first, which is the order the stage looks for its input in.

        :param stage: The stage.
        :type stage: Stage
        :returns: The stages before it in the order of the book, nearest first.
        :rtype: tuple[Stage, ...]
        """
        return tuple(reversed(self.stages[: self.position(stage)]))


class StageState(LabeledStrEnum):
    """Whether the current version of a stage of a page still matches the inputs the stage would run on."""

    FRESH = 'fresh', 'Up to date'
    STALE = 'stale', 'Out of date'
    FAILED = 'failed', 'Failed'


class StaleReason(LabeledStrEnum):
    """The change that took an accepted stage result out of date."""

    UPSTREAM = 'upstream', 'Earlier result changed'
    RECIPE = 'recipe', 'Recipe changed'
    EDIT = 'edit', 'Page settings or edits changed'
    CLEAR = 'clear', 'History cleared'
    UNDO = 'undo', 'Change undone'
    PROCESSOR = 'processor', 'Processor version changed'
    ORDER = 'order', 'Page order changed'
    STAGES = 'stages', 'Order of the stages changed'
    PAGE = 'page', 'Kind, content or group of the page changed'


class PageStageStatus(LabeledStrEnum):
    """Where one page stands in one stage: the state of its record, or that the stage has not run on it yet."""

    NOT_RUN = 'not-run', 'Not processed'
    FRESH = 'fresh', 'Up to date'
    STALE = 'stale', 'Out of date'
    FAILED = 'failed', 'Failed'

    @classmethod
    def of(cls, state: StageState | None) -> PageStageStatus:
        """Give the status of a page from the state of its record of a stage.

        :param state: State of the record, or None for a page the stage has no record of.
        :type state: StageState | None
        :returns: The status, which is not run for a page without a record.
        :rtype: PageStageStatus
        """
        return cls.NOT_RUN if state is None else cls(state.value)


class FigureState(LabeledStrEnum):
    """Where the shape of one step on one page comes from, which the step bar paints as a dot.

    A page that was never run through the step holds the default shape, which computes nothing. A step that ran leaves
    the shape it found, a manual edit puts the shape the user set and outlives the next run, and a leaf the program drew
    passes the step with no shape at all.
    """

    DEFAULT = 'default', 'Default shape'
    FOUND = 'found', 'Found by the step'
    BY_HAND = 'by-hand', 'Set by hand'
    SKIPPED = 'skipped', 'Skipped: the page is a leaf the program drew'


class StepFlag(LabeledStrEnum):
    """Why a page asks for a look at one step of a stage, which the strip of an open step narrows its pages by.

    A page can carry several. ``SKIPPED`` repeats the state of the shape, so a client filters by the flags alone.
    """

    UNSURE = 'unsure', 'The step was not sure of its result'
    UNUSUAL = 'unusual', 'What the step found differs notably from the rest of the book'
    BY_HAND = 'by-hand', 'Set by hand: a setting of the page or a shape the user drew'
    SKIPPED = 'skipped', 'Skipped: the page is a leaf the program drew'


class StageStatus(LabeledStrEnum):
    """Where a whole stage stands in a book, summed over its pages."""

    DONE = 'done', 'Done'
    ATTENTION = 'attention', 'Needs a look'
    RUNNING = 'running', 'Running'
    WAITING = 'waiting', 'Waiting'
    UNAVAILABLE = 'unavailable', 'Not available yet'


class ReviewReason(LabeledStrEnum):
    """Why a processed page is marked for a second look, though its step finished without an error."""

    LOW_CONFIDENCE = 'low-confidence', 'The step was not sure of its result'
    NOT_APPLIED = 'not-applied', 'The step left the page as it was, because it was not sure'
    UNSURE_GUTTER = 'unsure-gutter', 'The gutter of the spread was not found for certain'
    NARROW_GUTTER = 'narrow-gutter', 'Narrow scan with a gutter in the middle'
    CUT_BY_EDGE = 'cut-by-edge', 'Text may be cut by the edge of the scan'
    TEXT_SIZE = 'size-differs', 'The text of this page differs too much in size'
    FEW_LINES = 'few-lines', 'Too few lines of text were found to tell how the page is bent'
    HIGH_RESIDUAL = 'high-residual', 'The lines of the page are still bent after dewarping'
    LOOSE_LINES = 'loose-lines', 'A set line fills its frame only with wide gaps, so its text may lack words'
    UNCHECKED_LINES = 'unchecked-lines', 'Lines the reading doubts or a model would change wait for a person to check'
    STALE_CORRECTIONS = (
        'stale-corrections',
        'Lines corrected by hand no longer read the same and lost their corrections',
    )


@frozen(kw_only=True)
class WrittenInputs:
    """What a change of a book wrote of the things the stages of its pages read, by which their records are judged.

    :ivar page_ids: The pages of which the change wrote a row a stage reads: the page itself, a version of it, the
                    record of a stage of it or what it keeps for a step.
    :ivar moved_from: The lowest order key among the pages the change added, removed or moved, or None when no page
                      changed its place. Every page from that key on may stand on the other side of the book now.
    :ivar processors_changed: Whether the book was checked against another set of processor versions.
    :ivar book: Whether the change wrote what many pages read: a recipe, a step or a value of a part of the book.
    """

    page_ids: frozenset[PageId] = frozenset()
    moved_from: str | None = None
    book: bool = False
    processors_changed: bool = False

    def reason(self, page_id: PageId, *, command: StaleReason | None) -> StaleReason | None:
        """Give the cause of a record of a page that this change takes out of date.

        A check against other processors is the cause of every record it touches. A page the change did not write but
        which stands at or after the first place that changed is out of date because of the order, whatever the
        operation was. Any other page takes the cause the operation named.

        :param page_id: The page of the record.
        :type page_id: PageId
        :param command: Cause the operation on the book named, or None when it named none.
        :type command: StaleReason | None
        :returns: The cause to store for the record, or None when it is unknown.
        :rtype: StaleReason | None
        """
        if self.processors_changed:
            return StaleReason.PROCESSOR
        if self.moved_from is not None and page_id not in self.page_ids:
            return StaleReason.ORDER
        return command

    @property
    def nothing(self) -> bool:
        """Whether the change wrote nothing a stage reads."""
        return not self.page_ids and self.moved_from is None and not self.book


@frozen
class PageStageKey:
    """The key of the record of a stage of a page, which a repository takes as one value.

    :ivar page_id: Page the stage belongs to.
    :ivar stage: The stage.
    """

    page_id: PageId
    stage: Stage


@frozen(kw_only=True)
class PageStage:
    """The current version of one stage of one page, and whether it still matches the stage's inputs.

    The record keeps the last version of the recipe the page was processed by, so a version knows nothing of whether it
    is current. The record also keeps what its current version was accepted under, ``basis_id``: the identifier the
    inputs of the stage gave when a run made the version or the user chose it. While the inputs give the same
    identifier the record is up to date, and when they give another it is stale and none of its versions is deleted, so
    the interface shows the old result until it is recomputed. Inputs that go back to what they were make the record
    up to date again.

    :ivar page_id: Page the record belongs to.
    :ivar stage: The stage.
    :ivar recipe_id: Recipe the page was processed by, or None when the recipe was deleted or none ran yet.
    :ivar head_version_id: Last version of the recipe's steps, which is the current version of the stage, or None.
    :ivar state: Whether the current version matches the inputs of the stage, kept by the upkeep of the book when a
                 change of the book commits, and by nothing else but the write of a failure.
    :ivar through_step_id: The last step of the recipe the page was run through, when that is before the last step
                           that is on, so the page is not ready for the next stage. None for a page run through every
                           step that is on, and for a record no recipe made. The record names the step, never its
                           place, so a step that moves in the recipe stays the step the page stopped at.
    :ivar stale_reason: Change that made the record stale, or None for a fresh record and when the change is unknown.
    :ivar judged_id: The identifier the inputs of the stage gave when the stale record was last judged, or None for a
                     record that is not stale. A later change whose inputs give the same identifier changed nothing the
                     record reads, so it keeps its cause.
    :ivar basis_id: The identifier the inputs of the stage gave when the current version was accepted, or None for a
                    record whose version was accepted by the change that is still open, and for a record whose inputs
                    cannot be worked out.
    :ivar updated_at: When the record last changed.
    """

    page_id: PageId
    stage: Stage
    recipe_id: RecipeId | None = None
    head_version_id: PageVersionId | None = None
    state: StageState = StageState.FRESH
    through_step_id: StepId | None = None
    basis_id: PageVersionId | None = None
    stale_reason: StaleReason | None = None
    judged_id: PageVersionId | None = None
    updated_at: datetime

    @property
    def key(self) -> PageStageKey:
        """The key the record is stored under."""
        return PageStageKey(self.page_id, self.stage)

    def judged(self, inputs_id: PageVersionId, *, cause: StaleReason | None, at: datetime) -> PageStage:
        """Give the record as the inputs of its stage leave it now, or the record itself when nothing of it changes.

        The record is fresh while its inputs give its basis, and stale with the cause of the change when they give
        another. A record that was stale keeps its cause while its inputs give what they gave when it was last judged,
        since the change then wrote nothing it reads. A second change of another cause leaves it with none, since either
        change may be taken back alone and the cause named would then be false.

        :param inputs_id: The identifier the inputs of the stage give now.
        :type inputs_id: PageVersionId
        :param cause: Cause of the change that is judged, or None when it is unknown.
        :type cause: StaleReason | None
        :param at: When the change is written.
        :type at: datetime
        :returns: The record with its state, its cause and its judged identifier put right.
        :rtype: PageStage
        """
        if inputs_id == self.basis_id:
            state, stale_reason, judged_id = StageState.FRESH, None, None
        elif self.state is not StageState.STALE or cause is self.stale_reason:
            state, stale_reason, judged_id = StageState.STALE, cause, inputs_id
        elif inputs_id == self.judged_id:
            state, stale_reason, judged_id = StageState.STALE, self.stale_reason, inputs_id
        else:
            state, stale_reason, judged_id = StageState.STALE, None, inputs_id

        if (state, stale_reason, judged_id) == (self.state, self.stale_reason, self.judged_id):
            return self
        return evolve(self, state=state, stale_reason=stale_reason, judged_id=judged_id, updated_at=at)
