"""Write the API's OpenAPI schema, for the UI's generated client:

uv run python -m lunas.api.openapi ui/openapi.json
"""

import json
import sys
from pathlib import Path

from lunas.api.app import create_app

if __name__ == "__main__":
    schema = json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n"
    Path(sys.argv[1]).write_text(schema, encoding="utf-8")
