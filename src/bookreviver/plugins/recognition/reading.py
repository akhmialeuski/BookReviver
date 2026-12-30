"""The half of every step of Recognition that is the same whatever reads the text: the lines, the doubt and the file.

A step of Recognition passes the image it reads on unchanged, so the page it lights the lines up on is the page it read,
and keeps the text in a file of its version. The base below reads the page with Tesseract, which finds the blocks and
the lines in reading order, asks the reader of the step for the words of each line, judges each word with the limits of
the parameters, and writes the file. Where the page carries the blocks of Layout, the lines follow the blocks and their
order, and a page number is read with the number reader of the kit, as ``blocks`` explains. A step that reads with
Tesseract keeps its words, and a step that asks a vision model keeps the frames of Tesseract and the words of the model.
"""

import json
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Annotated, ClassVar, Self, override

import numpy as np
from attrs import frozen
from PIL import Image
from pydantic import Field, model_validator
from tesserocr import PyTessBaseAPI

from bookreviver.core.plugins import ModelChooser, ModelUser
from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.processors import ModelChoice, ModelState
from bookreviver.domain.recognition import TextLanguage
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.text import FULL_CONFIDENCE, NO_CONFIDENCE, PageText, ReadLine, ReadWord, WordDoubt
from bookreviver.domain.versions import VersionData, physical_dpi
from bookreviver.plugins.kit.base import ModelProcessor, Params, labelled
from bookreviver.plugins.kit.blocks import TEXT_FILE
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, image_data, settle_review, source_size_data
from bookreviver.plugins.kit.models import UNKNOWN_MODEL, install_model, models_dir
from bookreviver.plugins.kit.numbers import NumberReader, install_number_reader
from bookreviver.plugins.kit.tess import joined_languages, trained_folder
from bookreviver.plugins.recognition.blocks import PageBlocks
from bookreviver.plugins.recognition.seen import read_page
from bookreviver.plugins.recognition.trained import files_of
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.provider_keys import ProviderKeys
    from bookreviver.plugins.recognition.blocks import SeenPage
    from bookreviver.ports.processing import StepInput

# Share of the words of a page a step likely misread or left out above which the page is marked for a second look, for
# a reader whose doubt is the agreement of a vision model with Tesseract
REVIEW_WRONG_SHARE: float = 0.05
# The colour mode Tesseract and the vision models read a page in
GRAY_MODE: str = 'L'
# The page passes on unchanged, so the blocks and the picture zones of Layout still fit it: a second step of the recipe
# reads by the blocks too, and the stages after this one keep the pictures where Layout found them
PASSED_ON: tuple[VersionData, ...] = (VersionData.BLOCKS, VersionData.PICTURE_REGIONS)
LIMITS_OUT_OF_ORDER: str = 'The limit of likely wrong words cannot be above the limit of doubtful ones.'


class ReadingParams(Params):
    """The parameters every step of Recognition takes: the language of the pages and the limits of doubt.

    :ivar language: Language and spelling of the pages, which choose the trained data of Tesseract.
    :ivar doubtful_below: Confidence below which a word is underlined as doubtful.
    :ivar wrong_below: Confidence below which a word is underlined as likely wrong.
    """

    language: Annotated[TextLanguage, labelled(TextLanguage)] = Field(
        default=TextLanguage.PRE_REFORM_RUSSIAN,
        title='Language of the pages',
        description='The trained data Tesseract finds the lines with and reads them. Downloaded once on first use.',
    )
    doubtful_below: float = Field(
        default=FULL_CONFIDENCE,
        ge=NO_CONFIDENCE,
        le=FULL_CONFIDENCE,
        title='Doubtful below',
        description='A word read with less confidence is underlined in amber.',
    )
    wrong_below: float = Field(
        default=NO_CONFIDENCE,
        ge=NO_CONFIDENCE,
        le=FULL_CONFIDENCE,
        title='Likely wrong below',
        description='A word read with less confidence is underlined in red.',
    )

    @model_validator(mode='after')
    def _limits_in_order(self) -> Self:
        """Check that a word likely wrong is also doubtful.

        :returns: The parameters, once checked.
        :rtype: Self
        :raises ValueError: If the limit of likely wrong words is above the limit of doubtful ones.
        """
        if self.wrong_below > self.doubtful_below:
            raise ValueError(LIMITS_OUT_OF_ORDER)
        return self


@frozen(kw_only=True)
class Reading:
    """The words a reader found on the lines of a page.

    :ivar lines: For each line Tesseract found, the words with how sure the reader is of each, from 0 to 1.
    :ivar tokens: Tokens a model read and wrote for the page, which its provider bills, or None for a reader that
                  calls no model.
    :ivar left_out: Number of words Tesseract found that the reader left out, which no word of the text stands for.
    """

    lines: Sequence[Sequence[tuple[str, float]]]
    tokens: int | None = None
    left_out: int = 0


class TextReader(ModelProcessor, ModelUser, ModelChooser, ABC):
    """A step of Recognition, whose subclasses differ only in what reads the words of the lines.

    The trained data of Tesseract the step finds the lines and reads the page numbers with is pinned and small, so
    ``install_models`` fetches it for ``bookreviver-models``. The model a step reads with is chosen in its parameters,
    which ``ModelChooser`` lists and installs one at a time.

    :cvar params_model: The parameters of the step, ``ReadingParams`` or a subclass of it.
    :cvar review_share: Share of the words likely wrong or left out above which the page is marked for a second look,
                        which depends on what the doubt of the reader measures.
    """

    params_model: ClassVar[type[ReadingParams]]
    review_share: ClassVar[float] = REVIEW_WRONG_SHARE

    @override
    def install_models(self) -> None:
        """Download the trained data of every language a step can choose and the one the page numbers are read with.

        :raises ConflictError: If the processor was given no settings, or a file cannot be downloaded or verified.
        """
        for language in TextLanguage:
            trained_folder(self.settings, files_of(language))
        install_number_reader(self.settings)

    @override
    def model_of(self, params: MetadataMap) -> str:
        """Name the model a step reads with.

        :param params: Parameters of the step, as a recipe stores them.
        :type params: MetadataMap
        :returns: The value of the parameter the spec names as the one that chooses the model.
        :rtype: str
        :raises InvalidParametersError: If the parameters are not valid for the processor.
        """
        validated = self.params_model.model_validate(self.validate_params(params))
        return str(validated.model_dump(mode='json')[self.spec.model_parameter])

    @abstractmethod
    def read(self, page: Image.Image, seen: SeenPage, params: ReadingParams, keys: ProviderKeys) -> Reading:
        """Read the words of the lines Tesseract found.

        :param page: The page in shades of gray.
        :type page: Image.Image
        :param seen: The lines Tesseract found and read, in reading order and grouped by block.
        :type seen: SeenPage
        :param params: Parameters of the step.
        :type params: ReadingParams
        :param keys: The keys of the cloud providers of the account that asked for the job.
        :type keys: ProviderKeys
        :returns: The words of each line, in the order of the lines of ``seen``.
        :rtype: Reading
        :raises ConflictError: If the reader cannot read, such as a model whose provider refuses.
        """

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Read the text of the page and keep it in a file, passing the image on unchanged.

        :param step_input: The page and the parameters.
        :type step_input: StepInput
        :returns: One output with the image of the input, the file of the text and the counts of its lines and doubts.
        :rtype: StepResult
        :raises ConflictError: If there is no image, the trained data cannot be installed or the reader fails.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))

        params = self.params_model.model_validate(step_input.params)
        facts = step_input.input_data

        with Image.open(step_input.image) as image:
            samples = np.asarray(image)
            page = image.convert(GRAY_MODE)
        seen = self._seen(page, params, step_input)
        reading = self.read(page, seen, params, step_input.keys)

        text = self._text(seen, reading, params, step_input.scale)
        target = step_input.workdir / TEXT_FILE
        target.write_text(json.dumps(text.to_data(), ensure_ascii=False), encoding='utf-8')

        mode = color_mode_of(samples, facts)
        data = image_data(samples, facts, mode)
        data.update(source_size_data(samples, step_input.scale))
        data.update({key.value: facts[key] for key in PASSED_ON if key in facts})

        review = settle_review(data, self._counted(data, text, reading), facts)
        output = StepOutput(image=step_input.image, color_mode=mode, data=data, review=review, text=target)
        return StepResult(outputs=[output])

    def _seen(self, page: Image.Image, params: ReadingParams, step_input: StepInput) -> SeenPage:
        """Find the lines of the page with Tesseract and put them in the blocks of Layout, reading its page numbers.

        :param page: The page in shades of gray.
        :type page: Image.Image
        :param params: Parameters of the step, whose language chooses the trained data.
        :type params: ReadingParams
        :param step_input: The input of the step, whose data holds the resolution and the blocks of the page.
        :type step_input: StepInput
        :returns: The lines Tesseract read, in reading order and grouped by block.
        :rtype: SeenPage
        :raises ConflictError: If the trained data cannot be installed.
        """
        facts = step_input.input_data
        dpi = physical_dpi(facts.get(VersionData.DPI))
        files = files_of(params.language)
        folder = trained_folder(self.settings, files)

        with PyTessBaseAPI(path=str(folder), lang=joined_languages(files)) as engine:
            lines = read_page(engine, page, None if dpi is None else dpi * step_input.scale)

        with NumberReader(page, self.settings) as numbers:
            blocks = PageBlocks.of(facts, step_input.scale).numbered(numbers)

        return blocks.arranged(lines)

    def _counted(self, data: dict[str, object], text: PageText, reading: Reading) -> ReviewReason | None:
        """Record in the data of the version how many lines and doubtful words the text has, and judge the page.

        :param data: Data of the version being made, to which the counts are added.
        :type data: dict[str, object]
        :param text: The text read.
        :type text: PageText
        :param reading: What the reader found, with the tokens it took and the words it left out.
        :type reading: Reading
        :returns: Low confidence when more of the words than ``review_share`` are likely wrong or left out, else None.
        :rtype: ReviewReason | None
        """
        wrong = text.count(WordDoubt.LIKELY_WRONG) + reading.left_out
        words = sum(len(line.words) for line in text.lines) + reading.left_out

        data[VersionData.READ_LINES] = len(text.lines)
        data[VersionData.DOUBTFUL_WORDS] = text.count(WordDoubt.DOUBTFUL)
        data[VersionData.LIKELY_WRONG_WORDS] = text.count(WordDoubt.LIKELY_WRONG)
        data[VersionData.LEFT_OUT_WORDS] = reading.left_out
        if reading.tokens is not None:
            data[VersionData.MODEL_TOKENS] = reading.tokens

        return ReviewReason.LOW_CONFIDENCE if words and wrong / words > self.review_share else None

    @staticmethod
    def _text(seen: SeenPage, reading: Reading, params: ReadingParams, scale: float) -> PageText:
        """Put the words of the reader on the frames of Tesseract and judge each word.

        :param seen: The lines Tesseract found, grouped by block.
        :type seen: SeenPage
        :param reading: The words the reader found on each of them.
        :type reading: Reading
        :param params: Parameters of the step, which hold the limits of doubt.
        :type params: ReadingParams
        :param scale: Size of the image read over the size of the full image.
        :type scale: float
        :returns: The text, its frames in the pixels of the full image, a line without words left out.
        :rtype: PageText
        """
        lines: list[ReadLine] = []
        for line, words in zip(seen.lines, reading.lines, strict=True):
            if not words:
                continue

            read = [
                ReadWord(
                    text=word,
                    confidence=confidence,
                    doubt=WordDoubt.of(
                        confidence, doubtful_below=params.doubtful_below, wrong_below=params.wrong_below
                    ),
                )
                for word, confidence in words
            ]

            lines.append(ReadLine(block=line.block, box=line.box.scaled(1 / scale), words=read))

        return PageText(lines=lines)


def trained_models(reader: TextReader, title: Callable[[TextLanguage], str]) -> list[ModelChoice]:
    """List the trained data of every language as the models of a step that reads with Tesseract alone.

    :param reader: The processor, whose settings name the models directory.
    :type reader: TextReader
    :param title: The name the interface shows for the trained data of a language.
    :type title: Callable[[TextLanguage], str]
    :returns: One model for each language, ready when all its files are in the models directory.
    :rtype: list[ModelChoice]
    """
    directory = models_dir(reader.settings)
    return [
        ModelChoice(
            name=language.value,
            title=title(language),
            state=ModelState.READY
            if all(trained.target(directory).is_file() for trained in files_of(language))
            else ModelState.MISSING,
        )
        for language in TextLanguage
    ]


def install_language(reader: TextReader, name: str, progress: Callable[[int, int], None]) -> None:
    """Download the trained data of one language of the pages.

    :param reader: The processor, whose settings name the models directory.
    :type reader: TextReader
    :param name: Value of the language.
    :type name: str
    :param progress: Called with the files done and the files in all.
    :type progress: Callable[[int, int], None]
    :raises NotFoundError: If no language has that value.
    :raises ConflictError: If a file cannot be downloaded or verified.
    """
    if name not in set(TextLanguage):
        raise NotFoundError(UNKNOWN_MODEL.format(key=reader.spec.key, name=name))
    files = files_of(TextLanguage(name))
    directory = models_dir(reader.settings)
    # An install the user asks for looks at the disk every time, since a file verified earlier in the process may have
    # been removed since, while a run reads through the cache of the verified files
    for done, trained in enumerate(files, start=1):
        install_model(trained.target(directory), trained.url, trained.digest)
        progress(done, len(files))
