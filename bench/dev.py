"""Run everything on this machine with a small built-in Postgres: uv run python bench/dev.py

Add --env-file .env after "uv run" to connect a model. Open http://127.0.0.1:8000
"""

from pathlib import Path

import pixeltable_pgserver
import uvicorn

from invoice_matching.app import create_app
from invoice_matching.reading import Model
from invoice_matching.store import Store

if __name__ == "__main__":
    Path("data").mkdir(exist_ok=True)
    server = pixeltable_pgserver.get_server("data/pg", cleanup_mode="stop")
    uvicorn.run(create_app(Store(server.get_uri()), Model.from_env()), port=8000, log_level="warning")
