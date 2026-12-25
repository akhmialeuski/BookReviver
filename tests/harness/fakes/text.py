"""Fake steps of the stages of the text: one that reads a text a test gives, and one that records the text it is given."""

import json
from typing import TYPE_CHECKING, ClassVar, override

from attrs import evolve

from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.text import PageText
from bookreviver.ports.processing import StepResult
from tests.harness.fakes.processors import FakeProcessor

if TYPE_CHECKING:
    from bookreviver.ports.processing import StepInput

TEXT_FILE: str = 'text.json'


class FakeReader(FakeProcessor):
    """A step of Recognition that reads the same text on every page and keeps the image it read.

    :cvar read: The text it reads, which a test sets.
    """

    read: ClassVar[PageText] = PageText()

    spec = ProcessorSpec(
        key='recognition.fake',
        version='1',
        title='Fake reading',
        stage=Stage.RECOGNITION,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE, VersionOutput.TEXT}),
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Write the line as the text of the page.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image and the text.
        :rtype: StepResult
        """
        text = step_input.workdir / TEXT_FILE
        text.write_text(json.dumps(self.read.to_data(), ensure_ascii=False), encoding='utf-8')
        return StepResult(outputs=[evolve(output, text=text) for output in self._result(step_input).outputs])


class FakeSetter(FakeProcessor):
    """A step of Typesetting that records the text it was given and keeps the image it read.

    :cvar given: The text each run was given, None for a run given none.
    """

    given: ClassVar[list[PageText | None]] = []
    spec = ProcessorSpec(
        key='typesetting.fake',
        version='1',
        title='Fake setting',
        stage=Stage.TYPESETTING,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Record the text the step was given.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image.
        :rtype: StepResult
        """
        text = step_input.text
        self.given.append(None if text is None else PageText.from_data(json.loads(text.read_text(encoding='utf-8'))))
        return self._result(step_input)
