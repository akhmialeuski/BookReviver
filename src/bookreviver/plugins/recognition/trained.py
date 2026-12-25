"""The pinned trained data of Tesseract that the steps of Recognition read with.

The steps of the image stages read with the fast models of Tesseract, which are enough to find letters and lines. A
step of Recognition keeps the words it reads, so it reads with the best models, which are larger and slower and make
fewer mistakes. Neither set knows the letters of the Russian spelling before 1918, so the language of such pages is
the model ``orus``, which the project iskra_ocr of HSE University fine-tuned from the best Russian model on the
newspaper Iskra of 1900 to 1905, released under the Apache License 2.0
(https://github.com/AButon-8/iskra_ocr). On its test pages it misreads 1.3 percent of the characters where the best
Russian model misreads 9.5.
"""

from typing import TYPE_CHECKING

from bookreviver.plugins.kit.tess import LANGUAGE_JOIN, TRAINED_DATA_SUFFIX, TrainedData

if TYPE_CHECKING:
    from bookreviver.domain.recognition import TextLanguage

# The folder of the models directory the files of Recognition lie in, apart from the fast models of the same names
BEST_FOLDER: str = 'tessdata_best'
BEST_REVISION: str = 'e12c65a915945e4c28e237a9b52bc4a8f39a0cec'
BEST_URL: str = 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/{revision}/{language}{suffix}'
PRE_REFORM_REVISION: str = '02f34dc42af9f78d022848e83e103b182c9af134'
PRE_REFORM_URL: str = 'https://raw.githubusercontent.com/AButon-8/iskra_ocr/{revision}/{language}{suffix}'
# The code of the language of the Russian spelling before 1918, which is the name of its file
PRE_REFORM: str = 'orus'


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
        language=PRE_REFORM,
        url=PRE_REFORM_URL.format(revision=PRE_REFORM_REVISION, language=PRE_REFORM, suffix=TRAINED_DATA_SUFFIX),
        digest='cac59e7e4b8e29de87a1ab8c831c8abff5bfc4492f137adc3bd31ec9e8bf2a13',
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
