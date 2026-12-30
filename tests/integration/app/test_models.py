"""Tests for ``bookreviver.app.models``, run on the processors that are installed and a models directory of the test.

A test must not need the network, so the downloads of Tesseract, Heron, SBB and UVDoc are replaced with answers of a few
bytes, and the pinned digests with those of these bytes. The command then loads the real catalogue and every processor
downloads what it needs through its own code, which is what puts the files in their places.
"""

import hashlib
from contextlib import contextmanager
from typing import TYPE_CHECKING

import attrs
import httpx
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.app import models
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.recognition import TextLanguage
from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.cleanup import sbb
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.despeckle import Despeckle
from bookreviver.plugins.geometry import uvdoc
from bookreviver.plugins.geometry.crop import Crop
from bookreviver.plugins.geometry.dewarp import Dewarp
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.plugins.kit import heron, tess
from bookreviver.plugins.kit.numbers import NUMBER_LANGUAGE
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.plugins.recognition import trained as recognition
from bookreviver.plugins.recognition.cloud import CloudReading
from bookreviver.plugins.recognition.local import LocalReading
from bookreviver.plugins.recognition.tesseract import TesseractReading
from bookreviver.ports.processing import ProcessorSettings

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from bookreviver.core.plugins import ModelUser
    from bookreviver.plugins.recognition.reading import TextReader

MODEL_BYTES: bytes = b'a model of a test'
# The bytes of a model of an older pin, which the pinned digest no longer matches
OLD_MODEL_BYTES: bytes = b'a model of an older pin'
LANGUAGE: OcrLanguage = OcrLanguage.RUS
TRAINED_DATA: str = f'{LANGUAGE}.traineddata'
# The fast model the page numbers are read with, which every step of Recognition downloads
NUMBER_DATA: str = f'{NUMBER_LANGUAGE}.traineddata'
UNREACHABLE: str = 'no route'


def answer(url: str) -> httpx.Response:
    """Answer a download the way a server that has the file does.

    :param url: The address that was asked for.
    :type url: str
    :returns: A successful response that holds the bytes of the model.
    :rtype: httpx.Response
    """
    return httpx.Response(httpx.codes.OK, content=MODEL_BYTES, request=httpx.Request('GET', url))


@contextmanager
def fake_stream(_method: str, url: str, **_kwargs: object) -> Iterator[httpx.Response]:
    """Stand in for ``httpx.stream``.

    :param _method: The method of the request.
    :type _method: str
    :param url: The address that was asked for.
    :type url: str
    :param _kwargs: Keyword arguments of the call.
    :type _kwargs: object
    :returns: Iterator yielding the answer of a server that has the file.
    :rtype: Iterator[httpx.Response]
    """
    yield answer(url)


def refuse(*_args: object, **_kwargs: object) -> None:
    """Fail as a server that cannot be reached does.

    :param _args: Arguments of the call.
    :type _args: object
    :param _kwargs: Keyword arguments of the call.
    :type _kwargs: object
    :raises httpx.ConnectError: Always.
    """
    raise httpx.ConnectError(UNREACHABLE)


@pytest.fixture
def fx_pinned_test_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin two Tesseract languages, the files of Recognition, Heron, SBB and UVDoc to the digest of the fake downloads.

    :param monkeypatch: Fixture that replaces the pins.
    :type monkeypatch: pytest.MonkeyPatch
    """
    digest = hashlib.sha256(MODEL_BYTES).hexdigest()
    monkeypatch.setattr(tess, 'DIGESTS', dict.fromkeys((LANGUAGE, NUMBER_LANGUAGE), digest))
    monkeypatch.setattr(
        recognition, 'TRAINED', {code: attrs.evolve(file, digest=digest) for code, file in recognition.TRAINED.items()}
    )
    monkeypatch.setattr(heron, 'DIGEST', digest)
    monkeypatch.setattr(sbb, 'DIGEST', digest)
    monkeypatch.setattr(uvdoc, 'MODEL_FILES', tuple(attrs.evolve(file, sha256=digest) for file in uvdoc.MODEL_FILES))


@pytest.mark.usefixtures('fx_pinned_test_models')
def test_every_processor_downloads_its_models_into_the_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the command puts the trained data of Tesseract, of Recognition and the other models into the directory.

    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the downloads.
    :type monkeypatch: pytest.MonkeyPatch
    """
    monkeypatch.setattr(httpx, 'stream', fake_stream)
    models.main([str(tmp_path)])
    expect((tmp_path / tess.TESSDATA / TRAINED_DATA).read_bytes() == MODEL_BYTES)
    for name in (heron.MODEL_NAME, sbb.MODEL_NAME, *(file.name for file in uvdoc.MODEL_FILES)):
        expect((tmp_path / name).read_bytes() == MODEL_BYTES)
    for file in recognition.TRAINED.values():
        expect(file.target(tmp_path).read_bytes() == MODEL_BYTES)
    assert_expectations()


@pytest.mark.usefixtures('fx_pinned_test_models')
def test_a_model_that_cannot_be_downloaded_stops_the_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a download that fails stops the command with an error that names the file, and leaves no file behind.

    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the downloads.
    :type monkeypatch: pytest.MonkeyPatch
    """
    monkeypatch.setattr(httpx, 'stream', refuse)
    with pytest.raises(ConflictError, match=r'\.traineddata|\.onnx'):
        models.main([str(tmp_path)])
    assert not [path for path in tmp_path.rglob('*') if path.is_file()]


@pytest.mark.usefixtures('fx_pinned_test_models')
def test_a_model_that_is_already_there_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a file that has its pinned digest is checked and kept, with nothing downloaded again.

    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the downloads.
    :type monkeypatch: pytest.MonkeyPatch
    """
    trained = tmp_path / tess.TESSDATA / TRAINED_DATA
    trained.parent.mkdir()
    trained.write_bytes(MODEL_BYTES)
    (tmp_path / tess.TESSDATA / NUMBER_DATA).write_bytes(MODEL_BYTES)

    for name in (heron.MODEL_NAME, sbb.MODEL_NAME, *(file.name for file in uvdoc.MODEL_FILES)):
        (tmp_path / name).write_bytes(MODEL_BYTES)
    for file in recognition.TRAINED.values():
        file.target(tmp_path).parent.mkdir(exist_ok=True)
        file.target(tmp_path).write_bytes(MODEL_BYTES)

    monkeypatch.setattr(httpx, 'stream', refuse)
    models.main([str(tmp_path)])

    assert trained.read_bytes() == MODEL_BYTES


@pytest.mark.usefixtures('fx_pinned_test_models')
def test_a_model_of_another_pin_is_downloaded_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a file whose digest is not the pinned one, as an older pin or a damaged file leaves, is replaced.

    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the downloads.
    :type monkeypatch: pytest.MonkeyPatch
    """
    trained = tmp_path / tess.TESSDATA / TRAINED_DATA
    trained.parent.mkdir()
    stale = [trained, *(tmp_path / name for name in (heron.MODEL_NAME, sbb.MODEL_NAME))]
    for path in stale:
        path.write_bytes(OLD_MODEL_BYTES)

    monkeypatch.setattr(httpx, 'stream', fake_stream)
    models.main([str(tmp_path)])

    assert [path.read_bytes() for path in stale] == [MODEL_BYTES] * len(stale)


def test_a_model_with_another_digest_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a downloaded file whose digest is not the pinned one is refused and never published.

    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the download.
    :type monkeypatch: pytest.MonkeyPatch
    """
    monkeypatch.setattr(httpx, 'stream', fake_stream)
    with pytest.raises(ConflictError, match=f'Unexpected checksum.*{TRAINED_DATA}'):
        tess.install_languages(ProcessorSettings(models_dir=tmp_path))
    assert not (tmp_path / tess.TESSDATA / TRAINED_DATA).exists()


@pytest.mark.parametrize(
    'processor',
    [Binarize(), Crop(), Despeckle(), Dewarp(), Layout(), TextSize()],
    ids=['binarize', 'crop', 'despeckle', 'dewarp', 'layout', 'text_size'],
)
def test_a_processor_given_no_settings_refuses_to_download(processor: ModelUser) -> None:
    """Verify a processor that was not told where the models are refuses to download them with a message.

    :param processor: A processor that needs a model and was never configured.
    :type processor: ModelUser
    """
    with pytest.raises(ConflictError, match='model'):
        processor.install_models()


@pytest.mark.usefixtures('fx_pinned_test_models')
def test_the_layout_step_installs_heron_and_the_data_of_the_page_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the layout step downloads the Heron model and the trained data its page numbers are read with.

    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the downloads.
    :type monkeypatch: pytest.MonkeyPatch
    """
    monkeypatch.setattr(httpx, 'stream', fake_stream)
    processor = Layout()
    processor.configure(ProcessorSettings(models_dir=tmp_path))

    processor.install_models()

    expect((tmp_path / heron.MODEL_NAME).read_bytes() == MODEL_BYTES)
    expect((tmp_path / tess.TESSDATA / NUMBER_DATA).read_bytes() == MODEL_BYTES)
    assert_expectations()


@pytest.mark.usefixtures('fx_pinned_test_models')
@pytest.mark.parametrize(
    'processor',
    [TesseractReading(), CloudReading(), LocalReading()],
    ids=['tesseract', 'cloud', 'local'],
)
def test_a_step_of_recognition_installs_what_it_reads_the_lines_and_the_page_numbers_with(
    processor: TextReader, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a step of Recognition downloads the trained data of its languages and of the page numbers.

    :param processor: A step of Recognition.
    :type processor: TextReader
    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the downloads.
    :type monkeypatch: pytest.MonkeyPatch
    """
    monkeypatch.setattr(httpx, 'stream', fake_stream)
    processor.configure(ProcessorSettings(models_dir=tmp_path))

    processor.install_models()

    expect((tmp_path / tess.TESSDATA / NUMBER_DATA).read_bytes() == MODEL_BYTES)
    for file in recognition.TRAINED.values():
        expect(file.target(tmp_path).read_bytes() == MODEL_BYTES)
    assert_expectations()


@pytest.mark.usefixtures('fx_pinned_test_models')
def test_a_language_removed_after_its_install_is_downloaded_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify an install the user asks for looks at the disk, though the process verified the file before.

    :param tmp_path: Temporary directory of the test, which is the models directory.
    :type tmp_path: Path
    :param monkeypatch: Fixture that replaces the downloads.
    :type monkeypatch: pytest.MonkeyPatch
    """
    monkeypatch.setattr(httpx, 'stream', fake_stream)
    reader = TesseractReading()
    reader.configure(ProcessorSettings(models_dir=tmp_path))
    [target] = (file.target(tmp_path) for file in recognition.files_of(TextLanguage.PRE_REFORM_RUSSIAN))

    reader.install_model(TextLanguage.PRE_REFORM_RUSSIAN, lambda _done, _total: None)
    target.unlink()
    reader.install_model(TextLanguage.PRE_REFORM_RUSSIAN, lambda _done, _total: None)

    assert target.read_bytes() == MODEL_BYTES
