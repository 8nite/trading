"""Run fixture tests without credentials, live databases, brokers, or LLMs."""

from pathlib import Path
import os
import socket
import sys
import tempfile
from unittest.mock import patch


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    sys.path.insert(0, str(root))
    for key in list(os.environ):
        if any(word in key for word in ("API_KEY", "SECRET", "TOKEN", "PASSWORD")):
            os.environ.pop(key, None)
    for key in ("FM_LIVE_QUOTE_SMOKE", "RUN_LLM_INTEGRATION"):
        os.environ.pop(key, None)
    os.environ.update(
        PYTHONDONTWRITEBYTECODE="1",
        PYTHON_DOTENV_DISABLED="1",
        MONGO_URI="mongodb://127.0.0.1:1",
        MONGO_DB="fm_offline_tests",
        ALPACA_API_KEY="offline-fixture",
        ALPACA_SECRET_KEY="offline-fixture",
        ALPACA_BASE_URL="https://paper-api.alpaca.markets",
        FM_RESEARCH_ENABLED="0",
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("Offline tests forbid unmocked network/database access")

    class OfflineTests:
        def pytest_collection_modifyitems(self, items):
            import pytest
            for item in items:
                if "real_scratch_mongo" in item.name:
                    item.add_marker(pytest.mark.skip(
                        reason="Real Mongo integration is excluded from the offline gate"))

    with tempfile.TemporaryDirectory(prefix="fm-offline-") as scratch:
        os.environ["FM_DECISION_JOURNAL_JSONL"] = str(Path(scratch) / "journal.jsonl")
        os.environ["FM_RESEARCH_OUTPUT"] = str(Path(scratch) / "research.json")
        import dotenv
        import pymongo
        import pytest
        with patch.object(dotenv, "load_dotenv", return_value=False), \
             patch.object(pymongo, "MongoClient", side_effect=forbidden), \
             patch.object(socket.socket, "connect", side_effect=forbidden), \
             patch.object(socket.socket, "connect_ex", side_effect=forbidden), \
             patch.object(socket, "create_connection", side_effect=forbidden):
            return pytest.main([
                "-p", "no:cacheprovider", "--strict-markers", "-ra",
                *(sys.argv[1:] or ["tests/", "-q"]),
            ], plugins=[OfflineTests()])


if __name__ == "__main__":
    raise SystemExit(main())
