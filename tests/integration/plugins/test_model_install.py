"""Verify pinned artifacts without relying on a remote host or installed language packs."""

import hashlib
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from bookreviver.domain.errors import ConflictError
from bookreviver.plugins.kit.models import install_model

ARTIFACT = b'published model'
DIGEST = hashlib.sha256(ARTIFACT).hexdigest()
URL = 'https://models.example.invalid/weights'
STREAM = 'bookreviver.plugins.kit.models.httpx.stream'
FILENAME = 'weights.onnx'


class TestInstallModel:
    """Check digest validation on both cache hits and fresh downloads."""

    def test_publish_and_reuse(self, tmp_path: Path) -> None:
        """Only the first request may fetch bytes, and a file of another digest is fetched again.

        :param tmp_path: Temporary model directory.
        :type tmp_path: Path
        """
        target = tmp_path / FILENAME
        response = httpx.Response(httpx.codes.OK, request=httpx.Request('GET', URL), content=ARTIFACT)
        with patch(STREAM) as stream:
            stream.return_value.__enter__.return_value = response
            install_model(target=target, url=URL, digest=DIGEST)
            assert target.read_bytes() == ARTIFACT
            install_model(target=target, url=URL, digest=DIGEST)
            stream.assert_called_once()

            target.write_bytes(ARTIFACT[:-1])
            install_model(target=target, url=URL, digest=DIGEST)

            assert target.read_bytes() == ARTIFACT
            assert stream.call_count == 2

    @pytest.mark.parametrize('status', [httpx.codes.OK, httpx.codes.NOT_FOUND])
    def test_failed_download_leaves_no_partial_file(self, tmp_path: Path, status: int) -> None:
        """Reject both an incomplete response and a missing model before publishing.

        :param tmp_path: Temporary model directory.
        :type tmp_path: Path
        :param status: Upstream response status.
        :type status: int
        """
        response = httpx.Response(status, request=httpx.Request('GET', URL), content=ARTIFACT[:-1])
        with patch(STREAM) as stream:
            stream.return_value.__enter__.return_value = response
            with pytest.raises(ConflictError, match=FILENAME):
                install_model(target=tmp_path / FILENAME, url=URL, digest=DIGEST)
        assert not list(tmp_path.iterdir())
