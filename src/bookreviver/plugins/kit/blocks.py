"""The block of lines a step sends to a model, and the file a step writes the text of a page into.

Recognition sends a model each block of a page to read, and Proofreading the lines it asks about. Both cut the frame
round the lines out of the page with the same white round it, in the same format, so the two stages show a model the
same picture of a line.
"""

import io
import json
from statistics import median
from typing import TYPE_CHECKING

from bookreviver.domain.text import PageText

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from PIL import Image

    from bookreviver.domain.geometry import Rect

# The file of its working directory a step writes the text into
TEXT_FILE: str = 'text.json'
# The white kept round the lines of a block, in heights of its median line, so the model sees the whole of each line
BLOCK_PADDING_LINES: float = 0.5
# The format a block is sent to a model in, without loss
BLOCK_FORMAT: str = 'PNG'
BLOCK_MEDIA_TYPE: str = 'image/png'


def cropped_block(page: Image.Image, boxes: Sequence[Rect], frame: Rect | None = None) -> bytes:
    """Cut the frame round some lines out of the page, with some white round it.

    :param page: The page.
    :type page: Image.Image
    :param boxes: The frames of the lines, in the pixels of the page, whose median height sets the white.
    :type boxes: Sequence[Rect]
    :param frame: The frame of the block of Layout, which holds the lines Tesseract missed too, or None to cut round
                  the lines.
    :type frame: Rect | None
    :returns: The part of the page as a PNG image.
    :rtype: bytes
    """
    padding = median(box.height for box in boxes) * BLOCK_PADDING_LINES
    cut = boxes if frame is None else [frame]

    left = max(0, round(min(box.left for box in cut) - padding))
    top = max(0, round(min(box.top for box in cut) - padding))
    right = min(page.width, round(max(box.left + box.width for box in cut) + padding))
    bottom = min(page.height, round(max(box.top + box.height for box in cut) + padding))

    buffer = io.BytesIO()
    page.crop((left, top, right, bottom)).save(buffer, format=BLOCK_FORMAT)
    return buffer.getvalue()


def read_text(path: Path) -> PageText:
    """Read the text of a page from the file a step wrote it into.

    :param path: The file of the text.
    :type path: Path
    :returns: The text of the page.
    :rtype: PageText
    """
    return PageText.from_data(json.loads(path.read_text(encoding='utf-8')))


def write_text(text: PageText, workdir: Path) -> Path:
    """Write the text of a page into the file of a working directory that the next stage reads.

    :param text: The text of the page.
    :type text: PageText
    :param workdir: The working directory of the step.
    :type workdir: Path
    :returns: The file written.
    :rtype: Path
    """
    target = workdir / TEXT_FILE
    target.write_text(json.dumps(text.to_data(), ensure_ascii=False), encoding='utf-8')
    return target
