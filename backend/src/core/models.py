"""The base request and response models every area's models derive from (low-level 3, D14, D16)."""

from datetime import UTC, datetime
from types import NoneType, UnionType
from typing import Any, Union, get_args, get_origin

from annotated_types import MaxLen
from pydantic import BaseModel, ConfigDict, SerializerFunctionWrapHandler, field_serializer
from pydantic.alias_generators import to_camel


def _is_text(annotation: Any) -> bool:
    """`str`, or `str | None`."""
    if annotation is str:
        return True
    if get_origin(annotation) in (Union, UnionType):
        return set(get_args(annotation)) == {str, NoneType}
    return False


class RequestModel(BaseModel):
    """What a client sends: camelCase JSON, trimmed strings, no unknown fields (C3)."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        # Trimming is true for every valid input (standard 02).
        str_strip_whitespace=True,
        # A client cannot set a field the model does not name (`role`, `status`, `price`).
        extra="forbid",
    )

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        """Every request string has a maximum length (standard 04, Resource limits): a model that
        forgets one fails when it is defined, not in production."""
        super().__pydantic_init_subclass__(**kwargs)
        for name, field in cls.model_fields.items():
            bounded = any(isinstance(item, MaxLen) for item in field.metadata)
            if _is_text(field.annotation) and not bounded:
                raise TypeError(f"{cls.__name__}.{name}: a request string needs a max_length")


class ResponseModel(BaseModel):
    """What the API answers: camelCase JSON, times in UTC (standard 03)."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        serialize_by_alias=True,
        # A default would make the generated TypeScript field optional (`fastapi/api.md`).
        json_schema_serialization_defaults_required=True,
    )

    @field_serializer("*", mode="wrap", when_used="json", check_fields=False)
    def _times_in_utc(self, value: Any, handler: SerializerFunctionWrapHandler) -> Any:
        # RFC 3339 in UTC with `Z` (standard 03, Field values); a naive time is taken as UTC.
        if isinstance(value, datetime):
            value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return handler(value)
