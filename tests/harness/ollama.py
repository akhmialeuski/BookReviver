"""A client of Ollama that answers from memory, for the steps that ask a model of an Ollama server.

A step reaches the server only through ``OllamaModels._client``, so a test gives it this client in its place and nothing
leaves the machine.
"""

from http import HTTPStatus
from types import SimpleNamespace
from typing import TYPE_CHECKING

from ollama import ResponseError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

# The tokens the client counts for every chat, read and written
PROMPT_TOKENS: int = 120
ANSWER_TOKENS: int = 30
# The layers of a pull as Ollama streams them, by digest with the bytes done and in all, and the progress they make:
# the bytes in all grow as the second layer starts, and the bytes done never fall
PULLED_PARTS: tuple[tuple[str, int, int], ...] = (
    ('sha256:model', 1, 2),
    ('sha256:model', 2, 2),
    ('sha256:prompt', 1, 1),
)
PULL_PROGRESS: list[tuple[int, int]] = [(1, 2), (2, 2), (3, 3)]


class MemoryOllama:
    """A client of Ollama that has pulled some models and answers every chat with the same text.

    :ivar pulled: The tags of the models it has.
    :ivar asked: The tags of the models it was asked to chat with.
    :ivar chats: The messages of every chat it answered.
    :ivar schemas: The JSON Schema each chat it answered held the answer to, or None for one of plain text.
    """

    def __init__(
        self, pulled: set[str], *, answer: str = '', answering: bool = True, failing: Exception | None = None
    ) -> None:
        """Keep the models it has.

        :param pulled: The tags of the models it has.
        :type pulled: set[str]
        :param answer: What it answers every chat with.
        :type answer: str
        :param answering: Whether the server answers; one that does not refuses every request.
        :type answering: bool
        :param failing: The error every request raises, or None for a server that works.
        :type failing: Exception | None
        """
        self.pulled = pulled
        self.asked: list[str] = []
        self.chats: list[Sequence[Mapping[str, object]]] = []
        self.schemas: list[Mapping[str, object] | None] = []

        self._answer = answer
        self._answering = answering
        self._failing = failing

    def chat(
        self,
        *,
        model: str,
        messages: Sequence[Mapping[str, object]],
        format: Mapping[str, object] | None,  # ruff: ignore[builtin-argument-shadowing] - the name the client of Ollama takes
        options: Mapping[str, float],
    ) -> SimpleNamespace:
        """Answer a chat with a model it has.

        :param model: Tag of the model.
        :type model: str
        :param messages: The messages, one with the image of a block.
        :type messages: Sequence[Mapping[str, object]]
        :param format: The JSON Schema the answer is held to, or None.
        :type format: Mapping[str, object] | None
        :param options: Options of the run.
        :type options: Mapping[str, float]
        :returns: The answer and the tokens.
        :rtype: SimpleNamespace
        :raises ResponseError: If it has not got the model.
        :raises ConnectionError: If it does not answer.
        """
        del options
        self._check()
        if model not in self.pulled:
            raise ResponseError(model, HTTPStatus.NOT_FOUND)

        self.asked.append(model)
        self.chats.append(messages)
        self.schemas.append(format)

        return SimpleNamespace(
            message=SimpleNamespace(content=self._answer), prompt_eval_count=PROMPT_TOKENS, eval_count=ANSWER_TOKENS
        )

    def list(self) -> SimpleNamespace:
        """List the models it has.

        :returns: The models.
        :rtype: SimpleNamespace
        :raises ConnectionError: If it does not answer.
        """
        self._check()
        return SimpleNamespace(models=[SimpleNamespace(model=tag) for tag in sorted(self.pulled)])

    def pull(self, model: str, *, stream: bool) -> Iterator[SimpleNamespace]:
        """Pull a model of two layers, the first in two parts, as Ollama tells each layer by its digest.

        :param model: Tag of the model.
        :type model: str
        :param stream: Whether the progress is streamed, which it always is here.
        :type stream: bool
        :returns: The progress of each part, then the model is had.
        :rtype: Iterator[SimpleNamespace]
        :raises ConnectionError: If it does not answer.
        """
        assert stream
        self._check()
        yield SimpleNamespace(digest=None, completed=None, total=None)
        for digest, completed, total in PULLED_PARTS:
            yield SimpleNamespace(digest=digest, completed=completed, total=total)
        self.pulled.add(model)

    def _check(self) -> None:
        """Refuse when the server does not answer.

        :raises ConnectionError: If it does not answer.
        :raises Exception: The error the server was made to fail with.
        """
        if not self._answering:
            raise ConnectionError
        if self._failing is not None:
            raise self._failing
