"""The catalogue of processors, found through the entry point group ``bookreviver.processors``.

Plugin discovery is the job of ``app``, the one layer that may see every other, so ``services`` and the plugins know
nothing of how a plugin is found. A built-in plugin and one from an external package are registered the same way, in the
group of their ``pyproject.toml``, and so are indistinguishable here. ``importlib.metadata.entry_points`` lists the
registered names and ``EntryPoint.load`` imports each plugin's class.

A built-in plugin, one under ``bookreviver.plugins``, needs only what the project itself depends on, so one that
cannot be imported is a broken installation and stops the application from starting. A plugin of another package that
cannot be imported, because something it needs is not installed on this machine, is left out with a warning, so the
application offers the processors that can run there. A processor of a pool this process does not serve is left out
too. A key registered under a name that is not the key of its processor is an error, since a recipe would address it by
one name and the version records the other. Two processors of one key, which two packages can register, are an error
that names the classes of both, since a recipe could not tell them apart.
"""

import logging
from importlib.metadata import entry_points
from typing import TYPE_CHECKING

from attrs import frozen

from bookreviver.core.plugins import Processor, ProcessorCatalog

if TYPE_CHECKING:
    from collections.abc import Collection
    from importlib.metadata import EntryPoint

    from bookreviver.domain.processors import WorkerPool
    from bookreviver.ports.processing import ProcessorSettings

# The entry point group the processors are registered in
PROCESSOR_GROUP: str = 'bookreviver.processors'
# The package of the built-in plugins, whose import never fails on an installation the project's dependencies make
BUILT_IN_PACKAGE: str = 'bookreviver.plugins.'

logger = logging.getLogger(__name__)


class EntryPointCatalog(ProcessorCatalog):
    """The processors registered as entry points, loaded once when the catalogue is built."""

    def __init__(
        self,
        *,
        pools: Collection[WorkerPool],
        registered: Collection[EntryPoint] | None = None,
        settings: ProcessorSettings | None = None,
    ) -> None:
        """Load the processors of the given pools.

        :param pools: Pools of workers this process serves; the processors of other pools are left out.
        :type pools: Collection[WorkerPool]
        :param registered: The entry points to load, or None for those of the group ``bookreviver.processors``.
        :type registered: Collection[EntryPoint] | None
        :param settings: What every loaded processor is told about the machine, or None to tell it nothing.
        :type settings: ProcessorSettings | None
        :raises ValueError: If a processor is registered under a name that is not its key, or two under one key.
        :raises TypeError: If an entry point registers something that is not a processor.
        :raises ImportError: If a built-in plugin cannot be imported.
        """
        loaded: list[Processor] = []
        for entry_point in registered if registered is not None else entry_points(group=PROCESSOR_GROUP):
            try:
                processor_class = entry_point.load()
            except ImportError:
                if entry_point.module.startswith(BUILT_IN_PACKAGE):
                    raise
                logger.warning(
                    'The processor %s is not offered, since what it needs is not installed.',
                    entry_point.name,
                    exc_info=True,
                )
                continue

            processor = processor_class()
            if not isinstance(processor, Processor):
                err_msg = f'The entry point {entry_point.name} registers {processor_class}, which is no processor.'
                raise TypeError(err_msg)
            if processor.spec.key != entry_point.name:
                err_msg = f'The entry point {entry_point.name} registers the processor {processor.spec.key}.'
                raise ValueError(err_msg)

            if processor.spec.pool in pools:
                if settings is not None:
                    processor.configure(settings)
                loaded.append(processor)

        super().__init__(loaded)


@frozen(kw_only=True)
class EntryPointCatalogSource:
    """What builds the catalogue of the entry points, a value that a pool process receives to build its own.

    The API process builds its catalogue by calling one source, and the step executor hands the same source to its pool
    processes, so the processors of the two never differ. The source holds plain values, so it is hashable and travels
    to another process by value.

    :ivar pools: Pools of workers the catalogue serves; the processors of other pools are left out.
    :ivar settings: What every loaded processor is told about the machine, or None to tell it nothing.
    """

    pools: frozenset[WorkerPool]
    settings: ProcessorSettings | None = None

    def __call__(self) -> EntryPointCatalog:
        """Load the processors of the pools from the entry points.

        :returns: The catalogue, loaded in the process that calls this.
        :rtype: EntryPointCatalog
        """
        return EntryPointCatalog(pools=self.pools, settings=self.settings)
