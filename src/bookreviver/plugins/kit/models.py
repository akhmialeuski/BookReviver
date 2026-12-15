"""Pinned model downloads shared by OCR and layout."""

import hashlib
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from bookreviver.domain.errors import ConflictError

_DOWNLOAD = threading.Lock()
DOWNLOAD_TIMEOUT_S = 120.0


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

    :param target: Local trained data.
    :type target: Path
    :param url: Pinned upstream artifact.
    :type url: str
    :param digest: Expected SHA-256 digest.
    :type digest: str
    :raises ConflictError: If the artifact differs from the pinned model.
    """
    if target.is_file():
        with target.open('rb') as model:
            if hashlib.file_digest(model, 'sha256').hexdigest() == digest:
                return
        message = f'Unexpected checksum for {target.name}.'
        raise ConflictError(message)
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
            message = f'Unexpected checksum for {target.name}.'
            raise ConflictError(message)
        part.replace(target)
