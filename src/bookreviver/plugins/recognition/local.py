"""Read the text of a page with an OCR model that an Ollama server runs on this machine.

Ollama runs DeepSeek-OCR and GLM-OCR on the graphics card of the machine, or on its processor, and pulls a model by its
tag, which is how the application installs one when the user asks. The Ollama client asks the server for the models it
has, pulls one with its progress, and sends a block of the page with the prompt each model was trained to answer.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING, Annotated, override

import httpx
from ollama import Client, RequestError, ResponseError
from pydantic import Field

from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.processors import ModelChoice, ModelState, ProcessorSpec, VersionOutput, WorkerPool
from bookreviver.domain.recognition import LocalModel
from bookreviver.domain.stages import Stage
from bookreviver.plugins.kit.base import labelled
from bookreviver.plugins.kit.models import configured
from bookreviver.plugins.recognition.reading import UNKNOWN_MODEL
from bookreviver.plugins.recognition.vision import Transcript, VisionParams, VisionReader

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.plugins.recognition.reading import ReadingParams

LOCAL_KEY: str = 'recognition.local'
# The prompt each model was trained to answer with the plain text of an image, from its model card
PROMPTS: dict[LocalModel, str] = {
    LocalModel.DEEPSEEK_OCR: 'Free OCR.',
    LocalModel.GLM_OCR: 'Text Recognition:',
}
# The same block always gives the same text
GREEDY: dict[str, float] = {'temperature': 0.0}
# What the chat of Ollama names the message of the person
USER_ROLE: str = 'user'
# How long the server may take to take the connection, to list its models, and to answer about one block or one part
# of a pull, which a model on the processor of the machine takes minutes for
CONNECT_SECONDS: float = 5.0
LIST_SECONDS: float = 10.0
ANSWER_SECONDS: float = 900.0
NO_SERVER: str = (
    'The Ollama server at {url} does not answer: {error}. Install Ollama from https://ollama.com and start it, or set '
    'BOOKREVIVER_PROCESSING__LOCAL_MODELS_URL to the address of yours.'
)
NOT_PULLED: str = 'The model {model} is not installed. Install it from the panel of the step and run the page again.'
READ_FAILED: str = 'The Ollama server could not read the page with {model}: {error}'
PULL_FAILED: str = 'The Ollama server could not install {model}: {error}. A newer Ollama may be needed for it.'
# What a request to the server raises when the server cannot be reached, takes too long or drops the connection. The
# client turns a refused connection into the builtin error for a plain request only, never for a stream, and no other
# error of the transport at all
UNREACHABLE: tuple[type[Exception], ...] = (RequestError, ConnectionError, httpx.TransportError)
# What a request for the list of models raises when the server refuses it too, which marks every model the same
UNLISTED: tuple[type[Exception], ...] = (ResponseError, *UNREACHABLE)


class LocalParams(VisionParams):
    """The parameters of a reading by a model of the Ollama server.

    :ivar model: The model that reads the blocks.
    """

    model: Annotated[LocalModel, labelled(LocalModel)] = Field(
        default=LocalModel.DEEPSEEK_OCR,
        title='Model',
        description='Runs on this machine through Ollama. Install the model from this panel before the first run.',
    )


class LocalReading(VisionReader):
    """Ask an OCR model of the Ollama server on this machine for the text of every block of the page."""

    params_model = LocalParams
    spec = ProcessorSpec(
        key=LOCAL_KEY,
        version='1',
        title='Local OCR model',
        summary='Read the text with DeepSeek-OCR or GLM-OCR, which Ollama runs on this machine',
        stage=Stage.RECOGNITION,
        outputs=frozenset({VersionOutput.TEXT}),
        parameters=LocalParams.model_json_schema(),
        pool=WorkerPool.LLM,
        model_parameter='model',
    )

    @override
    def transcribe(self, block: bytes, params: ReadingParams) -> Transcript:
        """Ask the model of the step for the text of a block.

        :param block: The block as a PNG image.
        :type block: bytes
        :param params: Parameters of the step.
        :type params: ReadingParams
        :returns: The text and the tokens the model read and wrote.
        :rtype: Transcript
        :raises ConflictError: If the server does not answer, has not got the model or cannot read with it.
        """
        choice = LocalParams.model_validate(params.model_dump()).model
        message = {'role': USER_ROLE, 'content': PROMPTS[choice], 'images': [block]}
        try:
            response = self._client(ANSWER_SECONDS).chat(model=choice.value, messages=[message], options=GREEDY)
        except ResponseError as error:
            if error.status_code == HTTPStatus.NOT_FOUND:
                raise ConflictError(NOT_PULLED.format(model=choice.label)) from error
            raise ConflictError(READ_FAILED.format(model=choice.label, error=error.error)) from error
        except UNREACHABLE as error:
            raise ConflictError(NO_SERVER.format(url=self._url(), error=error)) from error
        tokens = (response.prompt_eval_count or 0) + (response.eval_count or 0)
        return Transcript(text=response.message.content or '', tokens=tokens)

    @override
    def models(self) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the server has pulled them.

        :returns: One model for each choice of the parameters, every one of them marked when the server does not answer.
        :rtype: Sequence[ModelChoice]
        """
        try:
            pulled = {model.model for model in self._client(LIST_SECONDS).list().models}
        except UNLISTED:
            return [ModelChoice(name=m.value, title=m.label, state=ModelState.NO_SERVER) for m in LocalModel]
        return [
            ModelChoice(
                name=model.value,
                title=model.label,
                state=ModelState.READY if model.value in pulled else ModelState.MISSING,
            )
            for model in LocalModel
        ]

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
        if name not in set(LocalModel):
            raise NotFoundError(UNKNOWN_MODEL.format(key=self.spec.key, name=name))
        pulled = _Pulled(progress)
        try:
            for step in self._client(ANSWER_SECONDS).pull(name, stream=True):
                pulled.step(step.digest, step.completed, step.total)
        except ResponseError as error:
            raise ConflictError(PULL_FAILED.format(model=LocalModel(name).label, error=error.error)) from error
        except UNREACHABLE as error:
            raise ConflictError(NO_SERVER.format(url=self._url(), error=error)) from error

    def _url(self) -> str:
        """Give the address of the Ollama server the settings name.

        :returns: The address.
        :rtype: str
        :raises ConflictError: If the processor was given no settings.
        """
        return configured(self.settings).local_models_url

    def _client(self, seconds: float) -> Client:
        """Open a client of the Ollama server the settings name.

        :param seconds: How long the server may take to answer a request.
        :type seconds: float
        :returns: The client.
        :rtype: Client
        :raises ConflictError: If the processor was given no settings.
        """
        return Client(host=self._url(), timeout=httpx.Timeout(seconds, connect=CONNECT_SECONDS))


class _Pulled:
    """The bytes of a pull done over the bytes of all its layers, which Ollama tells one layer at a time.

    Ollama names each layer by its digest and tells its size once it starts it, so the bytes in all grow as the pull
    reaches the next layer. The model itself is the first and largest layer, and the small layers after it move the
    share done back by little.
    """

    def __init__(self, progress: Callable[[int, int], None]) -> None:
        """Start a pull with no layer known.

        :param progress: Called with the bytes done and the bytes in all of the layers known so far.
        :type progress: Callable[[int, int], None]
        """
        self._progress = progress
        self._layers: dict[str, tuple[int, int]] = {}

    def step(self, digest: str | None, completed: int | None, total: int | None) -> None:
        """Take one answer of the stream of the pull.

        :param digest: The layer the answer tells of, or None for an answer about the whole pull.
        :type digest: str | None
        :param completed: Bytes of the layer done, or None before the first.
        :type completed: int | None
        :param total: Bytes of the layer in all, or None when the answer tells of no layer.
        :type total: int | None
        """
        if digest is None or not total:
            return
        self._layers[digest] = (completed or 0, total)
        self._progress(sum(done for done, _ in self._layers.values()), sum(size for _, size in self._layers.values()))
