"""The ``bookreviver-models`` command: download the models of every installed processor into the models directory.

A processor downloads a model it lacks the first time a step needs it. This command fetches them all at once, so a
machine that will work offline, or the CI that runs the tests of the models, has them in place. It reads the models
directory from the argument or the default of ``ProcessingSettings``, since the whole ``Settings`` would demand the
signing secret, which the command has no use for. A file that is already there is kept.
"""

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from bookreviver.app.plugins import EntryPointCatalogSource
from bookreviver.app.settings import ProcessingSettings
from bookreviver.core.plugins import ModelUser
from bookreviver.domain.processors import WorkerPool
from bookreviver.ports.processing import ProcessorSettings

if TYPE_CHECKING:
    from collections.abc import Sequence


def install_models(directory: Path) -> None:
    """Have every installed processor of every pool that runs models download them into the directory.

    :param directory: The models directory.
    :type directory: Path
    :raises ConflictError: If a model cannot be downloaded or is not the one that is expected.
    """
    source = EntryPointCatalogSource(
        pools=frozenset(WorkerPool), settings=ProcessorSettings(models_dir=directory.resolve())
    )
    catalog = source()
    for spec in catalog.specs():
        processor = catalog.get(spec.key)
        if isinstance(processor, ModelUser):
            processor.install_models()


def main(argv: Sequence[str] | None = None) -> None:
    """Download the models of every installed processor, into ``data/models`` unless another directory is given.

    :param argv: Command line arguments, or None for those of the process.
    :type argv: Sequence[str] | None
    """
    parser = argparse.ArgumentParser(prog='bookreviver-models', description=main.__doc__)
    parser.add_argument(
        'directory',
        nargs='?',
        type=Path,
        default=ProcessingSettings().models_dir,
        help='models directory, which must be the one the settings of the application name',
    )
    install_models(Path(parser.parse_args(argv).directory))
