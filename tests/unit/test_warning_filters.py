"""Tests for the warning filters of the suite, which ``filterwarnings`` in ``pyproject.toml`` sets around every test.

A warning is raised with ``warnings.warn_explicit``, which names the module it comes from, so a test stands in for a
dependency without importing it. ``pytest.warns`` would record the warning under filters of its own, so the tests
catch the error that the filters of the suite make of it.
"""

import warnings

import pytest
from sqlalchemy.exc import SADeprecationWarning

# A module of a dependency that has no exception of its own in the filters
OTHER_DEPENDENCY: str = 'some_dependency.module'
DECLARATIVE_MIXIN_MESSAGE: str = (
    'The declarative_mixin decorator was used only by the now removed mypy plugin so it has no longer any use and can '
    'be safely removed. (deprecated since: 2.1)'
)
ADVANCED_ALCHEMY_MIXIN: str = 'advanced_alchemy.mixins.uuid'
ISCOROUTINEFUNCTION_MESSAGE: str = (
    "'asyncio.iscoroutinefunction' is deprecated and slated for removal in Python 3.16; use "
    'inspect.iscoroutinefunction() instead'
)
SLOWAPI_EXTENSION: str = 'slowapi.extension'


def warn_from(module: str, message: str, category: type[Warning]) -> None:
    """Raise a warning as though the code of a module had raised it.

    :param module: Name of the module the warning comes from.
    :type module: str
    :param message: Text of the warning.
    :type message: str
    :param category: Class of the warning.
    :type category: type[Warning]
    """
    warnings.warn_explicit(message, category, filename=f'{module}.py', lineno=1, module=module)


class TestDeprecationFilters:
    """Tests for the filters of deprecation warnings."""

    @pytest.mark.parametrize('category', [DeprecationWarning, PendingDeprecationWarning, FutureWarning])
    @pytest.mark.parametrize('module', ['bookreviver.services.pages', OTHER_DEPENDENCY])
    def test_a_deprecation_from_the_project_or_a_dependency_fails_the_test(
        self, module: str, category: type[Warning]
    ) -> None:
        """Verify a deprecation is an error wherever it comes from, so a call to a removed API is found when made.

        :param module: Name of the module the deprecation comes from.
        :type module: str
        :param category: Class of the warning that announces the removal or the change.
        :type category: type[Warning]
        """
        with pytest.raises(category):
            warn_from(module, 'deprecated', category)

    @pytest.mark.parametrize(
        ('module', 'message', 'category'),
        [
            (OTHER_DEPENDENCY, DECLARATIVE_MIXIN_MESSAGE, SADeprecationWarning),
            (ADVANCED_ALCHEMY_MIXIN, 'Another deprecation of the mixins', SADeprecationWarning),
            (OTHER_DEPENDENCY, ISCOROUTINEFUNCTION_MESSAGE, DeprecationWarning),
            (SLOWAPI_EXTENSION, 'Another deprecation of slowapi', DeprecationWarning),
        ],
        ids=[
            'declarative-mixin-from-another-module',
            'another-message-from-advanced-alchemy',
            'iscoroutinefunction-from-another-module',
            'another-message-from-slowapi',
        ],
    )
    def test_an_exception_lets_through_only_its_message_from_its_module(
        self, module: str, message: str, category: type[Warning]
    ) -> None:
        """Verify an exception lets through one warning of one dependency, and its message or module alone fails.

        :param module: Name of the module the warning comes from.
        :type module: str
        :param message: Text of the warning.
        :type message: str
        :param category: Class of the warning.
        :type category: type[Warning]
        """
        with pytest.raises(category):
            warn_from(module, message, category)

    @pytest.mark.parametrize(
        ('module', 'message', 'category'),
        [
            (ADVANCED_ALCHEMY_MIXIN, DECLARATIVE_MIXIN_MESSAGE, SADeprecationWarning),
            (SLOWAPI_EXTENSION, ISCOROUTINEFUNCTION_MESSAGE, DeprecationWarning),
        ],
        ids=['advanced-alchemy-declarative-mixin', 'slowapi-iscoroutinefunction'],
    )
    def test_a_deprecation_only_its_dependency_can_remove_passes(
        self, module: str, message: str, category: type[Warning]
    ) -> None:
        """Verify each exception of the filters lets its one warning through, as the dependency raises it.

        :param module: Name of the module of the dependency that raises the warning.
        :type module: str
        :param message: Text of the warning.
        :type message: str
        :param category: Class of the warning.
        :type category: type[Warning]
        """
        warn_from(module, message, category)
