"""Ask a vision model of a cloud provider through pydantic-ai, which every step that sends a page to one shares.

pydantic-ai asks Google, Anthropic and OpenAI through one interface, checks a structured answer against its model, and
reports the tokens of a run, so a step holds no client of its own. It also builds the model from its name and imports
the client of that provider alone, when the model is first asked, so a process that never asks a cloud model loads
none of them. The client of each provider retries a request the
provider throttles or fails, as many times as the step asks, since the client of Google makes one attempt unless it is
told otherwise. The key of the provider is the one the account that asked for the job saved, which the step finds in
its input, and a step whose provider has none refuses with the place in the settings of the account to fill it in.
"""

from abc import ABC
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from pydantic_ai import Agent
from pydantic_ai.exceptions import AgentRunError, UserError
from pydantic_ai.models import infer_model
from pydantic_ai.providers import infer_provider_class
from pydantic_ai.settings import ModelSettings

from bookreviver.core.plugins import Processor
from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.processors import ModelChoice, ModelState
from bookreviver.domain.recognition import CloudModel
from bookreviver.plugins.kit.models import UNKNOWN_MODEL

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pydantic_ai import UserContent
    from pydantic_ai.models import Model
    from pydantic_ai.providers import Provider

    from bookreviver.domain.processors import ModelProvider
    from bookreviver.domain.provider_keys import ProviderKeys

NO_KEY: str = (
    '{model} needs a key of {provider}. Add the key of {provider} under Provider keys in the settings of your account.'
)
NOT_INSTALLABLE: str = (
    'A model of a cloud provider runs at the provider and is not installed. '
    'Add its key in the settings of your account.'
)
REFUSED: str = 'The model {model} could not answer: {error}'
# How many times the client of the provider sends again a request the provider throttles or fails. Pages are read
# several at a time and block by block, so a run over a book meets the rate limit, and a failed request costs the page
PROVIDER_RETRIES: int = 4


class CloudModels(Processor, ABC):
    """The part of a processor whose step asks a model of a cloud provider, which the parameters of the step choose."""

    @staticmethod
    def cloud_models(keyed: frozenset[ModelProvider]) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the asking account saved the key of their provider.

        :param keyed: The providers the account saved a key for.
        :type keyed: frozenset[ModelProvider]
        :returns: One model for each model of a cloud provider.
        :rtype: Sequence[ModelChoice]
        """
        return [
            ModelChoice(
                name=model.value,
                title=model.label,
                state=ModelState.READY if model.provider in keyed else ModelState.NEEDS_KEY,
            )
            for model in CloudModel
        ]

    def refuse_install(self, name: str) -> None:
        """Refuse to install a model that runs at its provider.

        :param name: Name of the model.
        :type name: str
        :raises NotFoundError: If no model has that name.
        :raises ConflictError: Always for a model that exists, since it needs a key and no installation.
        """
        if name not in set(CloudModel):
            raise NotFoundError(UNKNOWN_MODEL.format(key=self.spec.key, name=name))
        raise ConflictError(NOT_INSTALLABLE)

    def ask_cloud[OutputT](
        self,
        choice: CloudModel,
        keys: ProviderKeys,
        instructions: str,
        content: Sequence[UserContent],
        output_type: type[OutputT],
    ) -> tuple[OutputT, int]:
        """Ask a model of a cloud provider once and wait for its answer.

        :param choice: The model.
        :type choice: CloudModel
        :param keys: The keys of the cloud providers of the account that asked for the job.
        :type keys: ProviderKeys
        :param instructions: What the model is told to do.
        :type instructions: str
        :param content: What the model is given: images and text.
        :type content: Sequence[UserContent]
        :param output_type: The type of the answer, ``str`` for plain text or a Pydantic model for a structured one,
                            which pydantic-ai checks and asks again for when the model answers out of shape.
        :type output_type: type[OutputT]
        :returns: The answer and the tokens the model read and wrote, which its provider bills.
        :rtype: tuple[OutputT, int]
        :raises ConflictError: If the account has no key of the provider, or the provider refuses or fails the request.
        """
        agent = Agent(
            self._model(choice, keys),
            instructions=instructions,
            output_type=output_type,
            model_settings=ModelSettings(max_retries=PROVIDER_RETRIES),
        )
        try:
            result = agent.run_sync(list(content))
        except (AgentRunError, UserError) as error:
            raise ConflictError(REFUSED.format(model=choice.label, error=error)) from error
        return result.output, result.usage.total_tokens

    def _model(self, choice: CloudModel, keys: ProviderKeys) -> Model:
        """Build the model of pydantic-ai with the key of its provider.

        :param choice: The model.
        :type choice: CloudModel
        :param keys: The keys of the cloud providers of the account that asked for the job.
        :type keys: ProviderKeys
        :returns: The model, ready to be asked.
        :rtype: Model
        :raises ConflictError: If the account saved no key of the provider.
        """
        key = keys.key_of(choice.provider)
        if key is None:
            raise ConflictError(NO_KEY.format(model=choice.label, provider=choice.provider.label))

        return infer_model(choice.value, provider_factory=partial(_provider, key))


def _provider(key: str, name: str) -> Provider[Any]:
    """Build the provider pydantic-ai names, with the key the account saved for it.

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
