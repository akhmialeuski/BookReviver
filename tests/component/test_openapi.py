"""Tests for the OpenAPI schema the application publishes, across every router."""

import json
from pathlib import Path
from typing import TYPE_CHECKING

import anyio
import pytest
from delayed_assert import assert_expectations, expect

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
