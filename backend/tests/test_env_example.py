import re

import pytest
from pydantic import BaseModel

from src.core.config import CoreSettings
from tests.support import ROOT

EXAMPLE = ROOT / ".env.example"


def example_values() -> dict[str, str]:
    values = {}
    for line in EXAMPLE.read_text().splitlines():
        if line and not line.startswith("#"):
            name, _, value = line.partition("=")
            values[name] = value
    return values


def setting_names(model: type[BaseModel], prefix: str) -> set[str]:
    """Every environment variable a settings class reads, nested groups joined with `__`."""
    names = set()
    for field, info in model.model_fields.items():
        annotation = info.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            names |= setting_names(annotation, f"{prefix}{field.upper()}__")
        else:
            names.add(f"{prefix}{field.upper()}")
    return names


def test_env_example_lists_every_setting_and_nothing_else() -> None:
    listed = {name for name in example_values() if name.startswith("CONCERT_")}

    expected = setting_names(CoreSettings, "CONCERT_CORE_")

    assert listed == expected


def test_env_example_values_run_as_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in example_values():
        monkeypatch.delenv(name, raising=False)

    settings = CoreSettings(_env_file=EXAMPLE)

    assert settings.environment == "development"
    assert settings.db.app_user == "concert_app"


def test_production_refuses_the_example_values(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in example_values():
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValueError, match="production check failed"):
        CoreSettings(_env_file=EXAMPLE, environment="production")


def test_the_stores_urls_repeat_the_passwords_compose_gives_the_containers() -> None:
    values = example_values()

    assert f":{values['STORE_PASSWORD']}@" in values["CONCERT_CORE_STORE_URL"]
    assert f":{values['STORE_PASSWORD']}@" in values["CONCERT_CORE_BROKER_URL"]
    assert f":{values['CACHE_PASSWORD']}@" in values["CONCERT_CORE_CACHE_URL"]


def test_every_non_comment_line_is_a_name_equals_value() -> None:
    for line in EXAMPLE.read_text().splitlines():
        assert line == "" or line.startswith("#") or re.fullmatch(r"[A-Z0-9_]+=\S*", line), line
