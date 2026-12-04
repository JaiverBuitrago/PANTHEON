"""Command-line entry point for infrastructure diagnostics."""

import json
import logging
import sqlite3
import sys

from pydantic import ValidationError

from pantheon import __version__
from pantheon.common.bootstrap import prepare_runtime
from pantheon.common.settings import Settings

logger = logging.getLogger(__name__)


def main() -> int:
    """Validate local configuration and verify that SQLite is usable."""
    try:
        settings = Settings.from_env()
        logging.basicConfig(
            level=settings.log_level,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        report = prepare_runtime(settings)
    except (OSError, RuntimeError, sqlite3.Error, ValidationError) as exc:
        print(f"PANTHEON environment check failed: {exc}", file=sys.stderr)
        return 1

    logger.info("Runtime environment check completed")
    output = {"status": "ok", "version": __version__, **report.as_dict()}
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
