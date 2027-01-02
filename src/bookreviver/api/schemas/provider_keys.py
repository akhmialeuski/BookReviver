"""Schemas of the keys of the cloud providers of models that the signed-in account saves.

An answer says of every provider whether the account saved a key of it, and never holds a key. The body of a save holds
the key as a secret, which the schema of the API marks as one that is written and never read.
"""

from bookreviver.api.schemas.base import RequestModel, ResponseModel
from bookreviver.api.schemas.types import ProviderKey
from bookreviver.domain.processors import ModelProvider


class ProviderKeyStateSchema(ResponseModel):
    """What the account sees of one cloud provider.

    :ivar provider: The provider.
    :ivar label: Name of the provider the interface shows.
    :ivar saved: Whether the account saved a key of the provider.
    """

    provider: ModelProvider
    label: str
    saved: bool


class ProviderKeyBody(RequestModel):
    """The key of a provider to save, in place of the one saved before.

    :ivar key: The key of the API the provider issued.
    """

    key: ProviderKey
