"""`python -m src.openapi <path>` writes the OpenAPI document the frontend client is generated from.

`/api/openapi.json` is hidden in production (low-level 2), so the frontend's CI cannot read the
document from a server: it comes from this command, run in the backend image (frontend design 10,
E14).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.support import settings_env

BACKEND = Path(__file__).resolve().parent.parent


def export(target: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run the command with only the given settings (the machine's `CONCERT_` ones are removed)."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}
    return subprocess.run(
        [sys.executable, "-m", "src.openapi", str(target)],
        cwd=BACKEND,
        env=base | (settings_env() if env is None else env),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_file_is_the_document_with_our_400_and_the_bearer_scheme(tmp_path: Path) -> None:
    target = tmp_path / "openapi.json"

    result = export(target)

    assert result.returncode == 0, result.stderr
    document = json.loads(target.read_text())
    me = document["paths"]["/api/v1/me"]["get"]
    assert me["operationId"] == "accounts-read_me"
    assert me["security"] == [{"ClerkSession": []}]
    # FastAPI's own 422 is swapped for our 400 error shape (`core/errors.py`).
    assert "422" not in me["responses"]
    assert me["responses"]["400"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorBody"
    }
    assert "HTTPValidationError" not in document["components"]["schemas"]


def test_every_field_of_every_schema_says_what_it_is(tmp_path: Path) -> None:
    # The generated client types a field from its schema, and a field with no type becomes `unknown`
    # (04-11 found the first page reading `unknown` for every response field). A serializer on a
    # response model that annotates its return (`-> Any`) makes the serialization schema empty.
    target = tmp_path / "openapi.json"
    assert export(target).returncode == 0
    schemas = json.loads(target.read_text())["components"]["schemas"]

    typed_by = {"type", "$ref", "anyOf", "oneOf", "allOf", "enum", "const"}
    untyped = [
        f"{name}.{field}"
        for name, schema in schemas.items()
        for field, spec in schema.get("properties", {}).items()
        if not typed_by & spec.keys()
    ]

    assert untyped == []
    # A worked example, so "has a type" cannot pass on the wrong type: the Show list's fields.
    card = schemas["BrowseCard"]["properties"]
    assert card["name"]["type"] == "string"
    assert card["startsAt"] == {"type": "string", "format": "date-time", "title": "Startsat"}
    assert card["venue"] == {"$ref": "#/components/schemas/Venue"}


def test_the_document_is_written_although_the_docs_routes_are_hidden(tmp_path: Path) -> None:
    hidden, shown = tmp_path / "hidden.json", tmp_path / "shown.json"

    assert export(hidden, settings_env(docs_enabled=False)).returncode == 0
    assert export(shown, settings_env(docs_enabled=True)).returncode == 0

    assert hidden.read_text() == shown.read_text()


def test_two_runs_write_the_same_bytes(tmp_path: Path) -> None:
    # The drift check compares with the committed file: a change between two runs would fail it
    # for no reason.
    first, second = tmp_path / "first.json", tmp_path / "second.json"

    assert export(first).returncode == 0
    assert export(second).returncode == 0

    assert first.read_bytes() == second.read_bytes()
    assert first.read_bytes().endswith(b"}\n")


def test_a_bad_setting_stops_the_command_and_writes_nothing(tmp_path: Path) -> None:
    target = tmp_path / "openapi.json"

    result = export(target, settings_env() | {"CONCERT_CORE_PORT": "not-a-number"})

    assert result.returncode == 1
    assert "Setting CONCERT_CORE_PORT" in result.stderr
    assert not target.exists()


def test_a_missing_path_is_refused(tmp_path: Path) -> None:
    base = {k: v for k, v in os.environ.items() if not k.startswith("CONCERT_")}

    result = subprocess.run(
        [sys.executable, "-m", "src.openapi"],
        cwd=BACKEND,
        env=base | settings_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 2
    assert "the following arguments are required: path" in result.stderr
