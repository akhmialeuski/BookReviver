"""Read the text of a page with a vision model of a cloud provider, through pydantic-ai.

pydantic-ai asks Google, Anthropic and OpenAI through one interface and reports the tokens of a run, so the step holds
no client of its own. It also builds the model from its name and imports the client of that provider alone, when the
first block is read, so a process that never reads with a cloud model loads none of them. The client of each provider
retries a request the provider throttles or fails, as many times as the step asks, since the client of Google makes one
attempt unless it is told otherwise. The key of the provider comes from the settings of the application, and a step
whose provider has none refuses with the setting to fill in.
"""

from functools import partial
from typing import TYPE_CHECKING, Annotated, Any, cast, override

from pydantic import Field
from pydantic_ai import Agent, BinaryContent
from pydantic_ai.exceptions import AgentRunError, UserError
from pydantic_ai.models import infer_model
from pydantic_ai.providers import infer_provider_class
from pydantic_ai.settings import ModelSettings

from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.processors import (
    ModelChoice,
    ModelState,
    ProcessorSpec,
    VersionOutput,
    WorkerPool,
)
from bookreviver.domain.recognition import CloudModel
from bookreviver.domain.stages import Stage
from bookreviver.plugins.kit.base import labelled
from bookreviver.plugins.kit.models import configured
from bookreviver.plugins.recognition.reading import UNKNOWN_MODEL
from bookreviver.plugins.recognition.vision import (
    BLOCK_MEDIA_TYPE,
    TRANSCRIPTION_PROMPT,
    Transcript,
    VisionParams,
    VisionReader,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pydantic_ai.models import Model
    from pydantic_ai.providers import Provider

    from bookreviver.plugins.recognition.reading import ReadingParams

CLOUD_KEY: str = 'recognition.cloud'
NO_KEY: str = (
    'Reading with {model} needs a key of {provider}. Set BOOKREVIVER_PROCESSING__PROVIDER_KEYS__{setting} in the .env '
    'file of the server and start it again.'
)
NOT_INSTALLABLE: str = 'A model of a cloud provider runs at the provider and is not installed. Set its key instead.'
REFUSED: str = 'The model {model} could not read the block: {error}'
# How many times the client of the provider sends again a request the provider throttles or fails. Pages are read
# several at a time and block by block, so a run over a book meets the rate limit, and a failed block costs the page
PROVIDER_RETRIES: int = 4


class CloudParams(VisionParams):
    """The parameters of a reading by a model of a cloud provider.

    :ivar model: The model that reads the blocks.
    """

    model: Annotated[CloudModel, labelled(CloudModel)] = Field(
        default=CloudModel.GEMINI_FLASH,
        title='Model',
        description='The page is sent to the provider block by block. Needs the key of the provider in the settings.',
    )


class CloudReading(VisionReader):
    """Ask a vision model of a cloud provider for the text of every block of the page."""

    params_model = CloudParams
    spec = ProcessorSpec(
        key=CLOUD_KEY,
        version='1',
        title='Cloud vision model',
        summary='Read the text with Gemini, Claude or GPT, which the page is sent to block by block',
        stage=Stage.RECOGNITION,
        outputs=frozenset({VersionOutput.TEXT}),
        parameters=CloudParams.model_json_schema(),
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
        :returns: The text and the tokens of the run.
        :rtype: Transcript
        :raises ConflictError: If the provider has no key in the settings, or refuses or fails the request.
        """
        choice = CloudParams.model_validate(params.model_dump()).model
        agent = Agent(
            self._model(choice),
            instructions=TRANSCRIPTION_PROMPT,
            model_settings=ModelSettings(max_retries=PROVIDER_RETRIES),
        )
        try:
            result = agent.run_sync([BinaryContent(data=block, media_type=BLOCK_MEDIA_TYPE)])
        except (AgentRunError, UserError) as error:
            raise ConflictError(REFUSED.format(model=choice.label, error=error)) from error
        return Transcript(text=result.output, tokens=result.usage.total_tokens)

    @override
    def models(self) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the settings hold the key of their provider.

        :returns: One model for each choice of the parameters.
        :rtype: Sequence[ModelChoice]
        """
        keys = configured(self.settings).provider_keys
        return [
            ModelChoice(
                name=model.value,
                title=model.label,
                state=ModelState.READY if keys.get(model.provider) else ModelState.NEEDS_KEY,
            )
            for model in CloudModel
        ]

    @override
    def install_model(self, name: str, progress: Callable[[int, int], None]) -> None:
        """Refuse to install a model that runs at its provider.

        :param name: Name of the model.
        :type name: str
        :param progress: Not called.
        :type progress: Callable[[int, int], None]
        :raises NotFoundError: If no model has that name.
        :raises ConflictError: Always for a model that exists, since it needs a key and no installation.
        """
        if name not in set(CloudModel):
            raise NotFoundError(UNKNOWN_MODEL.format(key=self.spec.key, name=name))
        raise ConflictError(NOT_INSTALLABLE)

    def _model(self, choice: CloudModel) -> Model:
        """Build the model of pydantic-ai with the key of its provider.

        :param choice: The model.
        :type choice: CloudModel
        :returns: The model, ready to be asked.
        :rtype: Model
        :raises ConflictError: If the settings hold no key of the provider.
        """
        key = configured(self.settings).provider_keys.get(choice.provider)
        if not key:
            message = NO_KEY.format(model=choice.label, provider=choice.provider.label, setting=choice.provider.name)
            raise ConflictError(message)

        return infer_model(choice.value, provider_factory=partial(_provider, key))


def _provider(key: str, name: str) -> Provider[Any]:
    """Build the provider pydantic-ai names, with the key of the settings.

    :param key: The key of the provider.
    :type key: str
    :param name: The name of the provider, as the name of the model gives it.
    :type name: str
    :returns: The provider.
    :rtype: Provider[Any]
    """
    # pydantic-ai types the class as a bare provider, while every provider of a cloud model takes its key by this name
    build = cast('Callable[..., Provider[Any]]', infer_provider_class(name))
    return build(api_key=key)
