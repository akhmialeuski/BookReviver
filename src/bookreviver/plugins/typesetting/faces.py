"""The typefaces a page can be set in, which ship with the plugin so a page sets alike on every machine.

Each face is a font under the SIL Open Font License, kept with its licence in ``fonts/``. Both cover the letters of
Russian before the reform of 1918 (ѣ, і, ѳ, ѵ and ъ) and the letters of Belarusian in Cyrillic and in Latin (ў, č, ł).
Old Standard follows the faces Russian books were printed in from the end of the 19th century, and PT Serif is a face
of today.
"""

from importlib.resources import files
from pathlib import Path

from attrs import frozen

from bookreviver.domain.labels import LabeledStrEnum

# Directory of the font files and their licences
FONTS_DIR: Path = Path(str(files(__package__).joinpath('fonts')))


class Typeface(LabeledStrEnum):
    """A typeface a page can be set in."""

    OLD_STANDARD = 'old-standard', 'Old Standard'
    PT_SERIF = 'pt-serif', 'PT Serif'


@frozen(kw_only=True)
class Face:
    """The font of a typeface.

    :ivar family: Name of the family the font declares, by which the typesetter finds it.
    :ivar file: Name of the font file in ``FONTS_DIR``.
    """

    family: str
    file: str


FACES: dict[Typeface, Face] = {
    Typeface.OLD_STANDARD: Face(family='Old Standard TT', file='OldStandard-Regular.ttf'),
    Typeface.PT_SERIF: Face(family='PT Serif', file='PTSerif-Regular.ttf'),
}
DEFAULT_TYPEFACE: Typeface = Typeface.OLD_STANDARD
