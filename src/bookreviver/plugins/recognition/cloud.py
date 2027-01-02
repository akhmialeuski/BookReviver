"""Read the text of a page with a vision model of a cloud provider, through pydantic-ai.

The model reads the page block by block, as ``vision`` says, and ``CloudModels`` of the kit asks it, with the key of
its provider from the settings of the application.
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
from bookreviver.plugins.recognition.vision import (
    TRANSCRIPTION_PROMPT,
    Transcript,
    VisionParams,
    VisionReader,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.domain.processors import ModelChoice
    from bookreviver.plugins.recognition.reading import ReadingParams

CLOUD_KEY: str = 'recognition.cloud'


class CloudParams(VisionParams):
    """The parameters of a reading by a model of a cloud provider.

    :ivar model: The model that reads the blocks.
    """

    model: Annotated[CloudModel, labelled(CloudModel)] = Field(
        default=CloudModel.GEMINI_FLASH,
        title='Model',
        description='The page is sent to the provider block by block. Needs the key of the provider in the settings.',
    )


class CloudReading(VisionReader, CloudModels):
    """Ask a vision model of a cloud provider for the text of every block of the page."""

    params_model = CloudParams
    spec = ProcessorSpec(
        key=CLOUD_KEY,
        version='2',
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
        block_image = BinaryContent(data=block, media_type=BLOCK_MEDIA_TYPE)
        text, tokens = self.ask_cloud(choice, TRANSCRIPTION_PROMPT, [block_image], str)
        return Transcript(text=text, tokens=tokens)

    @override
    def models(self) -> Sequence[ModelChoice]:
        """List the models a step can choose, ready when the settings hold the key of their provider.

        :returns: One model for each choice of the parameters.
        :rtype: Sequence[ModelChoice]
        """
        return self.cloud_models()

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
