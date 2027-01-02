"""Local Tesseract LSTM models shared by the geometry, layout and cleanup processors."""

from functools import lru_cache
from typing import TYPE_CHECKING, Annotated, cast

from attrs import frozen
from pydantic import Field
from tesserocr import RIL, PyTessBaseAPI, iterate_level

from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.kit.base import Params, labelled
from bookreviver.plugins.kit.models import install_model, models_dir

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from tesserocr import PyResultIterator

    from bookreviver.ports.processing import ProcessorSettings

SYMBOL_LEVEL = cast('RIL', RIL.SYMBOL)
LINE_LEVEL = cast('RIL', RIL.TEXTLINE)
BLOCK_LEVEL = cast('RIL', RIL.BLOCK)
WORD_LEVEL = cast('RIL', RIL.WORD)

# Tesseract reports symbol confidence on the closed percentage scale.
ANY_CONFIDENCE = 0.0
FULL_CONFIDENCE = 100.0

TESSDATA = 'tessdata'
REVISION = '87416418657359cb625c412a48b6e1d6d41c29bd'
DIGESTS: dict[OcrLanguage, str] = {
    OcrLanguage.RUS: 'e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225',
    OcrLanguage.ENG: '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2',
    OcrLanguage.BEL: '9c6668a0b202f3dcfe074b64620d108e1902ca7498a40b5a11b4a3da6112d58f',
    OcrLanguage.UKR: 'd59e53e2bded32f4445f124b4b00240fcac7e8044c003ab822ccb94f0b3db59b',
}
# The ending of the name of the file of a language, after the code of the language
TRAINED_DATA_SUFFIX: str = '.traineddata'
# The file of the trained data of a language in the fast models of Tesseract at the pinned revision
FAST_URL: str = 'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{revision}/{language}{suffix}'
# Tesseract reads several languages at once when their codes are joined by this sign
LANGUAGE_JOIN: str = '+'


@frozen(kw_only=True)
class TrainedData:
    """One pinned file of trained data of Tesseract, which a step downloads into a folder of the models directory.

    Tesseract finds the languages it is given in one folder, so the files a step reads together lie in one folder, and
    the fast and the best models of one language, whose files have the same name, lie in folders of their own.

    :ivar language: Code Tesseract is given for the language, which is also the name of the file without its ending.
    :ivar url: Pinned download of the file.
    :ivar digest: Expected SHA-256 digest of the file.
    :ivar folder: Folder of the models directory the file lies in.
    """

    language: str
    url: str
    digest: str
    folder: str

    def target(self, models: Path) -> Path:
        """Give the path of the file in a models directory.

        :param models: The models directory.
        :type models: Path
        :returns: Where the file lies.
        :rtype: Path
        """
        return models / self.folder / f'{self.language}{TRAINED_DATA_SUFFIX}'


@lru_cache
def install_trained(directory: Path, trained: TrainedData) -> Path:
    """Verify a pinned file of trained data once per process, installing it atomically if necessary.

    :param directory: The models directory.
    :type directory: Path
    :param trained: The file.
    :type trained: TrainedData
    :returns: The folder holding the file, which Tesseract is given as its path.
    :rtype: Path
    :raises ConflictError: If downloading or verification fails.
    """
    target = trained.target(directory)
    install_model(target, trained.url, trained.digest)
    return target.parent


def trained_folder(settings: ProcessorSettings | None, files: Sequence[TrainedData]) -> Path:
    """Install the files a step reads together and give the folder Tesseract finds them in.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :param files: The files, which lie in one folder.
    :type files: Sequence[TrainedData]
    :returns: The folder of the files.
    :rtype: Path
    :raises ConflictError: If no model directory was configured, or a file cannot be downloaded or verified.
    """
    folders = {install_trained(models_dir(settings), trained) for trained in files}
    (folder,) = folders
    return folder


def joined_languages(files: Sequence[TrainedData]) -> str:
    """Name the languages of some files the way Tesseract reads them together.

    :param files: The files, the language Tesseract tries first leading.
    :type files: Sequence[TrainedData]
    :returns: The codes of the languages joined by the sign Tesseract reads.
    :rtype: str
    """
    return LANGUAGE_JOIN.join(trained.language for trained in files)


def fast(language: OcrLanguage) -> TrainedData:
    """Give the pinned file of the fast model of a language, which the steps of the image stages read with.

    :param language: The language.
    :type language: OcrLanguage
    :returns: The file.
    :rtype: TrainedData
    """
    url = FAST_URL.format(revision=REVISION, language=language, suffix=TRAINED_DATA_SUFFIX)
    return TrainedData(language=language, url=url, digest=DIGESTS[language], folder=TESSDATA)


class LanguageParams(Params):
    """Select a trained language model. A page is never uploaded.

    :ivar language: The language of the text, which names the model Tesseract reads it with.
    """

    language: Annotated[OcrLanguage, labelled(OcrLanguage)] = Field(
        default=OcrLanguage.RUS, title='Language', description='Local Tesseract model. Downloaded once on first use.'
    )


def install_languages(settings: ProcessorSettings | None) -> None:
    """Download the model of every language a step can choose, so OCR later runs without the network.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: If no model directory was configured, or a model cannot be downloaded or verified.
    """
    for language in DIGESTS:
        install_trained_data(settings, language)


def install_trained_data(settings: ProcessorSettings | None, language: OcrLanguage) -> None:
    """Download the fast model of one language, for a step that reads its text in that language alone.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :param language: Language of the model.
    :type language: OcrLanguage
    :raises ConflictError: If no model directory was configured, or the model cannot be downloaded or verified.
    """
    install_trained(models_dir(settings), fast(language))


def tesseract(settings: ProcessorSettings | None, language: OcrLanguage) -> PyTessBaseAPI:
    """Create an isolated OCR engine so concurrent workers never share adaptive page state.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :param language: Language of the trained model.
    :type language: OcrLanguage
    :returns: Tesseract context manager.
    :rtype: PyTessBaseAPI
    :raises ConflictError: If no model directory was configured.
    """
    directory = trained_folder(settings, [fast(language)])
    return PyTessBaseAPI(path=str(directory), lang=language)


def layout_engine() -> PyTessBaseAPI:
    """Create an engine for the page layout analysis alone, which reads no trained data and recognises nothing.

    :returns: Tesseract context manager, which takes only a page and an analysis of its layout.
    :rtype: PyTessBaseAPI
    """
    engine = PyTessBaseAPI(init=False)
    engine.InitForAnalysePage()
    return engine


def recognized_symbols(engine: PyTessBaseAPI) -> Iterator[PyResultIterator]:
    """Read only iterator positions for which Tesseract reports a symbol.

    :param engine: OCR engine with a page and optional selection already set.
    :type engine: PyTessBaseAPI
    :returns: Iterator yielding the current symbol, valid until the iterator advances.
    :rtype: Iterator[PyResultIterator]
    """
    if not engine.Recognize() or not (iterator := engine.GetIterator()):
        return
    for item in iterate_level(iterator, SYMBOL_LEVEL):
        # Recognition may succeed on a blank page or reach a non-text block.
        # Empty checks the current level before GetUTF8Text can raise on it.
        if not item.Empty(SYMBOL_LEVEL):
            yield cast('PyResultIterator', item)
