"""Tests for the OpenAPI schema the application publishes, across every router."""

import inspect
import json
import re
from importlib import import_module
from pathlib import Path
from pkgutil import walk_packages
from types import ModuleType
from typing import TYPE_CHECKING

import anyio
import pytest
from delayed_assert import assert_expectations, expect
from fastapi import APIRouter

from bookreviver import core, domain
from bookreviver.api import routers
from bookreviver.app.openapi import SCHEMA_PATH, main

if TYPE_CHECKING:
    from fastapi import FastAPI

pytestmark = pytest.mark.anyio

# Start of the reST parameter fields that route docstrings carry after their form feed
DOCSTRING_FIELD: str = ':param'
DESCRIPTION_KEY: str = 'description'
# The field fastapi-users declares in its account schemas, which the application has no use for
SUPERUSER_FLAG: str = 'is_superuser'
# The path parameters of a stage and of a step, the second of which names the first
STAGE_SEGMENT: str = '{stage}'
STEP_SEGMENT: str = '{step_id}'
# The committed schema, found from the repository root as the command writes it
SCHEMA_FILE: Path = Path(__file__).parents[2] / SCHEMA_PATH
# The suffix of the name of every schema of the API, after the name of what it answers with
SCHEMA_SUFFIX: str = 'Schema'
# A collection of the API answers with one page of its items, whose schema the name of the items is wrapped in
PAGED_SCHEMA = re.compile(r'^(?:Manifest)?Page_(?P<item>\w+)_$')
# A reference of a schema to another, by which an answer names the schema it is
REFERENCE: re.Pattern[str] = re.compile(r'#/components/schemas/(?P<name>\w+)')
# The answers of routes of the book, and the schemas they hold, that are no object of the book: the recipe a profile
# was applied to with the processors it lacked, the file a profile is exported as with the steps written in it, the
# undos a step was given, and the addresses of the images of a page, which the route builds from the request
ANSWERS: frozenset[str] = frozenset(
    {
        'AppliedProfileSchema',
        'ImagePathsSchema',
        'ProfileFileSchema',
        'ProfileFileStep',
        'UndoneSchema',
    }
)
# The packages of the objects of the book, whose names the schemas take
OBJECT_PACKAGES: tuple[ModuleType, ...] = (domain, core)
SUCCESS_PREFIX: str = '2'
# The separators of a path, of the name of a module, and of the words of a module name and of a tag
PATH_SEPARATOR: str = '/'
MODULE_SEPARATOR: str = '.'
MODULE_WORDS: str = '_'
TAG_WORDS: str = '-'
# The name every module of the routers gives the router of its object
ROUTER_ATTRIBUTE: str = 'router'
# The address of the books and of one book, below which lie the objects of its tree
BOOKS_PATH: str = '/api/v1/books'
BOOK_PATH: str = BOOKS_PATH + '/{book_id}'
# The tree of the book: each object by the tag of its router, with the addresses its routes lie below. A path belongs
# to the object of the longest address it lies below
BOOK_TREE: dict[str, tuple[str, ...]] = {
    'books': (BOOKS_PATH,),
    'sources': (BOOK_PATH + '/sources', BOOK_PATH + '/scans'),
    'pages': (BOOK_PATH + '/pages',),
    'pagination': (BOOK_PATH + '/pagination-sections',),
    'stages': (BOOK_PATH + '/stages',),
    'stage-order': (BOOK_PATH + '/stage-order',),
    'places': (BOOK_PATH + '/place',),
    'recipes': (BOOK_PATH + '/stages/{stage}/recipes',),
    'steps': (BOOK_PATH + '/steps',),
    'page-stages': (BOOK_PATH + '/pages/{page_id}/stages',),
    'page-steps': (BOOK_PATH + '/pages/{page_id}/steps',),
    'versions': (BOOK_PATH + '/pages/{page_id}/versions', BOOK_PATH + '/versions'),
    'profiles': (BOOK_PATH + '/recipe-profiles',),
    'editions': (BOOK_PATH + '/editions',),
    'jobs': (BOOK_PATH + '/jobs', BOOK_PATH + '/events'),
}


def object_of(path: str) -> str:
    """Name the object of the tree of the book whose routes a path belongs to.

    :param path: A path of the API below the books.
    :type path: str
    :returns: The tag of the object with the longest address the path lies below.
    :rtype: str
    """
    below = [
        (len(address), tag)
        for tag, addresses in BOOK_TREE.items()
        for address in addresses
        if path == address or path.startswith(address + PATH_SEPARATOR)
    ]
    _, owner = max(below)
    return owner


class TestOperationDescriptions:
    """Tests for the descriptions FastAPI takes from route docstrings."""

    async def test_no_operation_publishes_docstring_fields(self, fx_app: FastAPI) -> None:
        """Verify every route ends its published description at a form feed, before the reST fields of its docstring.

        :param fx_app: The running application with every router included.
        :type fx_app: FastAPI
        """
        leaking = [
            f'{method.upper()} {path}'
            for path, item in fx_app.openapi()['paths'].items()
            for method, operation in item.items()
            if DOCSTRING_FIELD in operation.get(DESCRIPTION_KEY, '')
        ]

        expect(bool(fx_app.openapi()['paths']))
        expect(leaking == [])
        assert_expectations()


class TestPathsOfTheBook:
    """Tests for the paths of the book, which follow the tree of its objects."""

    async def test_no_path_names_the_stage_of_a_step_it_names(self, fx_app: FastAPI) -> None:
        """Verify no path names a stage before a step, since a step is unique in the book and its stage is its own.

        :param fx_app: The running application with every router included.
        :type fx_app: FastAPI
        """
        paths = list(fx_app.openapi()['paths'])
        repeating = [
            path for path in paths if STAGE_SEGMENT in path.partition(STEP_SEGMENT)[0] and STEP_SEGMENT in path
        ]

        expect(any(STEP_SEGMENT in path for path in paths))
        expect(repeating == [])
        assert_expectations()

    async def test_every_route_of_a_book_is_one_action_of_the_object_its_path_addresses(self, fx_app: FastAPI) -> None:
        """Verify each route below the books has one tag, that of the object of the tree its path lies below.

        The tag is the name of the router, so a route that lies in the router of another object fails here.

        :param fx_app: The running application with every router included.
        :type fx_app: FastAPI
        """
        operations = [
            (f'{method.upper()} {path}', operation['tags'], object_of(path))
            for path, item in fx_app.openapi()['paths'].items()
            if path.startswith(BOOKS_PATH)
            for method, operation in item.items()
        ]
        misplaced = [(operation, tags, [owner]) for operation, tags, owner in operations if tags != [owner]]

        expect({owner for _, _, owner in operations} == set(BOOK_TREE))
        expect(misplaced == [])
        assert_expectations()

    def test_every_router_is_named_by_its_object(self) -> None:
        """Verify the router of each module of the routers is tagged with the name of its module, its object."""
        modules = [
            import_module(module.name)
            for module in walk_packages(routers.__path__, routers.__name__ + MODULE_SEPARATOR)
        ]
        tagged = [module for module in modules if isinstance(getattr(module, ROUTER_ATTRIBUTE, None), APIRouter)]
        misnamed = [
            (module.__name__, module.router.tags)
            for module in tagged
            if module.router.tags != [module.__name__.rpartition(MODULE_SEPARATOR)[2].replace(MODULE_WORDS, TAG_WORDS)]
        ]

        expect(len(tagged) > len(BOOK_TREE))
        expect(misnamed == [])
        assert_expectations()


def object_names() -> set[str]:
    """Name every class of the domain and of the book as an object, from which the schemas of the API are mapped.

    :returns: The names of the classes.
    :rtype: set[str]
    """
    modules = [
        import_module(module.name)
        for package in OBJECT_PACKAGES
        for module in walk_packages(package.__path__, package.__name__ + MODULE_SEPARATOR)
    ]
    return {
        name
        for module in modules
        for name, found in inspect.getmembers(module, inspect.isclass)
        if found.__module__ == module.__name__
    }


def reached_from(answers: set[str], schemas: dict[str, object]) -> set[str]:
    """Name the schemas of the answers with every schema they hold, however deep.

    :param answers: The names of the schemas the routes answer with.
    :type answers: set[str]
    :param schemas: Every schema of the application by name, as the OpenAPI components hold them.
    :type schemas: dict[str, object]
    :returns: The names of the answers and of the schemas they nest.
    :rtype: set[str]
    """
    reached: set[str] = set()
    waiting = set(answers)
    while waiting:
        name = waiting.pop()
        reached.add(name)
        nested = {match['name'] for match in REFERENCE.finditer(json.dumps(schemas[name]))}
        waiting |= nested - reached

    return reached


class TestSchemasOfTheBook:
    """Tests for the names of the schemas the routes of a book answer with."""

    async def test_every_answer_of_a_book_is_named_by_its_object(self, fx_app: FastAPI) -> None:
        """Verify each schema a route below the books answers with is named by the object of the book it is mapped from.

        :param fx_app: The running application with every router included.
        :type fx_app: FastAPI
        """
        openapi = fx_app.openapi()
        answers = {
            match['name']
            for path, item in openapi['paths'].items()
            if path.startswith(BOOKS_PATH)
            for operation in item.values()
            for code, response in operation['responses'].items()
            if code.startswith(SUCCESS_PREFIX)
            for match in REFERENCE.finditer(json.dumps(response))
        }

        reached = reached_from(answers, openapi['components']['schemas'])
        items = {paged['item'] if (paged := PAGED_SCHEMA.match(name)) else name for name in reached}
        objects = object_names()
        unnamed = sorted(name for name in items - ANSWERS if name.removesuffix(SCHEMA_SUFFIX) not in objects)

        expect(items >= ANSWERS)
        expect(unnamed == [], unnamed)
        assert_expectations()


class TestAccountSchemas:
    """Tests for the schemas of the accounts, from which the superuser flag of fastapi-users is left out."""

    async def test_no_schema_has_the_superuser_flag(self, fx_app: FastAPI) -> None:
        """Verify no schema of the published API has an ``is_superuser`` property, the account ones included.

        :param fx_app: The running application with every router included.
        :type fx_app: FastAPI
        """
        schemas = fx_app.openapi()['components']['schemas']
        flagged = [name for name, schema in schemas.items() if SUPERUSER_FLAG in schema.get('properties', {})]

        expect({'AccountRead', 'AccountCreate', 'AccountUpdate'} <= schemas.keys())
        expect(flagged == [])
        assert_expectations()


class TestCommittedSchema:
    """Tests for the committed OpenAPI schema, which the frontend client is generated from."""

    async def test_file_equals_the_schema_the_application_publishes(self, fx_app: FastAPI) -> None:
        """Verify the committed file is what ``app.openapi()`` returns, so a route cannot change without it.

        Run ``uv run bookreviver-openapi`` to write the file again after a route or a schema changes.

        :param fx_app: The running application with every router included.
        :type fx_app: FastAPI
        """
        committed = json.loads(await anyio.Path(SCHEMA_FILE).read_text(encoding='utf-8'))

        assert committed == json.loads(json.dumps(fx_app.openapi()))

    async def test_command_writes_the_published_schema_in_the_layout_of_the_file(
        self, fx_app: FastAPI, tmp_path: Path
    ) -> None:
        """Verify the command writes the schema of the application and the committed file's exact text.

        :param fx_app: The running application with every router included.
        :type fx_app: FastAPI
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        target = tmp_path / 'nested' / 'openapi.json'

        main([str(target)])

        written = await anyio.Path(target).read_text(encoding='utf-8')
        expect(json.loads(written) == json.loads(json.dumps(fx_app.openapi())))
        expect(written == await anyio.Path(SCHEMA_FILE).read_text(encoding='utf-8'))
        assert_expectations()
