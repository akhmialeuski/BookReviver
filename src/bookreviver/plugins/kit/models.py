"""Pinned model downloads, the models directory and the sessions of ONNX Runtime, which every model plugin shares."""

import hashlib
import threading
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import httpx
import onnxruntime

from bookreviver.domain.errors import ConflictError

if TYPE_CHECKING:
    from bookreviver.ports.processing import ProcessorSettings

_DOWNLOAD = threading.Lock()
DOWNLOAD_TIMEOUT_S = 120.0
NOT_CONFIGURED: str = 'A step that runs a model needs the models directory of the settings, which it was not given.'
PROVIDERS: tuple[str, ...] = ('CPUExecutionProvider',)
UNKNOWN_MODEL: str = 'The step {key} has no model {name}.'


def install_model(target: Path, url: str, digest: str) -> None:
    """Verify a requested artifact and serialize first use by concurrent workers.

    :param target: Local model.
    :type target: Path
    :param url: Pinned download.
    :type url: str
    :param digest: Expected checksum.
    :type digest: str
    :raises ConflictError: When installation fails.
    """
    with _DOWNLOAD:
        try:
            _install(target, url, digest)
        except (OSError, httpx.HTTPError) as error:
            message = f'Cannot load {target.name}: {error}'
            raise ConflictError(message) from error


def _install(target: Path, url: str, digest: str) -> None:
    """Publish only complete, verified models.

    The name of a file carries no revision, so a file with another digest is the model of an older pin or a damaged
    one, and either is downloaded again and replaced.

    :param target: Local trained data.
    :type target: Path
    :param url: Pinned upstream artifact.
    :type url: str
    :param digest: Expected SHA-256 digest.
    :type digest: str
    :raises ConflictError: If the downloaded artifact differs from the pinned model.
    """
    if target.is_file():
        with target.open('rb') as model:
            if hashlib.file_digest(model, 'sha256').hexdigest() == digest:
                return

    target.parent.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(dir=target.parent) as temporary:
        part = Path(temporary) / target.name
        checksum = hashlib.sha256()

        with (
            httpx.stream('GET', url, follow_redirects=True, timeout=DOWNLOAD_TIMEOUT_S) as response,
            part.open('wb') as output,
        ):
            response.raise_for_status()
            for chunk in response.iter_bytes():
                checksum.update(chunk)
                output.write(chunk)

        if checksum.hexdigest() != digest:
            message = f'Unexpected checksum of the download of {target}, which was left as it was.'
            raise ConflictError(message)

        part.replace(target)


def configured(settings: ProcessorSettings | None) -> ProcessorSettings:
    """Take the settings a processor was configured with, which a processor that runs a model cannot run without.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :returns: The settings.
    :rtype: ProcessorSettings
    :raises ConflictError: If the processor was given no settings.
    """
    if settings is None:
        raise ConflictError(NOT_CONFIGURED)

    return settings


def models_dir(settings: ProcessorSettings | None) -> Path:
    """Find the models directory of the settings a processor was configured with.

    :param settings: Processor installation settings.
    :type settings: ProcessorSettings | None
    :returns: The models directory.
    :rtype: Path
    :raises ConflictError: If the processor was given no settings.
    """
    return configured(settings).models_dir


@lru_cache
def onnx_session(target: Path, url: str, digest: str) -> onnxruntime.InferenceSession:
    """Verify a pinned graph, installing it if it is missing, and open it on the CPU once per process.

    :param target: Where the graph lies in the models directory.
    :type target: Path
    :param url: Pinned download of the graph.
    :type url: str
    :param digest: Expected SHA-256 digest of the graph.
    :type digest: str
    :returns: The inference session of the graph.
    :rtype: onnxruntime.InferenceSession
    :raises ConflictError: If the graph cannot be downloaded or is not the pinned one.
    """
    install_model(target, url, digest)
    return onnxruntime.InferenceSession(str(target), providers=list(PROVIDERS))
