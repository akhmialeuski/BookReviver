"""Read the text of a page with an OCR model that an Ollama server runs on this machine.

DeepSeek-OCR and GLM-OCR read the page block by block, as ``vision`` says, each with the prompt it was trained to answer
with the plain text of an image. ``OllamaModels`` of the kit asks the server, lists its models and pulls one.
"""

from typing import TYPE_CHECKING, Annotated, override

from pydantic import Field

from bookreviver.domain.processors import ProcessorSpec, VersionOutput, WorkerPool
from bookreviver.domain.recognition import LocalModel
from bookreviver.domain.stages import Stage
from bookreviver.plugins.kit.base import labelled
from bookreviver.plugins.kit.ollama import USER_ROLE, OllamaModels
from bookreviver.plugins.recognition.vision import Transcript, VisionParams, VisionReader

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.domain.processors import ModelChoice, ModelProvider
    from bookreviver.domain.provider_keys import ProviderKeys
    from bookreviver.plugins.recognition.reading import ReadingParams

LOCAL_KEY: str = 'recognition.local'
# The prompt each model was trained to answer with the plain text of an image, from its model card
PROMPTS: dict[LocalModel, str] = {
    LocalModel.DEEPSEEK_OCR: 'Free OCR.',
    LocalModel.GLM_OCR: 'Text Recognition:',
}


class LocalParams(VisionParams):
    """The parameters of a reading by a model of the Ollama server.

    :ivar model: The model that reads the blocks.
    """

    model: Annotated[LocalModel, labelled(LocalModel)] = Field(
        default=LocalModel.DEEPSEEK_OCR,
        title='Model',
        description='Runs on this machine through Ollama. Install the model from this panel before the first run.',
    )


class LocalReading(VisionReader, OllamaModels):
    """Ask an OCR model of the Ollama server on this machine for the text of every block of the page."""

    params_model = LocalParams
    spec = ProcessorSpec(
        key=LOCAL_KEY,
        version='3',
        title='Local OCR model',
        summary='Read the text with DeepSeek-OCR or GLM-OCR, which Ollama runs on this machine',
        stage=Stage.RECOGNITION,
        outputs=frozenset({VersionOutput.TEXT}),
        parameters=LocalParams.model_json_schema(),
        pool=WorkerPool.LLM,
        model_parameter='model',
    )

    @override
    def transcribe(self, block: bytes, params: ReadingParams, keys: ProviderKeys) -> Transcript:
        """Ask the model of the step for the text of a block.

        :param block: The block as a PNG image.
        :type block: bytes
        :param params: Parameters of the step.
        :type params: ReadingParams
        :param keys: Not read, since the server of the local models needs no key.
        :type keys: ProviderKeys
        :returns: The text and the tokens the model read and wrote.
        :rtype: Transcript
        :raises ConflictError: If the server does not answer, has not got the model or cannot read with it.
        """
        choice = LocalParams.model_validate(params.model_dump()).model
        message = {'role': USER_ROLE, 'content': PROMPTS[choice], 'images': [block]}
        response = self.ask_local(choice, [message], None)
        tokens = (response.prompt_eval_count or 0) + (response.eval_count or 0)
        return Transcript(text=response.message.content or '', tokens=tokens)

    @override
    def models(self, keyed: frozenset[ModelProvider]) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the server has pulled them.

        :param keyed: Not read, since the server of the local models needs no key.
        :type keyed: frozenset[ModelProvider]
        :returns: One model for each choice of the parameters, every one of them marked when the server does not answer.
        :rtype: Sequence[ModelChoice]
        """
        return self.local_models(LocalModel)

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
        self.pull_model(LocalModel, name, progress)
