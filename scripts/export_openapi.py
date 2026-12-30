"""Run with uv run --frozen python scripts/export_openapi.py."""

import json
from pathlib import Path

from canvas_kb.app import app


def main() -> None:
    target = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    target.write_text(
        json.dumps(app.openapi(), sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
