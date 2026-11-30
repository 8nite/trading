"""Strict validation, freshness, bounded blend, and durability for MiroFish."""

from __future__ import annotations

import copy
import json
import sqlite3

import pytest

from engine.advisor import AdvisorSource, validate_artifact
from engine.config import config
from engine.storage import AdvisorArtifactConflict, EngineRepository

NOW = 1_800_000_000.0


@pytest.fixture()
def advisor_config(monkeypatch):
    monkeypatch.setattr(config, "ENGINE_MIROFISH_MODE", "apply")
    monkeypatch.setattr(config, "ENGINE_MIROFISH_MAX_AGE_S", 16200.0)
    monkeypatch.setattr(config, "ENGINE_MIROFISH_MAX_DELTA_CENTS", 3.0)
    monkeypatch.setattr(config, "ENGINE_MIROFISH_MIN_CONFIDENCE", 0.6)
    monkeypatch.setattr(config, "ENGINE_LIVE_TRADING_ENABLED", False)
    monkeypatch.setattr(config, "ENGINE_LIVE_AUTO_PILOT", False)
    monkeypatch.setattr(config, "ENGINE_MIROFISH_INGEST_TOKEN", "not-in-status")


def _source(tmp_path, artifact=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo = EngineRepository(str(tmp_path / "advisor.db"))
    if artifact is not None:
        repo.save_advisor_artifact(validate_artifact(artifact))
    return AdvisorSource(repo, clock=lambda: NOW)


def test_validate_strict_allowlist_and_finite_probabilities(advisor_artifact):
    artifact = validate_artifact(advisor_artifact(now=NOW))
    assert artifact["schema_version"] == "polymarket-mirofish/v1"
    assert artifact["forecasts"]["BTC"]["p_up"] == 0.7

    bad = advisor_artifact(now=NOW)
    bad["orders"] = []
    with pytest.raises(ValueError, match="unknown"):
        validate_artifact(bad)

    bad = advisor_artifact(now=NOW)
    bad["forecasts"]["BTC"]["size"] = 5
    with pytest.raises(ValueError, match="unknown"):
        validate_artifact(bad)

    for value in (True, float("nan"), float("inf"), -0.1, 1.1):
        bad = advisor_artifact(now=NOW)
        bad["forecasts"]["BTC"]["p_up"] = value
        with pytest.raises(ValueError):
            validate_artifact(bad)


def test_validate_rejects_bad_identity_horizon_and_timestamps(advisor_artifact):
    mutations = (
        ({"horizon": "1h"}, "horizon"),
        ({"seed_sha256": "A" * 64}, "seed_sha256"),
        ({"schema_version": "polymarket-mirofish/v2"}, "schema_version"),
        ({"rounds": True}, "rounds"),
        ({"actions": -1}, "actions"),
    )
    for changes, message in mutations:
        bad = advisor_artifact(now=NOW)
        bad.update(changes)
        with pytest.raises(ValueError, match=message):
            validate_artifact(bad)

    bad = advisor_artifact(now=NOW)
    bad["as_of"] = bad["generated_at"].replace("+00:00", "")
    with pytest.raises(ValueError, match="timezone-aware"):
        validate_artifact(bad)

    bad = advisor_artifact(now=NOW)
    from datetime import datetime, timedelta
    bad["expires_at"] = (
        datetime.fromisoformat(bad["as_of"]) + timedelta(hours=3)
    ).isoformat()
    with pytest.raises(ValueError, match="4h"):
        validate_artifact(bad)

    with pytest.raises(ValueError, match="future"):
        validate_artifact(advisor_artifact(now=NOW), now=NOW - 60)
    expired = advisor_artifact(now=NOW - 4 * 60 * 60)
    with pytest.raises(ValueError, match="expired"):
        validate_artifact(expired, now=NOW)


def test_bounded_confidence_blend_and_clamp(tmp_path, advisor_config,
                                            advisor_artifact):
    source = _source(tmp_path, advisor_artifact(now=NOW, btc=(0.99, 1.0)))
    high = source.advise("BTC", 0.50, now=NOW)
    assert high["adjusted_p_up"] == pytest.approx(0.53)
    assert high["delta_cents"] == pytest.approx(3.0)

    source = _source(tmp_path / "low", advisor_artifact(
        now=NOW, btc=(0.01, 1.0)))
    low = source.advise("BTC", 0.50, now=NOW)
    assert low["adjusted_p_up"] == pytest.approx(0.47)

    source = _source(tmp_path / "weighted", advisor_artifact(
        now=NOW, btc=(0.54, 0.60)))
    weighted = source.advise("BTC", 0.50, now=NOW)
    assert weighted["adjusted_p_up"] == pytest.approx(0.524)


def test_freshness_confidence_and_invalid_input_fail_neutral(
        tmp_path, advisor_config, advisor_artifact):
    source = _source(tmp_path, advisor_artifact(now=NOW))
    assert source.advise("BTC", 0.5, now=NOW) is not None
    assert source.advise("BTC", float("nan"), now=NOW) is None
    assert source.advise("DOGE", 0.5, now=NOW) is None

    config.ENGINE_MIROFISH_MAX_AGE_S = 10.0
    assert source.advise("BTC", 0.5, now=NOW) is None

    config.ENGINE_MIROFISH_MAX_AGE_S = 16200.0
    config.ENGINE_MIROFISH_MIN_CONFIDENCE = 0.91
    assert source.advise("BTC", 0.5, now=NOW) is None

    config.ENGINE_MIROFISH_MIN_CONFIDENCE = 0.6
    assert source.advise("BTC", 0.5, now=NOW + 4 * 60 * 60) is None

    future = advisor_artifact(now=NOW)
    future["generated_at"] = advisor_artifact(now=NOW + 60)["generated_at"]
    source = _source(tmp_path / "future", future)
    assert source.advise("BTC", 0.5, now=NOW) is None

    config.ENGINE_MIROFISH_MAX_DELTA_CENTS = float("nan")
    assert source.advise("BTC", 0.5, now=NOW) is None


def test_modes_and_live_guard(tmp_path, advisor_config, advisor_artifact,
                              monkeypatch):
    source = _source(tmp_path, advisor_artifact(now=NOW))
    config.ENGINE_MIROFISH_MODE = "off"
    assert source.mode() == "off"
    assert source.advise("BTC", 0.5, now=NOW) is None

    config.ENGINE_MIROFISH_MODE = "shadow"
    assert source.mode() == "shadow"
    assert source.advise("BTC", 0.5, now=NOW)["mode"] == "shadow"

    config.ENGINE_MIROFISH_MODE = "apply"
    monkeypatch.setenv("ENGINE_LIVE_TRADING_ENABLED", "1")
    assert source.mode() == "off"
    assert source.advise("BTC", 0.5, now=NOW) is None
    monkeypatch.delenv("ENGINE_LIVE_TRADING_ENABLED")
    for flag in ("ENGINE_LIVE_TRADING_ENABLED", "ENGINE_LIVE_AUTO_PILOT"):
        monkeypatch_value = True
        setattr(config, flag, monkeypatch_value)
        assert source.mode() == "off"
        assert source.advise("BTC", 0.5, now=NOW) is None
        setattr(config, flag, False)

    config.ENGINE_MIROFISH_MODE = "surprise"
    assert source.mode() == "off"


def test_mirofish_config_defaults(monkeypatch):
    from engine.config import Config
    for name in ("ENGINE_MIROFISH_MODE", "ENGINE_MIROFISH_MAX_AGE_S",
                 "ENGINE_MIROFISH_MAX_DELTA_CENTS",
                 "ENGINE_MIROFISH_MIN_CONFIDENCE",
                 "ENGINE_MIROFISH_INGEST_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    cfg = Config()
    assert cfg.ENGINE_MIROFISH_MODE == "off"
    assert cfg.ENGINE_MIROFISH_MAX_AGE_S == 16200.0
    assert cfg.ENGINE_MIROFISH_MAX_DELTA_CENTS == 3.0
    assert cfg.ENGINE_MIROFISH_MIN_CONFIDENCE == 0.2
    assert cfg.ENGINE_MIROFISH_INGEST_TOKEN == ""


def test_ingest_token_is_not_runtime_config_surface(advisor_config):
    from engine.config import resolve_config_key
    assert resolve_config_key("ENGINE_MIROFISH_INGEST_TOKEN") is None
    assert resolve_config_key("MIROFISH_INGEST_TOKEN") is None
    assert "ENGINE_MIROFISH_INGEST_TOKEN" not in config.as_dict()
    with pytest.raises(KeyError):
        config.set_value("ENGINE_MIROFISH_INGEST_TOKEN", "changed")


def test_immutable_replay_conflict_and_latest_metadata(tmp_path, advisor_config,
                                                        advisor_artifact):
    source = _source(tmp_path)
    artifact = advisor_artifact(now=NOW)
    assert source.ingest(artifact, now=NOW)["result"] == "stored"
    assert source.ingest(copy.deepcopy(artifact), now=NOW)["result"] == "replay"
    assert source.ingest(copy.deepcopy(artifact),
                         now=NOW + 4 * 60 * 60)["result"] == "replay"

    conflict = copy.deepcopy(artifact)
    conflict["forecasts"]["BTC"]["p_up"] = 0.2
    with pytest.raises(AdvisorArtifactConflict):
        source.ingest(conflict, now=NOW)
    rows = source.repo.query("SELECT * FROM engine_advisor_artifacts")
    assert len(rows) == 1
    assert json.loads(rows[0]["payload_json"])["forecasts"]["BTC"]["p_up"] == 0.7

    status = source.status(now=NOW)
    assert status["effective_mode"] == "apply"
    assert status["latest"]["run_id"] == "run-1"
    assert status["counters"]["stored"] == 1
    assert status["counters"]["replays"] == 2
    assert status["counters"]["conflicts"] == 1
    assert "not-in-status" not in json.dumps(status)


def test_additive_schema_migration_preserves_legacy_rows(tmp_path):
    db = tmp_path / "legacy.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE markets (id TEXT PRIMARY KEY, question TEXT)")
    con.execute("INSERT INTO markets VALUES ('m1', 'legacy')")
    con.commit()
    con.close()

    repo = EngineRepository(str(db), auto_schema=False)
    repo.ensure_schema()
    names = {row["name"] for row in repo.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "engine_advisor_artifacts" in names
    assert repo.query("SELECT question FROM markets WHERE id='m1'")[0]["question"] \
        == "legacy"


def test_runtime_loads_advisor_and_passes_it_to_strategy(tmp_path, monkeypatch,
                                                         advisor_config):
    from engine.appwiring import EngineRuntime
    from engine.execution import PaperBroker

    monkeypatch.setattr(config, "ENGINE_DB_PATH", str(tmp_path / "runtime.db"))
    runtime = EngineRuntime(tick_seconds=5.0, enable_features=False)
    assert runtime.advisor_source.repo.db_path == str(tmp_path / "runtime.db")
    runtime.broker = PaperBroker(cash=1000.0)
    runtime._tick_once()
    assert runtime.strategy_engine is not None
    assert runtime.strategy_engine.advisor_source is runtime.advisor_source
