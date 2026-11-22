"""The base request and response models every area's models derive from (low-level 3, D14, D16)."""

from datetime import UTC, datetime
from types import NoneType, UnionType
from typing import Annotated, Any, Union, get_args, get_origin

from annotated_types import MaxLen
from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    SerializerFunctionWrapHandler,
    field_serializer,
    field_validator,
)
from pydantic.alias_generators import to_camel
from pydantic_core import PydanticCustomError


def _time_as_text(value: Any) -> Any:
    # Pydantic reads a number as Unix seconds. Strict mode would refuse that, but FastAPI gives the
    # model an already-parsed body, where strict mode also refuses every ISO string.
    if not isinstance(value, str):
        raise PydanticCustomError("time_text", "must be an RFC 3339 time with an offset, as text")
    return value


# A time a client sends: an RFC 3339 string with an offset (standard 03, Field values). A Unix
# number and a time with no offset are refused.
RequestTime = Annotated[AwareDatetime, BeforeValidator(_time_as_text)]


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

    @field_validator("*", check_fields=False)
    @classmethod
    def _no_nul_character(cls, value: Any) -> Any:
        # Postgres refuses a NUL in text, so one would be a 500 at the first insert. One check here
        # covers every request body and every list's query parameters.
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("must not contain a NUL character")
        return value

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

    # No return annotation, on purpose: with `-> Any` Pydantic's serialization schema (the one
    # FastAPI puts in OpenAPI) is empty for every field, and the generated client types each one
    # `unknown`. Without it the schema is the field's own type. The Pydantic maintainers' advice
    # (pydantic #10227; the same fix in FastAPI #10661).
    @field_serializer("*", mode="wrap", when_used="json", check_fields=False)
    def _times_in_utc(self, value: Any, handler: SerializerFunctionWrapHandler):  # type: ignore[no-untyped-def]
        # RFC 3339 in UTC with `Z` (standard 03, Field values); a naive time is taken as UTC.
        if isinstance(value, datetime):
            value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return handler(value)
