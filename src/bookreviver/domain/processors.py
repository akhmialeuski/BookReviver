"""What a processor says about itself: what it writes, where it runs and where it stands in a recipe."""

from typing import TYPE_CHECKING

from attrs import field, frozen, validators

from bookreviver.domain.geometry import EditorKind
from bookreviver.domain.labels import LabeledStrEnum
from bookreviver.domain.versions import ProcessorRef

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.ids import PageId, StepId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import RecipeKind
    from bookreviver.domain.stages import Stage, StageOrder
    from bookreviver.domain.step_measures import StepMeasure


class OrderRuleKind(LabeledStrEnum):
    """How firmly a processor asks for its place among the steps of a recipe."""

    USUAL = 'usual', 'Usual place'
    REQUIRED = 'required', 'Required place'


class ProcessorRole(LabeledStrEnum):
    """What the application asks a processor for, apart from being a step a user puts into a recipe.

    The engine never names a plugin. Where it needs one for a job of its own, such as the image of a page that no stage
    has processed yet, it asks the catalogue for the processor of that role, and the base plugins that are always
    installed declare the roles.
    """

    STEP = 'step', 'A step of a recipe'
    SCAN_COPY = 'scan-copy', 'Makes the image of a page that shows a whole scan'
    BLANK_LEAF = 'blank-leaf', 'Draws the image of a blank leaf'
    CONTENT_PROBE = 'content-probe', 'Tells what a page shows, which it records as the content type in its data'

    @classmethod
    def base(cls) -> frozenset[ProcessorRole]:
        """Return the roles the application cannot work without, which the base plugins that are always installed fill.

        A page has no image until the processor of one of them has made its base version, so an application without
        them refuses to start. The probe of the content of a page is not one of them: a catalogue without it tells
        what a page shows by the kind of the page alone.

        :returns: The copy of a whole scan and the blank leaf.
        :rtype: frozenset[ProcessorRole]
        """
        return frozenset({cls.SCAN_COPY, cls.BLANK_LEAF})


class ProcessorScope(LabeledStrEnum):
    """How many outputs a processor makes from its input."""

    PAGE = 'page', 'One output for the page'
    SPLIT = 'split', 'One output for each part of a scan'


class VersionOutput(LabeledStrEnum):
    """What a processing step writes."""

    IMAGE = 'image', 'Page image'
    MASK = 'mask', 'Mask'
    REGIONS = 'regions', 'Regions'
    TEXT = 'text', 'Text'


class ModelProvider(LabeledStrEnum):
    """A service that runs models in the cloud, whose key each account saves for the steps it asks for."""

    GOOGLE = 'google', 'Google Gemini'
    ANTHROPIC = 'anthropic', 'Anthropic Claude'
    OPENAI = 'openai', 'OpenAI'


class ModelState(LabeledStrEnum):
    """Whether a model a step can choose is ready to read with on this machine, and what it lacks when it is not."""

    READY = 'ready', 'Ready'
    MISSING = 'missing', 'Not installed'
    NEEDS_KEY = 'needs-key', 'Needs the key of its provider in the settings of the account'
    NO_SERVER = 'no-server', 'The server that runs local models does not answer'


@frozen(kw_only=True)
class ModelChoice:
    """One model a step can read with, as the processor of the step lists it.

    :ivar name: Value of the parameter of the step that chooses the model.
    :ivar title: Name the interface shows.
    :ivar state: Whether the model is ready on this machine.
    """

    name: str = field(validator=validators.min_len(1))
    title: str = field(validator=validators.min_len(1))
    state: ModelState

    @property
    def installable(self) -> bool:
        """Whether the application can install the model, which it does for a model that is missing only."""
        return self.state is ModelState.MISSING


class WorkerPool(LabeledStrEnum):
    """Class of worker a job needs, which routes it to the right queue."""

    CPU = 'cpu', 'CPU'
    GPU = 'gpu', 'GPU'
    LLM = 'llm', 'Language model'


@frozen(kw_only=True)
class OrderRule:
    """The place a processor asks for among the steps of a recipe, relative to the steps of one other processor.

    :ivar processor_key: Key of the other processor.
    :ivar reason: One sentence for the reader that names both steps and says why the place matters.
    """

    processor_key: str = field(validator=validators.min_len(1))
    reason: str = field(validator=validators.min_len(1))


@frozen(kw_only=True)
class StageRule:
    """A stage whose result a step reads, so the order of the stages of a book puts it before the stage of the step.

    :ivar stage: The stage the step reads the result of.
    :ivar reason: One sentence for the reader that names what the step reads of that stage.
    :ivar when: Values of parameters of the step under which it reads the stage, every one of which must hold, or empty
                for a step that reads it whatever its parameters.
    :ivar unless: Values of parameters of the step under which it does not read the stage, all of which together lift
                  the rule, or empty for none. A field that matters at any value but one names that value here.
    """

    stage: Stage
    reason: str = field(validator=validators.min_len(1))
    when: MetadataMap = field(factory=dict)
    unless: MetadataMap = field(factory=dict)

    def holds(self, params: MetadataMap) -> bool:
        """Tell whether a step with these parameters reads the stage.

        :param params: The parameters of the step with the defaults of its processor filled in.
        :type params: MetadataMap
        :returns: Whether every value of ``when`` is the value of the step and the values of ``unless`` are not all.
        :rtype: bool
        """
        if self.unless and all(params.get(name) == value for name, value in self.unless.items()):
            return False

        return all(params.get(name) == value for name, value in self.when.items())


@frozen(kw_only=True)
class StageOrderIssue:
    """A step of a recipe that reads a stage the order of the book puts after the stage of the step.

    :ivar stage: The stage of the step.
    :ivar processor_key: Key of the processor of the step, which declared the rule.
    :ivar kind: Whether the order is only off the usual one, which a book may keep, or one the step cannot work in.
    :ivar other_stage: The stage the step reads, which comes later.
    :ivar reason: What the step reads of that stage, which the interface shows.
    :ivar kinds: The kinds of page whose recipes have a step that breaks the rule, so the reader knows which to change.
    """

    stage: Stage
    processor_key: str
    kind: OrderRuleKind
    other_stage: Stage
    reason: str
    kinds: tuple[RecipeKind, ...] = ()

    @property
    def text(self) -> str:
        """Name the kinds of page before the reason, as a refusal says it."""
        return f'{", ".join(kind.label for kind in self.kinds)}: {self.reason}' if self.kinds else self.reason


@frozen(kw_only=True)
class OrderedStages:
    """The order a book puts its image stages in, with the steps of its recipes that it puts off their place.

    :ivar order: The order.
    :ivar issues: The rules of the steps that the order breaks.
    """

    order: StageOrder
    issues: tuple[StageOrderIssue, ...] = ()


@frozen(kw_only=True)
class OrderIssue:
    """A step that stands where its processor does not want it, found in the steps of a recipe.

    :ivar step_id: The step that is out of place, which is the one whose processor declared the rule.
    :ivar processor_key: Key of its processor.
    :ivar kind: Whether the place is the usual one, which a user may leave, or a required one.
    :ivar other_step_id: The step the rule compares it with.
    :ivar other_key: Key of the processor of that step.
    :ivar reason: Why the place matters, which the interface shows.
    """

    step_id: StepId
    processor_key: str
    kind: OrderRuleKind
    other_step_id: StepId
    other_key: str
    reason: str


@frozen(kw_only=True)
class MissingStep:
    """A processor every recipe of its stage keeps a step of, which the steps of a recipe go without.

    :ivar processor_key: Key of the processor.
    :ivar reason: Why every recipe keeps its step, which the interface shows.
    """

    processor_key: str
    reason: str


@frozen(kw_only=True)
class ProcessorSpec:
    """What a processor says about itself, which the catalogue lists without running it.

    The spec is a plain value declared on the processor's class, so the API server lists every processor without
    importing what a processor needs to run.

    :ivar key: Key of the processor, ``<stage>.<name>`` or ``split.<name>``, such as ``geometry.deskew``.
    :ivar version: Version of the algorithm, which joins the identifier of the page versions it makes.
    :ivar title: Name the interface shows.
    :ivar summary: One line the catalogue of steps shows under the title, saying what the step does to a page.
    :ivar stage: Stage whose recipe the step may be put into.
    :ivar scope: Whether the step makes one output for the page or one for each part of a scan.
    :ivar role: What the application asks the processor for, apart from being a step of a recipe.
    :ivar unattended: Whether the step decides by itself what to do with a page, so a stage whose recipe starts with
                      it is run on the pages of an import without the user asking.
    :ivar outputs: What the step writes.
    :ivar parameters: JSON Schema of the parameters, from which the interface builds the settings form.
    :ivar editor: Editor of the manual edit the step reads.
    :ivar pool: Class of worker the step runs on.
    :ivar by_page_side: Whether the step reads the side of the book its page lies on, so a page that moves to the other
                        side is made again.
    :ivar after: Processors whose steps this step usually stands after. A step that stands before one of them is
                 marked, and may stay.
    :ivar before: Processors whose steps this step usually stands before, marked the same way.
    :ivar requires_after: Processors whose steps this step must stand after, since it works on what they leave. A step
                          that stands before one of them is refused, unless the recipe is saved in the free order.
    :ivar after_stages: Stages whose results this step usually reads, so the order of the stages of a book puts them
                        before its stage. An order that puts one later is marked, and may stay.
    :ivar requires_after_stages: Stages whose results this step cannot work without, so an order of the stages of a
                                 book that puts one after its stage is refused.
    :ivar required_in_recipe: Why every recipe of the stage keeps a step of this processor switched on, or empty for a
                              step a recipe may go without. A recipe without such a step is refused, unless it is saved
                              in the free order.
    :ivar book_fields: Names of the parameters that the value 0, an empty text or an empty list leaves to the book,
                       which a step whose plugin reads the whole book declares, so the interface offers the measure of
                       the book beside its settings and knows that such a parameter comes back from a run with the value
                       the book gave. Empty for a step that needs one page only.
    :ivar measure: What the step finds on each page that the strip compares with the rest of the book, so a page that
                   departs from it is listed, or None for a step that finds nothing to compare.
    :ivar paper_tools: Whether the regions editor supports paper sampling and correction strokes.
    :ivar reading_order: Whether the step finds the blocks of a page in the order they are read, so the editor of its
                         regions draws them and lets the user change them.
    :ivar model_parameter: Name of the parameter that chooses the model the step reads with among several, which the
                           panel of the step lists with whether each is ready and installs on request, or an empty
                           string for a step that reads with one model of its own or none.
    """

    key: str = field(validator=validators.min_len(1))
    version: str = field(validator=validators.min_len(1))
    title: str = field(validator=validators.min_len(1))
    summary: str = ''
    stage: Stage
    scope: ProcessorScope = ProcessorScope.PAGE
    role: ProcessorRole = ProcessorRole.STEP
    unattended: bool = False
    outputs: frozenset[VersionOutput] = frozenset({VersionOutput.IMAGE})
    parameters: MetadataMap = field(factory=dict)
    editor: EditorKind = EditorKind.NONE
    pool: WorkerPool = WorkerPool.CPU
    by_page_side: bool = False
    after: tuple[OrderRule, ...] = ()
    before: tuple[OrderRule, ...] = ()
    requires_after: tuple[OrderRule, ...] = ()
    after_stages: tuple[StageRule, ...] = ()
    requires_after_stages: tuple[StageRule, ...] = ()
    required_in_recipe: str = ''
    book_fields: tuple[str, ...] = ()
    measure: StepMeasure | None = None
    paper_tools: bool = False
    reading_order: bool = False
    model_parameter: str = ''

    @property
    def ref(self) -> ProcessorRef:
        """The key and the version of the processor, as a page version records them."""
        return ProcessorRef(key=self.key, version=self.version)


@frozen(kw_only=True)
class BookMeasures:
    """What a measure of the book finds for the steps of one plugin in the recipes of a stage.

    :ivar steps: The fields to write over the parameters of each of the steps, in the order the steps were given.
    :ivar pages: The data the step would record on each page by the fields written, by page, which a step that reads
                 the book after it reads over the data of its own version of the page, as a run would hand it on. Empty
                 for a step whose result no later step reads.
    """

    steps: Sequence[MetadataMap]
    pages: Mapping[PageId, MetadataMap] = field(factory=dict)
