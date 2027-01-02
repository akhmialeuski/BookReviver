"""Ask a model that an Ollama server runs on this machine, which every step that sends a page to one shares.

Ollama runs a model on the graphics card of the machine, or on its processor, and pulls a model by its tag, which is
how the application installs one when the user asks. The client asks the server for the models it has, pulls one with
its progress, and sends a chat with the images of a page. A chat can carry the JSON Schema of the answer, which the
server holds the model to as it writes.
"""

from abc import ABC
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import httpx
from ollama import Client, RequestError, ResponseError

from bookreviver.core.plugins import Processor
from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.processors import ModelChoice, ModelState
from bookreviver.plugins.kit.models import UNKNOWN_MODEL, configured

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from pydantic.json_schema import JsonSchemaValue

    from bookreviver.domain.labels import LabeledStrEnum

# The same request always gives the same answer
GREEDY: dict[str, float] = {'temperature': 0.0}
# What the chat of Ollama names the message of the person
USER_ROLE: str = 'user'
# How long the server may take to take the connection, to list its models, and to answer one request or one part of a
# pull, which a model on the processor of the machine takes minutes for
CONNECT_SECONDS: float = 5.0
LIST_SECONDS: float = 10.0
ANSWER_SECONDS: float = 900.0
NO_SERVER: str = (
    'The Ollama server at {url} does not answer: {error}. Install Ollama from https://ollama.com and start it, or set '
    'BOOKREVIVER_PROCESSING__LOCAL_MODELS_URL to the address of yours.'
)
NOT_PULLED: str = 'The model {model} is not installed. Install it from the panel of the step and run the page again.'
ASK_FAILED: str = 'The Ollama server could not answer with {model}: {error}'
PULL_FAILED: str = 'The Ollama server could not install {model}: {error}. A newer Ollama may be needed for it.'
# What a request to the server raises when the server cannot be reached, takes too long or drops the connection. The
# client turns a refused connection into the builtin error for a plain request only, never for a stream, and no other
# error of the transport at all
UNREACHABLE: tuple[type[Exception], ...] = (RequestError, ConnectionError, httpx.TransportError)
# What a request for the list of models raises when the server refuses it too, which marks every model the same
UNLISTED: tuple[type[Exception], ...] = (ResponseError, *UNREACHABLE)


class OllamaModels(Processor, ABC):
    """The part of a processor whose step asks a model of the Ollama server the settings name."""

    def local_models(self, choices: type[LabeledStrEnum]) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the server has pulled them.

        :param choices: The models the parameters of the step offer, by the tag Ollama pulls each by.
        :type choices: type[LabeledStrEnum]
        :returns: One model for each choice, every one of them marked when the server does not answer.
        :rtype: Sequence[ModelChoice]
        :raises ConflictError: If the processor was given no settings.
        """
        try:
            pulled = {model.model for model in self._client(LIST_SECONDS).list().models}
        except UNLISTED:
            return [ModelChoice(name=m.value, title=m.label, state=ModelState.NO_SERVER) for m in choices]
        return [
            ModelChoice(
                name=model.value,
                title=model.label,
                state=ModelState.READY if model.value in pulled else ModelState.MISSING,
            )
            for model in choices
        ]

    def pull_model(self, choices: type[LabeledStrEnum], name: str, progress: Callable[[int, int], None]) -> None:
        """Have the server pull a model, telling how many of its bytes are done.

        :param choices: The models the parameters of the step offer.
        :type choices: type[LabeledStrEnum]
        :param name: The tag of the model.
        :type name: str
        :param progress: Called with the bytes done and the bytes in all of the layers the server has started.
        :type progress: Callable[[int, int], None]
        :raises NotFoundError: If no model of the choices has that tag.
        :raises ConflictError: If the server does not answer or the pull fails.
        """
        if name not in {model.value for model in choices}:
            raise NotFoundError(UNKNOWN_MODEL.format(key=self.spec.key, name=name))
        pulled = _Pulled(progress)
        try:
            for step in self._client(ANSWER_SECONDS).pull(name, stream=True):
                pulled.step(step.digest, step.completed, step.total)
        except ResponseError as error:
            raise ConflictError(PULL_FAILED.format(model=choices(name).label, error=error.error)) from error
        except UNREACHABLE as error:
            raise ConflictError(NO_SERVER.format(url=self._url(), error=error)) from error

    def ask_local(
        self,
        model: LabeledStrEnum,
        messages: Sequence[Mapping[str, Any]],
        answer_schema: JsonSchemaValue | None,
    ) -> tuple[str, int]:
        """Send one chat to a model of the server and wait for its answer, which is the same for the same chat.

        :param model: The model, by the tag Ollama pulled it by.
        :type model: LabeledStrEnum
        :param messages: The messages of the chat, with the images of the page.
        :type messages: Sequence[Mapping[str, Any]]
        :param answer_schema: The JSON Schema the answer is held to, or None for plain text.
        :type answer_schema: JsonSchemaValue | None
        :returns: The text of the answer, empty when the model gave none, and the tokens the model read and wrote.
        :rtype: tuple[str, int]
        :raises ConflictError: If the server does not answer, has not got the model or cannot answer with it.
        """
        try:
            response = self._client(ANSWER_SECONDS).chat(
                model=model.value, messages=messages, format=answer_schema, options=GREEDY
            )
        except ResponseError as error:
            if error.status_code == HTTPStatus.NOT_FOUND:
                raise ConflictError(NOT_PULLED.format(model=model.label)) from error
            raise ConflictError(ASK_FAILED.format(model=model.label, error=error.error)) from error
        except UNREACHABLE as error:
            raise ConflictError(NO_SERVER.format(url=self._url(), error=error)) from error

        return response.message.content or '', (response.prompt_eval_count or 0) + (response.eval_count or 0)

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
