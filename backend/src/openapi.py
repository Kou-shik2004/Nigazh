"""`python -m src.openapi <path>`: write the OpenAPI document the frontend client is generated from.

`/api/openapi.json` is hidden in production (low-level 2), so the frontend's CI gets the document
here, from the backend image, with no server running (frontend design 10, E14). `create_app` builds
the routes and no client (those open in the lifespan), so no database or store is needed.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from src import main
from src.core import config


def main_(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.openapi", description=__doc__)
    parser.add_argument("path", type=Path, help="the file to write")
    path: Path = parser.parse_args(argv).path

    try:
        settings = config.load_settings()
    except config.SettingsError as error:
        for line in error.lines:
            print(f"Setting {line}", file=sys.stderr)
        return 1

    document = main.create_app(settings).openapi()
    # Keys stay in the order FastAPI built them, and the file ends with a newline: the frontend's
    # drift check compares the file with the committed one, so two runs must write the same bytes.
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main_())
