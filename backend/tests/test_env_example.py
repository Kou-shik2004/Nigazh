"""`.env.example` lists every variable the settings classes read, and nothing else (D20)."""

import re
from dataclasses import fields
from pathlib import Path

from pydantic import BaseModel
from pydantic_settings import BaseSettings

from src.core import config

ENV_EXAMPLE = Path(__file__).resolve().parent.parent.parent / ".env.example"


def names_in_file(text: str) -> set[str]:
    return set(re.findall(r"^(CONCERT_[A-Z0-9_]+)=", text, flags=re.MULTILINE))


def names_of(model: type[BaseModel], prefix: str) -> set[str]:
    names: set[str] = set()
    for name, field in model.model_fields.items():
        annotation = field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            names |= names_of(annotation, f"{prefix}{name.upper()}__")
        else:
            names.add(f"{prefix}{name.upper()}")
    return names


def names_in_settings() -> set[str]:
    names: set[str] = set()
    # Every class in Settings, and the migration user's, which only `alembic` reads.
    areas = [item.type for item in fields(config.Settings)] + [config.MigrationSettings]
    for area in areas:
        assert isinstance(area, type) and issubclass(area, BaseSettings)
        names |= names_of(area, area.model_config["env_prefix"])
    return names


def test_env_example_matches_the_settings_classes() -> None:
    in_file = names_in_file(ENV_EXAMPLE.read_text())
    in_settings = names_in_settings()

    assert in_file - in_settings == set(), "listed in .env.example but read by no settings class"
    assert in_settings - in_file == set(), "read by a settings class but missing in .env.example"


def test_the_comparison_reads_the_known_core_names() -> None:
    # A worked example, so a broken name builder cannot pass the test above by returning nothing.
    assert {
        "CONCERT_CORE_ENVIRONMENT",
        "CONCERT_CORE_RELEASE",
        "CONCERT_CORE_PORT",
        "CONCERT_CORE_DOCS_ENABLED",
        "CONCERT_CORE_THREAD_POOL_SIZE",
        "CONCERT_CORE_DATABASE_PASSWORD",
        "CONCERT_MIGRATION_DATABASE_PASSWORD",
    } <= names_in_settings()
