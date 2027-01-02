"""The contract of a plugin, which is one step of a recipe, and the catalogue that holds the plugins.

A plugin is a step, such as deskewing a page. The built-in ones live in ``plugins/`` and are registered through the
entry point group ``bookreviver.processors`` that an external package also uses, so the application cannot tell them
apart. A plugin has two halves, because the heavy work runs in another process, which a book with its database cannot
be handed to.

``Processor`` is the half that computes. It is synchronous, reads the local paths of its ``StepInput`` and writes
files, and the step executor runs it where the application chooses, in a thread or in a pool of processes. It writes
its image without loss, in a PNG, or leaves an image the service may read as it is, such as the file the page was
already stored in. The format a version stores is chosen later by the service from the book's image policy, so a
processor knows nothing of that setting. It never deletes a file it was not given, and the work directory it writes
into is removed after its files are stored.

``BookStep`` is the half that reads the book. It runs in the process of the application, inside a transaction of the
book, and is given the ``BookContent`` of that transaction: the pages of the book and their versions. A step whose
result on one page depends on the other pages, such as the one that brings every page to one size, declares it, and
the engine asks it what the book gives before it runs the step on a page. A step that needs one page only has none.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar

from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.processors import ProcessorRole

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence

    from bookreviver.core.content import BookContent
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.processors import BookMeasures, ModelChoice, ModelProvider, ProcessorSpec
    from bookreviver.domain.recipes import ProfileFileVersion, Step
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.processing import ProcessorSettings, StepInput, StepResult


class BookStep(ABC):
    """The half of a plugin that reads the whole book, in the process of the application.

    Some parameters of such a step may be left to the book, which is to say that the step takes them from what it
    found on the other pages. The engine lays what ``from_book`` returns over the parameters of the step before the
    step runs on a page, so the version records the parameters it ran with. Every method is synchronous and only reads,
    through the content of the transaction its caller runs in.
    """

    # Numeric dimensions whose automatic values must accommodate every recipe of this processor.
    shared_extents: ClassVar[tuple[str, ...]] = ()

    def common_inputs(self, _steps: Sequence[MetadataMap], /) -> MetadataMap:
        """Resolve constraints required before measuring dependent quantities.

        :param _steps: Active recipes for this processor, including fully specified steps.
        :type _steps: Sequence[MetadataMap]
        :returns: Shared input settings, empty for independent recipes.
        :rtype: MetadataMap
        """
        return {}

    @abstractmethod
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Tell whether the parameters leave a field to the book, so the result of a page depends on the other pages.

        :param params: Parameters of the step, as a recipe stores them or with the defaults filled in.
        :type params: MetadataMap
        :returns: Whether a field is left to the book.
        :rtype: bool
        """

    @abstractmethod
    def from_book(
        self, content: BookContent, stage: Stage, params: MetadataMap, fresh: Mapping[PageId, PageVersion]
    ) -> MetadataMap:
        """Work out the fields the parameters leave to the book, from what the step made on the pages of the book.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the step.
        :type stage: Stage
        :param params: Parameters of the step with the defaults filled in.
        :type params: MetadataMap
        :param fresh: The versions of the step that a run has just made, by page, which stand in place of those the
                      pages hold as current.
        :type fresh: Mapping[PageId, PageVersion]
        :returns: The fields to lay over the parameters, none when nothing is left to the book or no page has a result.
        :rtype: MetadataMap
        """

    def for_run(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        fresh: Mapping[PageId, PageVersion],
        _participating: Collection[PageId],
        /,
    ) -> Sequence[MetadataMap]:
        """Resolve the automatic fields of all recipes in one read transaction.

        :param content: Book snapshot shared by all participating page kinds.
        :type content: BookContent
        :param stage: Stage being rendered.
        :type stage: Stage
        :param steps: Validated settings with shared measurement inputs.
        :type steps: Sequence[MetadataMap]
        :param fresh: Successful measurements from this run.
        :type fresh: Mapping[PageId, PageVersion]
        :param _participating: Pages scheduled for this processor, including fully configured recipes.
        :type _participating: Collection[PageId]
        :returns: Overrides in recipe order.
        :rtype: Sequence[MetadataMap]
        """
        return [self.from_book(content, stage, params, fresh) for params in steps]

    @abstractmethod
    def measured(
        self,
        content: BookContent,
        stage: Stage,
        steps: Sequence[MetadataMap],
        given: Mapping[PageId, MetadataMap],
    ) -> BookMeasures:
        """Work out what a measure of the book writes into the steps of the plugin in the recipes of a stage.

        The steps that read the book are measured in the order the recipes run them, so a step that reads what an
        earlier one made is given what the measure of the earlier one changes on each page, and measures the pages as
        a run after the measure would place them.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param stage: Stage of the steps.
        :type stage: Stage
        :param steps: Parameters of the step of the plugin in each recipe of the stage that has one.
        :type steps: Sequence[MetadataMap]
        :param given: What the measures of the steps before it give each page, by page, to read over the data of the
                      version of the page the step made, empty when no earlier step changes a page.
        :type given: Mapping[PageId, MetadataMap]
        :returns: The fields to write over the parameters of each of the steps, in the same order, and what the step
                  would record on each page by them.
        :rtype: BookMeasures
        :raises ConflictError: If the step has no result on any page yet, so there is nothing to measure.
        """

    @abstractmethod
    def page_size(self, params: MetadataMap) -> tuple[int, int] | None:
        """Tell the size the step brings every page to with these parameters.

        :param params: Parameters of the step as a recipe stores them.
        :type params: MetadataMap
        :returns: The width and the height in pixels, or None while the parameters leave the size to the book.
        :rtype: tuple[int, int] | None
        """


class Processor(ABC):
    """One step of a recipe, registered as a plugin.

    :ivar spec: What the processor says about itself, declared on its class so the catalogue lists it without running
                it.
    :ivar settings: What the application told the processor about the machine, or None while it has told nothing.
    :ivar book_step: The half of the plugin that reads the whole book, or None for a step that needs one page only.
    """

    spec: ClassVar[ProcessorSpec]
    settings: ProcessorSettings | None = None
    book_step: ClassVar[BookStep | None] = None

    def configure(self, settings: ProcessorSettings) -> None:
        """Take the settings of the application, which the catalogue gives every processor it loads.

        A processor that needs something of them reads ``settings`` or overrides this to prepare it.

        :param settings: What the application tells the processor about the machine.
        :type settings: ProcessorSettings
        """
        self.settings = settings

    @abstractmethod
    def validate_params(self, raw: MetadataMap) -> MetadataMap:
        """Check the parameters of a step against the schema of the processor and fill in the defaults.

        :param raw: Parameters as a recipe or a form gives them, possibly missing the ones with defaults.
        :type raw: MetadataMap
        :returns: The parameters with every default filled in, which are what the identifier of a version hashes.
        :rtype: MetadataMap
        :raises InvalidParametersError: If a parameter is missing, unknown or out of its range.
        """

    @abstractmethod
    def run(self, step_input: StepInput) -> StepResult:
        """Run the step on the full image.

        :param step_input: What the step reads, with the directory it writes into.
        :type step_input: StepInput
        :returns: The outputs of the step.
        :rtype: StepResult
        :raises DomainError: If the step cannot run on this input, which fails its version with the message.
        """

    def steps_of_file(self, steps: Sequence[Step], _version: ProfileFileVersion, /) -> Sequence[Step]:
        """Read the steps of a profile file of an earlier format as the current format states them.

        A processor whose parameters moved to another step in a later format moves them where they belong now, adding
        the step when the file has none. The steps of a file pass through every processor in turn.

        :param steps: The steps of the file, in their order.
        :type steps: Sequence[Step]
        :param _version: Version of the format the file was written in.
        :type _version: ProfileFileVersion
        :returns: The steps as the current format states them, which by default are the steps as they came.
        :rtype: Sequence[Step]
        """
        return steps

    def preview(self, step_input: StepInput) -> StepResult:
        """Run the step on the downscaled image of a preview, which a processor may do faster than a full run.

        :param step_input: What the step reads, whose image is the preview of the input version.
        :type step_input: StepInput
        :returns: The outputs of the step, which by default are those of a full run.
        :rtype: StepResult
        :raises DomainError: If the step cannot run on this input.
        """
        return self.run(step_input)


class ModelUser(ABC):
    """The part of a processor that runs neural models, which it downloads into the models directory of its settings.

    A processor downloads a missing file the first time it needs it. The command ``bookreviver-models`` asks every
    processor of this kind for all of its files at once, so that a machine fetches them once and the steps then run
    without the network.
    """

    @abstractmethod
    def install_models(self) -> None:
        """Download every model file the processor can need that is not there yet.

        :raises ConflictError: If the processor was given no settings, or a file cannot be downloaded or is not the one
            that is expected.
        """


class ModelChooser(ABC):
    """The part of a processor whose step reads with a model the user chooses among several, one at a time.

    A model of such a step is large, needs a key of a provider the account saves, or runs on a server of its own, so the
    processor does not fetch them all for ``bookreviver-models``: it lists them with whether each is ready, and installs
    the one a step chose when the user asks for it. The methods may block on the disk or the network, so the caller runs
    them off the event loop.
    """

    @abstractmethod
    def model_of(self, params: MetadataMap) -> str:
        """Name the model a step reads with.

        :param params: Parameters of the step, as a recipe stores them.
        :type params: MetadataMap
        :returns: The name of the model, the default one when the parameters name none.
        :rtype: str
        :raises InvalidParametersError: If the parameters are not valid for the processor.
        """

    @abstractmethod
    def models(self, keyed: frozenset[ModelProvider]) -> Sequence[ModelChoice]:
        """List every model a step can choose, with whether each is ready on this machine for the asking account.

        :param keyed: The providers the asking account saved a key for, which make a model of a cloud provider ready.
        :type keyed: frozenset[ModelProvider]
        :returns: The models, in the order the parameters of the step offer them.
        :rtype: Sequence[ModelChoice]
        """

    @abstractmethod
    def install_model(self, name: str, progress: Callable[[int, int], None]) -> None:
        """Install one model, telling how much of it is done as it goes.

        :param name: Name of the model.
        :type name: str
        :param progress: Called with the bytes done and the bytes in all, the latter zero while unknown.
        :type progress: Callable[[int, int], None]
        :raises NotFoundError: If the processor has no model of that name.
        :raises ConflictError: If the model cannot be installed, such as one of a provider in the cloud, or the download
            fails.
        """


class ProcessorCatalog:
    """The processors the application can run, found by their key.

    The catalogue only holds the processors it is given. Where they come from is the business of ``app``, which loads
    them from the entry points of their packages.
    """

    def __init__(self, processors: Iterable[Processor]) -> None:
        """Offer the given processors under the keys of their specs.

        :param processors: The processors, each with a key of its own.
        :type processors: Iterable[Processor]
        :raises ValueError: If two processors have the same key, naming the classes of both.
        """
        self._processors: dict[str, Processor] = {}
        for processor in processors:
            key = processor.spec.key
            if (held := self._processors.get(key)) is not None:
                err_msg = f'Two processors have the key {key}: {type(held)} and {type(processor)}.'
                raise ValueError(err_msg)

            self._processors[key] = processor

    def get(self, key: str) -> Processor:
        """Return the processor with this key.

        :param key: Key of the processor, such as ``geometry.deskew``.
        :type key: str
        :returns: The processor.
        :rtype: Processor
        :raises NotFoundError: If no processor has this key.
        """
        if (processor := self._processors.get(key)) is None:
            raise NotFoundError(key)
        return processor

    def specs(self) -> Sequence[ProcessorSpec]:
        """List what every processor says about itself, by key.

        :returns: The specs of all the processors of the catalogue.
        :rtype: Sequence[ProcessorSpec]
        """
        return [self._processors[key].spec for key in sorted(self._processors)]

    def of_role(self, role: ProcessorRole) -> ProcessorSpec:
        """Find the processor the application asks for a job of its own, by the role its spec declares.

        :param role: What the application asks the processor for.
        :type role: ProcessorRole
        :returns: The spec of the first processor of that role, by key.
        :rtype: ProcessorSpec
        :raises NotFoundError: If no processor of the catalogue has the role.
        """
        for spec in self.specs():
            if spec.role is role:
                return spec
        raise NotFoundError(role)

    def missing_base_roles(self) -> list[ProcessorRole]:
        """List the roles of the base plugins that no processor of the catalogue fills.

        :returns: The missing roles, none for a catalogue the application can work with.
        :rtype: list[ProcessorRole]
        """
        filled = {spec.role for spec in self.specs()}
        return sorted(ProcessorRole.base() - filled)
