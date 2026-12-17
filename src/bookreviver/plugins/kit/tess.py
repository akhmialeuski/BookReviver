"""Local Tesseract LSTM models shared by the geometry, layout and cleanup processors."""

import hashlib
import threading
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal

import httpx
from pydantic import Field
from tesserocr import PyTessBaseAPI

from bookreviver.domain.errors import ConflictError
from bookreviver.plugins.kit.base import Params

if TYPE_CHECKING:
    from bookreviver.ports.processing import ProcessorSettings

REVISION = '87416418657359cb625c412a48b6e1d6d41c29bd'
DIGESTS = {
    'rus': 'e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225',
    'eng': '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2',
    'bel': '9c6668a0b202f3dcfe074b64620d108e1902ca7498a40b5a11b4a3da6112d58f',
    'ukr': 'd59e53e2bded32f4445f124b4b00240fcac7e8044c003ab822ccb94f0b3db59b',
}
TESSDATA_DIR: str = 'tessdata'
NOT_CONFIGURED: str = 'Tesseract requires a configured model directory.'
_DOWNLOAD = threading.Lock()


class LanguageParams(Params):
    """Select a trained language model. A page is never uploaded."""

    language: Literal['rus', 'eng', 'bel', 'ukr'] = Field(
        default='rus', title='Language', description='Local Tesseract model. Downloaded once on first use.'
    )


@lru_cache
def _model(directory: Path, language: str) -> Path:
    """Verify a pinned model once per process, installing it atomically if necessary.

    :param directory: Model folder.
    :type directory: Path
    :param language: Validated language code.
    :type language: str
    :returns: Directory containing the trained data.
    :rtype: Path
    :raises ConflictError: If downloading or verification fails.
    """
    target = directory / f'{language}.traineddata'
    url = f'https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{REVISION}/{target.name}'
    with _DOWNLOAD:
        try:
            _install(target, url, DIGESTS[language])
        except (OSError, httpx.HTTPError) as error:
            message = f'Cannot load {target.name}: {error}'
            raise ConflictError(message) from error
    return directory


def _install(target: Path, url: str, digest: str) -> None:
    """Publish only complete, verified models.

    :param target: Local trained data.
    :type target: Path
    :param url: Pinned upstream artifact.
    :type url: str
    :param digest: Expected SHA-256 digest.
    :type digest: str
    :raises ConflictError: If the artifact differs from the pinned model.
    """
    present = target.is_file()
    content = target.read_bytes() if present else httpx.get(url, follow_redirects=True).raise_for_status().content
    if hashlib.sha256(content).hexdigest() != digest:
        message = f'Unexpected checksum for {target.name}.'
        raise ConflictError(message)
    if not present:
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as temporary:
            part = Path(temporary) / target.name
            part.write_bytes(content)
            part.replace(target)


def install_languages(settings: ProcessorSettings | None) -> None:
    """Download the model of every language a step can choose, so OCR later runs without the network.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :raises ConflictError: If no model directory was configured, or a model cannot be downloaded or verified.
    """
    for language in DIGESTS:
        _model(_directory(settings), language)


def _directory(settings: ProcessorSettings | None) -> Path:
    """Find the folder of the trained data in the models directory of the settings.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :returns: The folder of the trained data.
    :rtype: Path
    :raises ConflictError: If no model directory was configured.
    """
    if settings is None:
        raise ConflictError(NOT_CONFIGURED)
    return settings.models_dir / TESSDATA_DIR


def tesseract(settings: ProcessorSettings | None, language: str) -> PyTessBaseAPI:
    """Create an isolated OCR engine so concurrent workers never share adaptive page state.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :param language: Trained language code.
    :type language: str
    :returns: Tesseract context manager.
    :rtype: PyTessBaseAPI
    :raises ConflictError: If no model directory was configured.
    """
    directory = _model(_directory(settings), language)
    return PyTessBaseAPI(path=str(directory), lang=language)
