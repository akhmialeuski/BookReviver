"""Keep the keys of the cloud providers each account saves.

The table ``provider_keys`` holds one key for each account and provider, encrypted by the repository that writes it.
Its primary key begins with the account, so the keys of an account are read through it with no index of their own, and
the key to ``user`` deletes the keys with their account. The settings of the server held the keys before, and this
revision moves none of them, since no release kept a key there. The downgrade drops the table with its keys.

Revision ID: 1492ff3d5da3
Revises: cb21262f1e2e
Create Date: 2026-12-25 19:46:24.333980
"""

import warnings
from typing import TYPE_CHECKING, Final

import advanced_alchemy.types.guid
import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = ('data_downgrades', 'data_upgrades', 'downgrade', 'schema_downgrades', 'schema_upgrades', 'upgrade')

# Revision identifiers, used by Alembic
revision: str = '1492ff3d5da3'
down_revision: str | Sequence[str] | None = 'cb21262f1e2e'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROVIDER_KEYS: Final = 'provider_keys'
ACCOUNT_ID: Final = 'account_id'
PROVIDER: Final = 'provider'
# The values of ``ModelProvider`` at this revision, which the check of the column of the provider allows
PROVIDERS: Final = ('google', 'anthropic', 'openai')


def upgrade() -> None:
    """Change the schema, then the data, in the transaction of the migration, which commits or rolls back whole."""
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=UserWarning)
        schema_upgrades()
        data_upgrades()


def downgrade() -> None:
    """Revert the data, then the schema, in the transaction of the migration, which commits or rolls back whole."""
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=UserWarning)
        data_downgrades()
        schema_downgrades()


def schema_upgrades() -> None:
    """Change the schema to this revision, with the table of the keys of the providers."""
    op.create_table(
        PROVIDER_KEYS,
        sa.Column(ACCOUNT_ID, advanced_alchemy.types.guid.GUID(length=16), nullable=False),
        sa.Column(
            PROVIDER,
            sa.Enum(*PROVIDERS, name='modelprovider', native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column('sealed_key', sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            [ACCOUNT_ID], ['user.id'], name=op.f('fk_provider_keys_account_id_user'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint(ACCOUNT_ID, PROVIDER, name=op.f('pk_provider_keys')),
    )


def schema_downgrades() -> None:
    """Change the schema back to the previous revision, without the table of the keys of the providers."""
    op.drop_table(PROVIDER_KEYS)


def data_upgrades() -> None:
    """Change the rows the schema change affects, after it."""


def data_downgrades() -> None:
    """Change the rows back, before the schema change is reverted."""
