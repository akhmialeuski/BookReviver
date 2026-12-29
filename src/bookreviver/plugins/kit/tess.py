"""Local Tesseract LSTM models shared by the geometry, layout and cleanup processors."""

from functools import lru_cache
from typing import TYPE_CHECKING, Annotated, cast

from pydantic import Field
from tesserocr import RIL, PyTessBaseAPI, iterate_level

from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.kit.base import Params, labelled
from bookreviver.plugins.kit.models import install_model, models_dir

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from tesserocr import PyResultIterator

    from bookreviver.ports.processing import ProcessorSettings

SYMBOL_LEVEL = cast('RIL', RIL.SYMBOL)
LINE_LEVEL = cast('RIL', RIL.TEXTLINE)
BLOCK_LEVEL = cast('RIL', RIL.BLOCK)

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


class LanguageParams(Params):
    """Select a trained language model. A page is never uploaded.

    :ivar language: The language of the text, which names the model Tesseract reads it with.
    """

    language: Annotated[OcrLanguage, labelled(OcrLanguage)] = Field(
        default=OcrLanguage.RUS, title='Language', description='Local Tesseract model. Downloaded once on first use.'
    )


@lru_cache
def install_language(directory: Path, language: OcrLanguage) -> Path:
    """Verify a pinned model once per process, installing it atomically if necessary.

    :param directory: Model folder.
    :type directory: Path
    :param language: Language of the model.
    :type language: OcrLanguage
    :returns: Directory containing the trained data.
    :rtype: Path
    :raises ConflictError: If downloading or verification fails.
    """
    target = directory / f'{language}{TRAINED_DATA_SUFFIX}'
    url = f'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{REVISION}/{target.name}'
    install_model(target, url, DIGESTS[language])
    return directory


def install_languages(settings: ProcessorSettings | None) -> None:
    """Download the model of every language a step can choose, so OCR later runs without the network.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: If no model directory was configured, or a model cannot be downloaded or verified.
    """
    for language in DIGESTS:
        install_trained_data(settings, language)


def install_trained_data(settings: ProcessorSettings | None, language: OcrLanguage) -> None:
    """Download the model of one language, for a step that reads its text in that language alone.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :param language: Language of the model.
    :type language: OcrLanguage
    :raises ConflictError: If no model directory was configured, or the model cannot be downloaded or verified.
    """
    install_language(directory=_directory(settings), language=language)


def _directory(settings: ProcessorSettings | None) -> Path:
    """Find the folder of the trained data in the models directory of the settings.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :returns: The folder of the trained data.
    :rtype: Path
    :raises ConflictError: If no model directory was configured.
    """
    return models_dir(settings) / TESSDATA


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
    directory = install_language(directory=_directory(settings), language=language)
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
