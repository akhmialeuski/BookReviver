"""The half of a step asking a model for corrections that is the same for a model in the cloud and one on this machine.

The step reads the text the stage before it kept, chooses the lines to ask about, and sends a model each block of them:
the part of the page the lines cover, and the lines as read, numbered. The model answers with each line as the page
prints it. A line the model writes otherwise gets the answer as its suggestion, once the guard of the spelling has put
back every word the model only modernised. The text of a line never changes here: only a person makes a suggestion
the text of the line, in the step of corrections after this one.

A block is the unit the model sees because the lines around a doubtful word tell the model what the word is, and the
image shows it the letters. The prompt asks for the page as printed and nothing more, since the model is to correct
the reading and not the book.
"""

import io
import json
from abc import ABC, abstractmethod
from difflib import SequenceMatcher
from itertools import groupby
from statistics import median
from typing import TYPE_CHECKING, Annotated, ClassVar, override

import numpy as np
from attrs import evolve, frozen
from PIL import Image
from pydantic import BaseModel, Field

from bookreviver.core.plugins import ModelChooser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.proofreading import ProofScope
from bookreviver.domain.text import PageText, WordDoubt
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.base import ModelProcessor, Params, labelled
from bookreviver.plugins.kit.cv_image import NO_IMAGE, color_mode_of, image_data, source_size_data
from bookreviver.plugins.proofreading.spelling import SpellingGuard
from bookreviver.ports.processing import StepOutput, StepResult

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.provider_keys import ProviderKeys
    from bookreviver.domain.text import ReadLine
    from bookreviver.ports.processing import StepInput

# The file of its working directory a step writes the text into
TEXT_FILE: str = 'text.json'
NO_TEXT: str = 'The step {key} needs the text Recognition read on the page. Run the Recognition stage on it first.'
# The white kept round the lines of a block, in heights of its median line, so the model sees the whole of each line
BLOCK_PADDING_LINES: float = 0.5
# The format a block is sent to a model in, without loss
BLOCK_FORMAT: str = 'PNG'
BLOCK_MEDIA_TYPE: str = 'image/png'
# The least likeness of the letters of an answer to the line as read for the answer to be the same line, below which
# the model answered for another line, joined two or followed something the text said instead of reading it
MIN_LIKENESS: float = 0.5
# How a line is numbered for the model
NUMBERED_LINE: str = '{number}: {text}'
# What a model is told to do with a block. The prompt is part of the algorithm, so a change of it changes the version
# of the processors that send it, and the pages are asked again.
PROOF_PROMPT: str = (
    'The image is part of a printed page of an old book, in Russian or Belarusian, often in the spelling used before '
    '1918. After it come some lines of that part as a text recognition program read them, each after its number, from '
    'the top down. Compare each line with the image and write it as printed, correcting only the letters, words and '
    'punctuation the program misread. Keep the spelling of the page exactly as printed: the letters '
    '\N{CYRILLIC SMALL LETTER YAT}, \N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}, '
    '\N{CYRILLIC SMALL LETTER FITA} and \N{CYRILLIC SMALL LETTER IZHITSA}, the final '
    '\N{CYRILLIC SMALL LETTER HARD SIGN}, the Belarusian \N{CYRILLIC SMALL LETTER SHORT U}, and the old endings and '
    'prefixes. Do not modernise, normalise, complete or translate anything, do not join or split lines, and keep the '
    'hyphen that ends a line. Write a line that was read right as it is. Answer with every number given and its line.'
)


class ProofLine(BaseModel):
    """One line of a block as a model answers it.

    :ivar number: The number the line was given.
    :ivar text: The line as the page prints it, by the model.
    """

    number: int
    text: str


class ProofAnswer(BaseModel):
    """What a model answers about a block: each line it was given, as the page prints it.

    :ivar lines: The lines, by their numbers.
    """

    lines: list[ProofLine]


@frozen(kw_only=True)
class Proposal:
    """What a model answered about one block.

    :ivar lines: The text the model gives each line it was asked about, by the number of the line, from 1.
    :ivar tokens: Tokens the model read and wrote, which its provider bills.
    """

    lines: dict[int, str]
    tokens: int


class SuggestionParams(Params):
    """The parameters every step that asks a model for corrections takes.

    :ivar lines: Which lines of the page the model is asked about.
    """

    lines: Annotated[ProofScope, labelled(ProofScope)] = Field(
        default=ProofScope.DOUBTED,
        title='Lines to ask about',
        description='Asking about every line finds misreadings Recognition was sure of, and takes more of the model.',
    )


class LineSuggester(ModelProcessor, ModelChooser, ABC):
    """A step of Proofreading that asks a model what each chosen line of the page should read.

    :cvar params_model: The parameters of the step, ``SuggestionParams`` or a subclass of it.
    """

    params_model: ClassVar[type[SuggestionParams]]

    @abstractmethod
    def propose(self, block: bytes, numbered: str, params: SuggestionParams, keys: ProviderKeys) -> Proposal:
        """Ask the model of the step about a block.

        :param block: The part of the page the lines cover, as a PNG image.
        :type block: bytes
        :param numbered: The lines as read, one to a line, each after its number.
        :type numbered: str
        :param params: Parameters of the step, which choose the model.
        :type params: SuggestionParams
        :param keys: The keys of the cloud providers of the account that asked for the job.
        :type keys: ProviderKeys
        :returns: What the model answered.
        :rtype: Proposal
        :raises ConflictError: If the model cannot be asked or answers out of shape.
        """

    @override
    def model_of(self, params: MetadataMap) -> str:
        """Name the model a step asks.

        :param params: Parameters of the step, as a recipe stores them.
        :type params: MetadataMap
        :returns: The value of the parameter the spec names as the one that chooses the model.
        :rtype: str
        :raises InvalidParametersError: If the parameters are not valid for the processor.
        """
        return str(self.validate_params(params)[self.spec.model_parameter])

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Ask the model about the chosen lines and put its suggestions on them, passing the image on unchanged.

        :param step_input: The page, the text read on it and the parameters.
        :type step_input: StepInput
        :returns: One output with the image of the input, the text with the suggestions, and their counts.
        :rtype: StepResult
        :raises ConflictError: If there is no image or no text, or the model fails.
        """
        if step_input.image is None:
            raise ConflictError(NO_IMAGE.format(key=self.spec.key))
        if step_input.text is None:
            raise ConflictError(NO_TEXT.format(key=self.spec.key))

        params = self.params_model.model_validate(step_input.params)
        text = PageText.from_data(json.loads(step_input.text.read_text(encoding='utf-8')))
        with Image.open(step_input.image) as image:
            samples = np.asarray(image)
            page = image.convert()
        suggested = _Suggesting(self, page, text, params, step_input)
        suggested.ask()

        target = step_input.workdir / TEXT_FILE
        target.write_text(json.dumps(suggested.text.to_data(), ensure_ascii=False), encoding='utf-8')
        mode = color_mode_of(samples, step_input.input_data)
        data = image_data(samples, step_input.input_data, mode)
        data.update(source_size_data(samples, step_input.scale))
        data.pop(VersionData.REVIEW, None)
        data[VersionData.READ_LINES] = len(suggested.text.lines)
        data[VersionData.SUGGESTED_LINES] = sum(line.suggestion is not None for line in suggested.text.lines)
        data[VersionData.MODERNISED_WORDS] = suggested.modernised
        data[VersionData.UNLIKE_ANSWERS] = suggested.unlike
        data[VersionData.MODEL_TOKENS] = suggested.tokens
        return StepResult(outputs=[StepOutput(image=step_input.image, color_mode=mode, data=data, text=target)])


class _Suggesting:
    """The asking of one page: the lines chosen, the blocks they make, and what the model suggested for each.

    :ivar text: The text of the page, with the suggestions given so far.
    :ivar modernised: Number of words the model only modernised, which the suggestions left as read.
    :ivar unlike: Number of lines whose answer was too unlike them to be the same line, which were left without one.
    :ivar tokens: Tokens the model read and wrote for the page.
    """

    def __init__(
        self, step: LineSuggester, page: Image.Image, text: PageText, params: SuggestionParams, step_input: StepInput
    ) -> None:
        """Keep what the asking reads.

        :param step: The step, which asks its model.
        :type step: LineSuggester
        :param page: The image of the page the step reads.
        :type page: Image.Image
        :param text: The text read on the page, its frames in the pixels of the full image.
        :type text: PageText
        :param params: Parameters of the step.
        :type params: SuggestionParams
        :param step_input: What the step reads, of which the scale of the image and the keys of the providers are kept.
        :type step_input: StepInput
        """
        self._step = step
        self._page = page
        self._params = params
        self._scale = step_input.scale
        self._keys = step_input.keys
        self._guard = SpellingGuard()
        self.text = text
        self.modernised = 0
        self.unlike = 0
        self.tokens = 0

    def ask(self) -> None:
        """Ask the model about each block of the chosen lines, and put what it suggests on the lines.

        :raises ConflictError: If the model fails.
        """
        lines = list(self.text.lines)
        chosen = [index for index, line in enumerate(lines) if self._chosen(line)]
        for _block, members in groupby(chosen, key=lambda index: lines[index].block):
            indices = list(members)
            numbered = '\n'.join(
                NUMBERED_LINE.format(number=number, text=lines[index].text)
                for number, index in enumerate(indices, start=1)
            )
            proposal = self._step.propose(
                self._cropped([lines[index] for index in indices]), numbered, self._params, self._keys
            )
            self.tokens += proposal.tokens
            for number, index in enumerate(indices, start=1):
                lines[index] = self._suggested(lines[index], proposal.lines.get(number))
        self.text = PageText(lines=lines)

    def _chosen(self, line: ReadLine) -> bool:
        """Tell whether the model is asked about a line.

        :param line: The line.
        :type line: ReadLine
        :returns: Whether the line is not checked yet and the parameters choose it.
        :rtype: bool
        """
        if line.checked:
            return False
        return self._params.lines is ProofScope.ALL or any(word.doubt is not WordDoubt.SURE for word in line.words)

    def _suggested(self, line: ReadLine, answer: str | None) -> ReadLine:
        """Put on a line what the model answered for it, once its modernised words are put back.

        :param line: The line as read.
        :type line: ReadLine
        :param answer: What the model wrote for the line, or None when its answer left the line out.
        :type answer: str | None
        :returns: The line with the suggestion, or as it was when the model wrote it as read or wrote another line.
        :rtype: ReadLine
        """
        if answer is None or not answer.split():
            return line
        if SequenceMatcher(a=line.text, b=answer, autojunk=False).ratio() < MIN_LIKENESS:
            self.unlike += 1
            return line
        kept = self._guard.guarded(line.text, answer)
        self.modernised += kept.modernised
        return line if kept.text == line.text else evolve(line, suggestion=kept.text)

    def _cropped(self, lines: Sequence[ReadLine]) -> bytes:
        """Cut the frame round some lines out of the page, with some white round it.

        :param lines: The lines, their frames in the pixels of the full image.
        :type lines: Sequence[ReadLine]
        :returns: The part of the page as a PNG image.
        :rtype: bytes
        """
        boxes = [line.box.scaled(self._scale) for line in lines]
        padding = median(box.height for box in boxes) * BLOCK_PADDING_LINES
        left = max(0, round(min(box.left for box in boxes) - padding))
        top = max(0, round(min(box.top for box in boxes) - padding))
        right = min(self._page.width, round(max(box.left + box.width for box in boxes) + padding))
        bottom = min(self._page.height, round(max(box.top + box.height for box in boxes) + padding))
        buffer = io.BytesIO()
        self._page.crop((left, top, right, bottom)).save(buffer, format=BLOCK_FORMAT)
        return buffer.getvalue()
