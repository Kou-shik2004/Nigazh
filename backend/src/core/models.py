"""Base models: camelCase JSON, UTC datetimes, and the rules every request and response follows
(D14)."""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, field_serializer
from pydantic.alias_generators import to_camel


class CustomModel(BaseModel):
    """JSON keys are camelCase by one alias setting; Python and SQL stay snake_case."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    @field_serializer("*", when_used="json", check_fields=False)
    def _datetimes(self, value: Any) -> Any:
        if isinstance(value, datetime):
            value = value if value.tzinfo else value.replace(tzinfo=UTC)
            return value.strftime("%Y-%m-%dT%H:%M:%S%z")
        return value


class RequestModel(CustomModel):
    """Strings are trimmed. An unknown field is refused, so a client cannot set a protected one
    (C3)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class ResponseModel(CustomModel):
    """A field with no default is required in the OpenAPI document, so the generated client has no
    `field?:`."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)
