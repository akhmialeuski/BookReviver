"""The half of a reading by a vision model that is the same for a model in the cloud and one on this machine.

A model reads one block of the page at a time: the frame of a block of Layout where the page carries them, else the
frame Tesseract found round the lines of a paragraph or a column. A block keeps the order of the columns, which a whole
page leaves to the model, and is what the OCR models were trained on, which a single line is not. The text of the model
is cut into the lines of Tesseract and each word is judged by how far Tesseract read it the same, as ``agreement``
explains. A page number is never sent to the model: its line keeps the number the number reader read, with full
confidence, since no model read it to agree with and the reader keeps only a read it is sure of.
"""

from abc import ABC, abstractmethod
from itertools import groupby
from typing import TYPE_CHECKING, override

from attrs import frozen
from pydantic import Field

from bookreviver.domain.text import FULL_CONFIDENCE, NO_CONFIDENCE
from bookreviver.plugins.kit.blocks import cropped_block
from bookreviver.plugins.recognition.agreement import Agreement
from bookreviver.plugins.recognition.reading import Reading, ReadingParams, TextReader

if TYPE_CHECKING:
    from PIL import Image

    from bookreviver.domain.provider_keys import ProviderKeys
    from bookreviver.plugins.recognition.blocks import SeenPage

# A word on which the model and Tesseract part on more than half of the letters is likely wrong, and any word they part
# on is doubtful
VISION_DOUBTFUL: float = FULL_CONFIDENCE
VISION_WRONG: float = 0.5
# What a vision model is told to do with a block. The prompt is part of the algorithm, so a change of it changes the
# version of the processors that send it, and the pages are read again.
TRANSCRIPTION_PROMPT: str = (
    'The image is one block of a printed page of an old book, in Russian or Belarusian, often in the spelling used '
    'before 1918. Transcribe it exactly as printed. Write each printed line on a line of its own, in the order '
    'printed, and keep the hyphen that ends a line. Keep every letter as printed, the letters of the old spelling '
    'included: \N{CYRILLIC SMALL LETTER YAT}, \N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}, '
    '\N{CYRILLIC SMALL LETTER FITA}, \N{CYRILLIC SMALL LETTER IZHITSA}, the final \N{CYRILLIC SMALL LETTER HARD SIGN} '
    'and the Belarusian \N{CYRILLIC SMALL LETTER SHORT U}. Do not modernise, correct, complete or translate anything, '
    'and do not add a letter the page does not print. Write only the text, with no comment and no formatting.'
)


@frozen(kw_only=True)
class Transcript:
    """What a model read in a block.

    :ivar text: The lines of the block, one to a line.
    :ivar tokens: Tokens the model read and wrote, which its provider bills, or None when it does not say.
    """

    text: str
    tokens: int | None = None


class VisionParams(ReadingParams):
    """The parameters of a reading by a vision model, whose limits of doubt fit the agreement with Tesseract.

    :ivar doubtful_below: Share of the letters of a word Tesseract read the same below which the word is doubtful.
    :ivar wrong_below: Share below which the word is likely wrong.
    """

    doubtful_below: float = Field(
        default=VISION_DOUBTFUL,
        ge=NO_CONFIDENCE,
        le=FULL_CONFIDENCE,
        title='Doubtful below',
        description='A word with a smaller share of its letters read the same by Tesseract is underlined in amber.',
    )
    wrong_below: float = Field(
        default=VISION_WRONG,
        ge=NO_CONFIDENCE,
        le=FULL_CONFIDENCE,
        title='Likely wrong below',
        description='A word with a smaller share of its letters read the same by Tesseract is underlined in red.',
    )


class VisionReader(TextReader, ABC):
    """A step that asks a vision model for the text of each block of the page, of Layout or else of Tesseract."""

    @abstractmethod
    def transcribe(self, block: bytes, params: ReadingParams, keys: ProviderKeys) -> Transcript:
        """Ask the model of the step for the text of a block.

        :param block: The block as a PNG image.
        :type block: bytes
        :param params: Parameters of the step, which choose the model.
        :type params: ReadingParams
        :param keys: The keys of the cloud providers of the account that asked for the job.
        :type keys: ProviderKeys
        :returns: What the model read.
        :rtype: Transcript
        :raises ConflictError: If the model cannot be asked, with the reason the person can act on.
        """

    @override
    def read(self, page: Image.Image, seen: SeenPage, params: ReadingParams, keys: ProviderKeys) -> Reading:
        """Ask the model for each block and put its words on the lines of Tesseract.

        :param page: The page in shades of gray.
        :type page: Image.Image
        :param seen: The lines Tesseract found and read, grouped by block, with the frames of the blocks of Layout.
        :type seen: SeenPage
        :param params: Parameters of the step.
        :type params: ReadingParams
        :param keys: The keys of the cloud providers of the account that asked for the job.
        :type keys: ProviderKeys
        :returns: The words of the model on each line, with the share of each Tesseract read the same, the number of a
                  page number with full confidence, and the words of Tesseract the model left out.
        :rtype: Reading
        :raises ConflictError: If the model cannot be asked.
        """
        lines: list[list[tuple[str, float]]] = []
        tokens: int | None = None
        left_out = 0

        for number, members in groupby(seen.lines, key=lambda line: line.block):
            block = list(members)
            if number in seen.numbers:
                lines.extend([(word.text, FULL_CONFIDENCE) for word in line.words] for line in block)
                continue

            others = [line.box for line in seen.lines if line.block != number]
            transcript = self.transcribe(
                cropped_block(page, [line.box for line in block], seen.frames.get(number), others), params, keys
            )

            agreement = Agreement([line.text for line in block], transcript.text)
            lines.extend([(word.text, word.confidence) for word in words] for words in agreement.lines())
            left_out += agreement.left_out
            if transcript.tokens is not None:
                tokens = (tokens or 0) + transcript.tokens

        return Reading(lines=lines, tokens=tokens, left_out=left_out)
