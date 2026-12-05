"""Recursive immutability for structured domain data with Pydantic serialization."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, JsonValue, PlainSerializer


def freeze_value(value: Any) -> Any:
    """Deep-copy mappings and arrays into read-only equivalents, leaving models intact."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze_value(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(freeze_value(item) for item in value)
    return value


def thaw_value(value: Any) -> Any:
    """Create ordinary dictionaries and lists only at the serialization boundary."""
    if isinstance(value, Mapping):
        return {key: thaw_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_value(item) for item in value]
    return value


FrozenJsonObject = Annotated[
    Mapping[str, JsonValue],
    BeforeValidator(thaw_value),
    AfterValidator(freeze_value),
    PlainSerializer(thaw_value, return_type=dict[str, JsonValue]),
]
