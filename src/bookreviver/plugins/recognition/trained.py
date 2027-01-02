"""The pinned trained data of Tesseract that the steps of Recognition read with.

The steps of the image stages read with the fast models of Tesseract, which are enough to find letters and lines. A
step of Recognition keeps the words it reads, so it reads with the best models, which are larger and slower and make
fewer mistakes. Neither set knows the letters of the Russian spelling before 1918, so the language of such pages is
read with the model ``orus``, which the project iskra_ocr of HSE University fine-tuned from the best Russian model on
the newspaper Iskra of 1900 to 1905, released under the Apache License 2.0
(https://github.com/AButon-8/iskra_ocr). On its test pages it misreads 1.3 percent of the characters where the best
Russian model misreads 9.5.

``orus`` ships without a dictionary, so Tesseract settles every letter by its shape alone and reads a worn yat or
i-decimal as another letter. The file a step downloads is ``orusd``, the recipe of the project ru-petr1708-OCR
(https://github.com/slavenica/ru-petr1708-OCR, Apache License 2.0): the network, the characters and the recoder of
``orus`` byte for byte, a word dictionary of the 1,425,045 forms of the Hunspell dictionary ru_petr1708 that ``orus``
can write (https://github.com/slavenica/ru-petr1708-hunspell, MIT License), and the punctuation and number patterns of
the best Russian model compiled again for the characters of ``orus``. On a page of a biography of Galileo printed in the
old spelling it misreads 14 of 161 words where ``orus`` misreads 23, and on the validation words of iskra_ocr it
misreads 6.7 percent of them where ``orus`` misreads 7.6. Tesseract compiles a dictionary only with its training
tools, so ``tools/build-orusd.sh`` builds the file once with them, and it is attached to a release of this repository
together with the notice and the licences of its inputs, as the header of the script says.
"""

from typing import TYPE_CHECKING

from bookreviver.plugins.kit.tess import LANGUAGE_JOIN, TRAINED_DATA_SUFFIX, TrainedData

if TYPE_CHECKING:
    from bookreviver.domain.recognition import TextLanguage

# The folder of the models directory the files of Recognition lie in, apart from the fast models of the same names
BEST_FOLDER: str = 'tessdata_best'
BEST_REVISION: str = 'e12c65a915945e4c28e237a9b52bc4a8f39a0cec'
BEST_URL: str = 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/{revision}/{language}{suffix}'
# The release of this repository the file of the Russian spelling before 1918 is attached to
PRE_REFORM_RELEASE: str = 'models-orusd-1'
PRE_REFORM_URL: str = 'https://github.com/akhmialeuski/BookReviver/releases/download/{release}/{language}{suffix}'
# The code of the language of the Russian spelling before 1918 the pages are given in
PRE_REFORM: str = 'orus'
# The name of the file of that language with its dictionary, which is the code Tesseract is given
PRE_REFORM_TRAINED: str = 'orusd'


def _best(language: str, digest: str) -> TrainedData:
    """Pin a best model of Tesseract.

    :param language: Code of the language.
    :type language: str
    :param digest: Expected SHA-256 digest of its file.
    :type digest: str
    :returns: The pinned file.
    :rtype: TrainedData
    """
    url = BEST_URL.format(revision=BEST_REVISION, language=language, suffix=TRAINED_DATA_SUFFIX)
    return TrainedData(language=language, url=url, digest=digest, folder=BEST_FOLDER)


TRAINED: dict[str, TrainedData] = {
    PRE_REFORM: TrainedData(
        language=PRE_REFORM_TRAINED,
        url=PRE_REFORM_URL.format(release=PRE_REFORM_RELEASE, language=PRE_REFORM_TRAINED, suffix=TRAINED_DATA_SUFFIX),
        digest='dfc764163525dd76709c61721b3773c17ba844b6f22e17714f5275885f6cee8b',
        folder=BEST_FOLDER,
    ),
    'rus': _best('rus', 'b617eb6830ffabaaa795dd87ea7fd251adfe9cf0efe05eb9a2e8128b7728d6b6'),
    'bel': _best('bel', 'f9503249d58dcfe794c3175abf4d21b1cb76c2dac891626fc864f217e0bb9294'),
    'ukr': _best('ukr', '1277f6e3b6f707063a92d40e7678e7f57154e8414e328e340be9ee9275eea9c8'),
}


def files_of(language: TextLanguage) -> list[TrainedData]:
    """Give the files of trained data a language of the pages is read with, the one Tesseract tries first leading.

    :param language: The language of the pages.
    :type language: TextLanguage
    :returns: The files.
    :rtype: list[TrainedData]
    """
    return [TRAINED[code] for code in language.value.split(LANGUAGE_JOIN)]
