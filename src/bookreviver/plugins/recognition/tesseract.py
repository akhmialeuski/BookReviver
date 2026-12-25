"""Read the text of a page with Tesseract on this machine, which needs no network once its trained data is there."""

from typing import TYPE_CHECKING, override

from pydantic import Field

from bookreviver.domain.processors import ProcessorSpec, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.text import FULL_CONFIDENCE, NO_CONFIDENCE
from bookreviver.plugins.recognition.reading import (
    Reading,
    ReadingParams,
    TextReader,
    install_language,
    trained_models,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from PIL import Image

    from bookreviver.domain.processors import ModelChoice
    from bookreviver.plugins.recognition.seen import SeenLine

TESSERACT_KEY: str = 'recognition.tesseract'
# On the validation words of iskra_ocr, `orus` gives less than 0.75 to 84 percent of the words it misreads and to 23
# percent of those it reads right, and less than 0.5 to 67 and 10 percent
TESSERACT_DOUBTFUL: float = 0.75
TESSERACT_WRONG: float = 0.5


class TesseractParams(ReadingParams):
    """The parameters of a reading by Tesseract, whose limits of doubt fit the confidence Tesseract gives a word.

    :ivar doubtful_below: Confidence of Tesseract below which a word is underlined as doubtful.
    :ivar wrong_below: Confidence of Tesseract below which a word is underlined as likely wrong.
    """

    doubtful_below: float = Field(
        default=TESSERACT_DOUBTFUL,
        ge=NO_CONFIDENCE,
        le=FULL_CONFIDENCE,
        title='Doubtful below',
        description='A word Tesseract is less sure of is underlined in amber.',
    )
    wrong_below: float = Field(
        default=TESSERACT_WRONG,
        ge=NO_CONFIDENCE,
        le=FULL_CONFIDENCE,
        title='Likely wrong below',
        description='A word Tesseract is less sure of is underlined in red.',
    )


class TesseractReading(TextReader):
    """Read every line with the trained data of the language of the pages, keeping how sure Tesseract is of a word."""

    params_model = TesseractParams
    spec = ProcessorSpec(
        key=TESSERACT_KEY,
        version='1',
        title='Tesseract',
        summary='Read the text on this machine, with the trained data of the Russian spelling before 1918',
        stage=Stage.RECOGNITION,
        outputs=frozenset({VersionOutput.TEXT}),
        parameters=TesseractParams.model_json_schema(),
        model_choice=True,
    )

    @override
    def chosen(self, params: ReadingParams) -> str:
        """Name the trained data the parameters choose, which is the model of the step.

        :param params: Parameters of the step.
        :type params: ReadingParams
        :returns: The value of the language of the pages.
        :rtype: str
        """
        return params.language.value

    @override
    def read(self, page: Image.Image, seen: Sequence[SeenLine], params: ReadingParams) -> Reading:
        """Keep the words Tesseract read.

        :param page: The page, which Tesseract has read already.
        :type page: Image.Image
        :param seen: The lines Tesseract found and read.
        :type seen: Sequence[SeenLine]
        :param params: Parameters of the step.
        :type params: ReadingParams
        :returns: The words of Tesseract with its confidence.
        :rtype: Reading
        """
        return Reading(lines=[[(word.text, word.confidence) for word in line.words] for line in seen])

    @override
    def models(self) -> Sequence[ModelChoice]:
        """List the trained data of every language, ready when its files are in the models directory.

        :returns: One model for each language of the pages.
        :rtype: Sequence[ModelChoice]
        """
        return trained_models(self, lambda language: language.label)

    @override
    def install_model(self, name: str, progress: Callable[[int, int], None]) -> None:
        """Download the trained data of one language.

        :param name: Value of the language.
        :type name: str
        :param progress: Called with the files done and the files in all.
        :type progress: Callable[[int, int], None]
        :raises NotFoundError: If no language has that value.
        :raises ConflictError: If a file cannot be downloaded or verified.
        """
        install_language(self, name, progress)
