"""Ask a vision model of a cloud provider what the doubtful lines of a page should read, through pydantic-ai.

pydantic-ai checks the answer against ``ProofAnswer`` and asks the model again when it answers out of shape, so the
step gets each line by its number.
"""

from typing import TYPE_CHECKING, Annotated, override

from pydantic import Field
from pydantic_ai import BinaryContent

from bookreviver.domain.processors import ProcessorSpec, VersionOutput, WorkerPool
from bookreviver.domain.recognition import CloudModel
from bookreviver.domain.stages import Stage
from bookreviver.plugins.kit.base import labelled
from bookreviver.plugins.kit.blocks import BLOCK_MEDIA_TYPE
from bookreviver.plugins.kit.cloud import CloudModels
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

CLOUD_KEY: str = 'proofreading.cloud'


class CloudSuggestionParams(SuggestionParams):
    """The parameters of a step that asks a model of a cloud provider.

    :ivar model: The model that is asked.
    """

    model: Annotated[CloudModel, labelled(CloudModel)] = Field(
        default=CloudModel.GEMINI_FLASH,
        title='Model',
        description='The lines are sent to the provider with the part of the page they cover. Needs the key of the '
        'provider in the settings of the account.',
    )


class CloudSuggestion(LineSuggester, CloudModels):
    """Ask a vision model of a cloud provider what each doubtful line of the page should read."""

    params_model = CloudSuggestionParams
    spec = ProcessorSpec(
        key=CLOUD_KEY,
        version='1',
        title='Corrections by a cloud model',
        summary='Gemini, Claude or GPT compares the doubtful lines with the page and suggests what they should read',
        stage=Stage.PROOFREADING,
        outputs=frozenset({VersionOutput.TEXT}),
        parameters=CloudSuggestionParams.model_json_schema(),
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
        :param keys: The keys of the cloud providers of the account that asked for the job.
        :type keys: ProviderKeys
        :returns: The line the model gives each number, and the tokens of the run.
        :rtype: Proposal
        :raises ConflictError: If the account has no key of the provider, or the provider refuses or fails the request.
        """
        choice = CloudSuggestionParams.model_validate(params.model_dump()).model
        image = BinaryContent(data=block, media_type=BLOCK_MEDIA_TYPE)
        answer, tokens = self.ask_cloud(choice, keys, PROOF_PROMPT, [image, numbered], ProofAnswer)
        return Proposal(lines={line.number: line.text for line in answer.lines}, tokens=tokens)

    @override
    def models(self, keyed: frozenset[ModelProvider]) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the account saved the key of their provider.

        :param keyed: The providers the asking account saved a key for.
        :type keyed: frozenset[ModelProvider]
        :returns: One model for each choice of the parameters.
        :rtype: Sequence[ModelChoice]
        """
        return self.cloud_models(keyed)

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
        del progress
        self.refuse_install(name)
