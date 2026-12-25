"""Ask a vision model that an Ollama server runs on this machine what the doubtful lines of a page should read.

The chat carries the JSON Schema of ``ProofAnswer``, which the server holds the model to as it writes, so the answer
reads back as each line by its number.
"""

from typing import TYPE_CHECKING, Annotated, override

from pydantic import Field, ValidationError

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.processors import ProcessorSpec, VersionOutput, WorkerPool
from bookreviver.domain.proofreading import LocalProofModel
from bookreviver.domain.stages import Stage
from bookreviver.plugins.kit.base import labelled
from bookreviver.plugins.kit.ollama import USER_ROLE, OllamaModels
from bookreviver.plugins.proofreading.suggestion import (
    PROOF_PROMPT,
    LineSuggester,
    ProofAnswer,
    Proposal,
    SuggestionParams,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.domain.processors import ModelChoice, ModelProvider
    from bookreviver.domain.provider_keys import ProviderKeys

LOCAL_KEY: str = 'proofreading.local'
# What separates the instruction from the numbered lines in the message to the model
PROMPT_SEPARATOR: str = '\n\n'
OUT_OF_SHAPE: str = 'The model {model} answered in a shape other than the one asked: {error}'


class LocalSuggestionParams(SuggestionParams):
    """The parameters of a step that asks a model of the Ollama server.

    :ivar model: The model that is asked.
    """

    model: Annotated[LocalProofModel, labelled(LocalProofModel)] = Field(
        default=LocalProofModel.QWEN3_VL_8B,
        title='Model',
        description='Runs on this machine through Ollama. Install the model from this panel before the first run.',
    )


class LocalSuggestion(LineSuggester, OllamaModels):
    """Ask a vision model of the Ollama server on this machine what each doubtful line of the page should read."""

    params_model = LocalSuggestionParams
    spec = ProcessorSpec(
        key=LOCAL_KEY,
        version='1',
        title='Corrections by a local model',
        summary='Qwen3-VL, which Ollama runs on this machine, compares the doubtful lines with the page',
        stage=Stage.PROOFREADING,
        outputs=frozenset({VersionOutput.TEXT}),
        parameters=LocalSuggestionParams.model_json_schema(),
        pool=WorkerPool.LLM,
        model_parameter='model',
    )

    @override
    def propose(self, block: bytes, numbered: str, params: SuggestionParams, keys: ProviderKeys) -> Proposal:
        """Ask the model of the step about a block.

        :param block: The part of the page the lines cover, as a PNG image.
        :type block: bytes
        :param numbered: The lines as read, each after its number.
        :type numbered: str
        :param params: Parameters of the step.
        :type params: SuggestionParams
        :param keys: Not read, since the server of the local models needs no key.
        :type keys: ProviderKeys
        :returns: The line the model gives each number, and the tokens the model read and wrote.
        :rtype: Proposal
        :raises ConflictError: If the server does not answer, has not got the model, or the answer is out of shape.
        """
        choice = LocalSuggestionParams.model_validate(params.model_dump()).model
        message = {'role': USER_ROLE, 'content': PROOF_PROMPT + PROMPT_SEPARATOR + numbered, 'images': [block]}
        response = self.ask_local(choice, [message], ProofAnswer.model_json_schema())
        try:
            answer = ProofAnswer.model_validate_json(response.message.content or '')
        except ValidationError as error:
            raise ConflictError(OUT_OF_SHAPE.format(model=choice.label, error=error)) from error
        tokens = (response.prompt_eval_count or 0) + (response.eval_count or 0)
        return Proposal(lines={line.number: line.text for line in answer.lines}, tokens=tokens)

    @override
    def models(self, keyed: frozenset[ModelProvider]) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the server has pulled them.

        :param keyed: Not read, since the server of the local models needs no key.
        :type keyed: frozenset[ModelProvider]
        :returns: One model for each choice of the parameters, every one of them marked when the server does not answer.
        :rtype: Sequence[ModelChoice]
        """
        return self.local_models(LocalProofModel)

    @override
    def install_model(self, name: str, progress: Callable[[int, int], None]) -> None:
        """Have the server pull a model, telling how many of its bytes are done.

        :param name: The tag of the model.
        :type name: str
        :param progress: Called with the bytes done and the bytes in all of the layers the server has started.
        :type progress: Callable[[int, int], None]
        :raises NotFoundError: If no model has that tag.
        :raises ConflictError: If the server does not answer or the pull fails.
        """
        self.pull_model(LocalProofModel, name, progress)
