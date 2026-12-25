"""Fake processors for the tests of the catalogue and of the processing service, which need no image library."""

import threading
from typing import TYPE_CHECKING, override

from attrs import evolve

from bookreviver.core.plugins import ModelChooser, Processor
from bookreviver.domain.errors import ConflictError, InvalidParametersError, NotFoundError
from bookreviver.domain.geometry import EditorKind
from bookreviver.domain.images import ColorMode
from bookreviver.domain.processors import (
    ModelChoice,
    ModelProvider,
    ModelState,
    OrderRule,
    ProcessorRole,
    ProcessorScope,
    ProcessorSpec,
    VersionOutput,
    WorkerPool,
)
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_measures import StepMeasure
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize_book import NormalizeBook
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import ContentType
    from bookreviver.domain.provider_keys import ProviderKeys
    from bookreviver.ports.processing import StepInput

# The marker a fake processor writes into the data of its output, so a test can tell which step ran
RAN_KEY: str = 'ran'
FAILING_PARAMETER: str = 'fail'
STRENGTH_PARAMETER: str = 'strength'
KNOWN_PARAMETERS: frozenset[str] = frozenset({STRENGTH_PARAMETER, FAILING_PARAMETER})
# How long a held step waits for its release, so a test that forgets to let it go ends and does not hang
HOLD_LIMIT_S: float = 10.0


class FakeProcessor(Processor):
    """A processor of the geometry stage that copies its input and records that it ran.

    It reads the parameter ``strength``, which defaults to 1, and fails with a ``ConflictError`` when ``fail`` is true.
    A test can hold its steps inside the worker thread that runs them, to look at the board while a task is under way.
    """

    spec = ProcessorSpec(
        key='geometry.fake',
        version='1',
        title='Fake',
        stage=Stage.GEOMETRY,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        editor=EditorKind.ROTATION,
        pool=WorkerPool.CPU,
    )

    def __init__(self) -> None:
        """Start with no run counted and no step held.

        :ivar runs: Steps run, by the full run.
        :ivar previews: Steps run by a preview.
        :ivar keys: The keys of the cloud providers each step was given, a run or a preview, in the order they ran.
        :ivar entered: Set by the thread of a step when it begins held, which is how a test tells that it is inside.
        """
        self.runs = 0
        self.previews = 0
        self.keys: list[ProviderKeys] = []
        self.entered = threading.Event()
        self._release: threading.Event | None = None
        self._passing = 0

    def hold(self, *, after: int = 0) -> threading.Event:
        """Make the steps that begin from now on wait inside their thread until the returned event is set.

        :param after: How many steps pass before the first one is held.
        :type after: int
        :returns: The event the steps wait for, which the test sets to let them go.
        :rtype: threading.Event
        """
        self.entered.clear()
        self._passing = after
        self._release = threading.Event()
        return self._release

    def _begin(self) -> None:
        """Let a step pass, or tell that it is held and wait for the release of the test."""
        if self._release is None:
            return
        if self._passing > 0:
            self._passing -= 1
            return
        self.entered.set()
        self._release.wait(HOLD_LIMIT_S)

    @override
    def validate_params(self, raw: MetadataMap) -> MetadataMap:
        """Accept the parameters ``strength`` and ``fail`` and fill in the default strength.

        :param raw: Parameters to check.
        :type raw: MetadataMap
        :returns: The parameters with the default strength.
        :rtype: MetadataMap
        :raises InvalidParametersError: If a parameter is not known.
        """
        if unknown := set(raw) - KNOWN_PARAMETERS:
            err_msg = f'Unknown parameters {sorted(unknown)}.'
            raise InvalidParametersError(err_msg)
        return {STRENGTH_PARAMETER: 1, FAILING_PARAMETER: False, **raw}

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Return the input image unchanged, or fail when the parameters ask for it.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image.
        :rtype: StepResult
        :raises ConflictError: If the parameter ``fail`` is true.
        """
        self._begin()
        self.runs += 1
        self.keys.append(step_input.keys)
        return self._result(step_input)

    @override
    def preview(self, step_input: StepInput) -> StepResult:
        """Return the input image unchanged, counting the preview apart from the runs.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image.
        :rtype: StepResult
        :raises ConflictError: If the parameter ``fail`` is true.
        """
        self._begin()
        self.previews += 1
        self.keys.append(step_input.keys)
        return self._result(step_input)

    @staticmethod
    def _result(step_input: StepInput) -> StepResult:
        """Build the result of a step, or fail when the parameters ask for it.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image.
        :rtype: StepResult
        :raises ConflictError: If the parameter ``fail`` is true.
        """
        if step_input.params[FAILING_PARAMETER]:
            err_msg = 'The fake step was told to fail.'
            raise ConflictError(err_msg)
        image: Path | None = step_input.image
        return StepResult(
            outputs=[
                StepOutput(
                    image=image, color_mode=ColorMode.GRAY, data={RAN_KEY: step_input.params[STRENGTH_PARAMETER]}
                )
            ]
        )


# The key of the processor that finds an angle on each page
MEASURING_KEY: str = 'geometry.measuring'
BOOK_SIZED_KEY: str = 'geometry.normalize'


class MeasuringProcessor(FakeProcessor):
    """A processor that records its strength as the angle it found, so a page that sets another strength departs."""

    spec = evolve(FakeProcessor.spec, key=MEASURING_KEY, title='Measuring', measure=StepMeasure.ANGLE)

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Run the fake step and record the strength as the angle.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image and the angle.
        :rtype: StepResult
        """
        return self._found(super().run(step_input), step_input)

    @override
    def preview(self, step_input: StepInput) -> StepResult:
        """Preview the fake step and record the strength as the angle.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image and the angle.
        :rtype: StepResult
        """
        return self._found(super().preview(step_input), step_input)

    @staticmethod
    def _found(result: StepResult, step_input: StepInput) -> StepResult:
        """Add the angle to the data of the one output of a result.

        :param result: The result of the fake step.
        :type result: StepResult
        :param step_input: What the step read, whose strength is the angle.
        :type step_input: StepInput
        :returns: The result with the angle in the data.
        :rtype: StepResult
        """
        [output] = result.outputs
        found: dict[str, object] = {VersionData.ANGLE.value: float(step_input.params[STRENGTH_PARAMETER])}
        return StepResult(outputs=[evolve(output, data={**output.data, **found})])


class BookSizedProcessor(FakeProcessor):
    """A processor under the key of the normalize step whose half that reads the book is the real one.

    The step itself needs OpenCV, and its half that reads the book does not, so a test of what the book gives a step
    runs with this processor and does no work on images.
    """

    spec = evolve(FakeProcessor.spec, key=BOOK_SIZED_KEY, title='Book sized')
    book_step = NormalizeBook(BOOK_SIZED_KEY)


class GpuProcessor(FakeProcessor):
    """A processor of the recognition stage that needs a GPU worker."""

    spec = ProcessorSpec(
        key='recognition.fake',
        version='1',
        title='Fake recognition',
        stage=Stage.RECOGNITION,
        outputs=frozenset({VersionOutput.TEXT}),
        pool=WorkerPool.GPU,
    )


class MisnamedProcessor(FakeProcessor):
    """A processor whose key differs from the name it is registered under in the tests."""


class CleanupProcessor(FakeProcessor):
    """A processor of the cleanup stage, which the stage after geometry runs."""

    spec = ProcessorSpec(
        key='cleanup.fake',
        version='1',
        title='Fake cleanup',
        stage=Stage.CLEANUP,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
        editor=EditorKind.BRUSH_MASK,
    )


class AutoSplitProcessor(FakeProcessor):
    """A stand-in for ``split.auto``, which a test of the recipes and the queues needs in the catalogue without its work."""

    spec = ProcessorSpec(
        key='split.auto',
        version='1',
        title='Fake automatic split',
        stage=Stage.PAGE_SPLIT,
        scope=ProcessorScope.SPLIT,
        unattended=True,
        outputs=frozenset({VersionOutput.IMAGE}),
        editor=EditorKind.SPLIT,
    )


class FakeContentProbe(Processor):
    """A stand-in for ``pages.content`` that answers what a test tells it to, one answer for each page it reads.

    :ivar answers: What the next pages are found to show, in the order they are read, where None is a page the processor
                   cannot read.
    :ivar reads: How many pages it was asked about.
    """

    spec = ProcessorSpec(
        key='pages.content',
        version='1',
        title='Content type',
        stage=Stage.PAGE_ORDER,
        scope=ProcessorScope.PAGE,
        role=ProcessorRole.CONTENT_PROBE,
        outputs=frozenset(),
    )

    def __init__(self, answers: Sequence[ContentType | None]) -> None:
        """Start with the answers to give.

        :param answers: What the pages are found to show, in the order they are read, or None for a page that cannot be
                        read.
        :type answers: Sequence[ContentType | None]
        """
        self.answers = list(answers)
        self.reads = 0

    @override
    def validate_params(self, raw: MetadataMap) -> MetadataMap:
        """Accept no parameter.

        :param raw: Parameters to check.
        :type raw: MetadataMap
        :returns: The parameters.
        :rtype: MetadataMap
        :raises InvalidParametersError: If any parameter is given.
        """
        if raw:
            err_msg = f'Unknown parameters {sorted(raw)}.'
            raise InvalidParametersError(err_msg)
        return {}

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Give the next answer, or fail for a page that cannot be read.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output without an image, whose data hold the content type.
        :rtype: StepResult
        :raises ConflictError: If the next answer is None.
        """
        self.reads += 1
        answer = self.answers.pop(0)
        if answer is None:
            err_msg = 'The fake probe was told that the page cannot be read.'
            raise ConflictError(err_msg)
        return StepResult(
            outputs=[StepOutput(color_mode=ColorMode.GRAY, data={VersionData.CONTENT_TYPE: answer.value})]
        )


# The processors of the tests of the order of steps: each declares one place relative to the one before it
OPENING_KEY: str = 'geometry.opening'
FIRST_KEY: str = 'geometry.first'
SECOND_KEY: str = 'geometry.second'
THIRD_KEY: str = 'geometry.third'
OPENING_REASON: str = 'Opening sets the page up for First, so it usually comes before First.'
SECOND_REASON: str = 'Second reads what First leaves, so it usually comes after First.'
THIRD_REASON: str = 'Third works on what Second leaves, so it cannot come before Second.'


class OpeningProcessor(FakeProcessor):
    """A processor that usually stands before ``geometry.first``."""

    spec = evolve(
        FakeProcessor.spec,
        key=OPENING_KEY,
        title='Opening',
        before=(OrderRule(processor_key=FIRST_KEY, reason=OPENING_REASON),),
    )


class FirstProcessor(FakeProcessor):
    """A processor that asks for no place."""

    spec = evolve(FakeProcessor.spec, key=FIRST_KEY, title='First')


class SecondProcessor(FakeProcessor):
    """A processor that usually stands after ``geometry.first``."""

    spec = evolve(
        FakeProcessor.spec,
        key=SECOND_KEY,
        title='Second',
        after=(OrderRule(processor_key=FIRST_KEY, reason=SECOND_REASON),),
    )


class ThirdProcessor(FakeProcessor):
    """A processor that must stand after ``geometry.second``."""

    spec = evolve(
        FakeProcessor.spec,
        key=THIRD_KEY,
        title='Third',
        requires_after=(OrderRule(processor_key=SECOND_KEY, reason=THIRD_REASON),),
    )


KEPT_KEY: str = 'geometry.kept'
KEPT_REASON: str = 'Kept sets the page of the book, so every Geometry recipe keeps it switched on.'


class KeptProcessor(FakeProcessor):
    """A processor every recipe of its stage keeps a step of."""

    spec = evolve(FakeProcessor.spec, key=KEPT_KEY, title='Kept', required_in_recipe=KEPT_REASON)


CHOOSING_KEY: str = 'geometry.choosing'
# The parameter of the choosing processor that chooses its model, and the models it reads with
MODEL_PARAMETER: str = 'model'
READY_MODEL: str = 'ready-model'
MISSING_MODEL: str = 'missing-model'
# A model of the choosing processor that runs at a cloud provider, ready once the asking account saved the key of it
KEYED_MODEL: str = 'keyed-model'
KEYED_PROVIDER: ModelProvider = ModelProvider.ANTHROPIC
# How many parts the install of a model reports, each of the same size
INSTALL_PARTS: int = 4
# The size a download tells before it knows it
UNKNOWN_SIZE: int = 0


class ChoosingProcessor(FakeProcessor, ModelChooser):
    """A processor of the geometry stage whose step reads with one of three models, the missing one of which it installs.

    The third model runs at a cloud provider, so it is ready for an account that saved the key of the provider.

    :ivar installed: The models installed through it, in the order asked.
    """

    spec = evolve(FakeProcessor.spec, key=CHOOSING_KEY, title='Choosing', model_parameter=MODEL_PARAMETER)

    def __init__(self) -> None:
        """Start with the ready model only."""
        super().__init__()
        self.installed: list[str] = []

    @override
    def validate_params(self, raw: MetadataMap) -> MetadataMap:
        """Accept the parameter of the model besides those of the fake, the missing model by default.

        :param raw: Parameters to check.
        :type raw: MetadataMap
        :returns: The parameters with their defaults.
        :rtype: MetadataMap
        :raises InvalidParametersError: If a parameter is not known.
        """
        model = raw.get(MODEL_PARAMETER, MISSING_MODEL)
        rest = {name: value for name, value in raw.items() if name != MODEL_PARAMETER}
        return {**super().validate_params(rest), MODEL_PARAMETER: model}

    @override
    def model_of(self, params: MetadataMap) -> str:
        """Name the model the parameters choose.

        :param params: Parameters of the step.
        :type params: MetadataMap
        :returns: The model.
        :rtype: str
        """
        return str(self.validate_params(params)[MODEL_PARAMETER])

    @override
    def models(self, keyed: frozenset[ModelProvider]) -> Sequence[ModelChoice]:
        """List the three models, the missing one ready once installed, and the keyed one ready once its key is saved.

        :param keyed: The providers the asking account saved a key for.
        :type keyed: frozenset[ModelProvider]
        :returns: The models.
        :rtype: Sequence[ModelChoice]
        """
        return [
            *(
                ModelChoice(name=name, title=name, state=ModelState.READY if ready else ModelState.MISSING)
                for name, ready in ((READY_MODEL, True), (MISSING_MODEL, MISSING_MODEL in self.installed))
            ),
            ModelChoice(
                name=KEYED_MODEL,
                title=KEYED_MODEL,
                state=ModelState.READY if KEYED_PROVIDER in keyed else ModelState.NEEDS_KEY,
            ),
        ]

    @override
    def install_model(self, name: str, progress: Callable[[int, int], None]) -> None:
        """Install a model in equal parts, telling them as a download does.

        A download tells nothing in all before it learns the size, and tells the same share again as its bytes come.

        :param name: The model.
        :type name: str
        :param progress: Called with the parts done and the parts in all, which is zero until known.
        :type progress: Callable[[int, int], None]
        :raises NotFoundError: If the processor has no model of that name.
        """
        if name not in {READY_MODEL, MISSING_MODEL}:
            raise NotFoundError(name)
        progress(0, UNKNOWN_SIZE)
        for done in range(1, INSTALL_PARTS + 1):
            progress(done, INSTALL_PARTS)
            progress(done, INSTALL_PARTS)
        self.installed.append(name)
