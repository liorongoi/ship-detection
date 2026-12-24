"""Writes docs/openapi.json from the service. Run it after changing the API."""

import json
import tempfile
from pathlib import Path

from shipdet_service.app import Service, create_app

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    place = Path(folder)
    description = create_app(Service(place, place, place), "", 0).openapi()
target = Path(__file__).parent.parent / "docs" / "openapi.json"
target.write_text(json.dumps(description, indent=2) + "\n", "utf-8")
