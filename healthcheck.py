"""Health requires configured connections and successful QQ panel publication."""

import json
from collections import Counter
from pathlib import Path

from runtime import enabled_account_counts

HEALTH_PATH = Path("/tmp/gokz-bot-health.json")


def healthy() -> bool:
    try:
        expected = enabled_account_counts(None)
        connected = json.loads(HEALTH_PATH.read_text())
        return isinstance(connected, list) and Counter(connected) == expected
    except (OSError, ValueError, TypeError):
        return False


if __name__ == "__main__":
    raise SystemExit(0 if healthy() else 1)
