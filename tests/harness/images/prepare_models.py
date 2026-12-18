"""Provision the verified model files used by integration tests before pytest collection."""

from bookreviver.app.settings import ProcessingSettings
from bookreviver.plugins.cleanup import sbb
from bookreviver.plugins.geometry import uvdoc
from bookreviver.plugins.kit import heron, tess
from bookreviver.plugins.kit.models import install_model

TEST_LANGUAGE = 'rus'


def prepare_models() -> None:
    """Reuse each processor's revision and SHA-256 manifest without loading inference sessions.

    :raises ConflictError: If an artifact cannot be downloaded or fails integrity verification.
    """
    directory = ProcessingSettings().models_dir.resolve()
    tess.install_language(directory=directory / tess.TESSDATA, language=TEST_LANGUAGE)
    install_model(target=directory / heron.MODEL_NAME, url=heron.URL, digest=heron.DIGEST)
    install_model(target=directory / sbb.MODEL_NAME, url=sbb.URL, digest=sbb.DIGEST)
    for part in uvdoc.MODEL_FILES:
        url = uvdoc.MODEL_URL.format(revision=uvdoc.MODEL_REVISION, name=part.name)
        install_model(target=directory / part.name, url=url, digest=part.sha256)


if __name__ == '__main__':
    prepare_models()
