import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from core.circuit_breaker import BreakerConfig, CircuitBreaker
from core.config_router import get_shadow_path, load_active_states_path
from core.llm_client import LLMClient
from core.shadow_router import ShadowCompareLogger, ShadowRouter


@pytest.mark.parametrize("active,shadow", [("base", "tuned"), ("tuned", "base")])
def test_shadow_routes_both_variants_without_llm(tmp_path, states_factory, router_factory, monkeypatch, active, shadow):
    base = states_factory([{"name": "base_state", "domain": "general", "thresholds": {"commit": 0.9, "defer": 0.4}}])
    tuned = states_factory([{"name": "tuned_state", "domain": "general", "thresholds": {"commit": 0.6, "defer": 0.4}}])
    path = router_factory(active=active, shadow=shadow, shadow_mode=True, base_path=str(base), tuned_path=str(tuned))
    llm = Mock(side_effect=AssertionError("Shadow routing must not call an LLM"))
    monkeypatch.setattr(LLMClient, "call_spec", llm)
    log_path = tmp_path / "shadow.jsonl"
    router = ShadowRouter(str(path), log_path=str(log_path))
    signals = {"domain": "general", "risk_score": 0.5}
    active_dec, shadow_dec = router.route("shadow-1", signals)
    by_variant = {active: active_dec, shadow: shadow_dec}
    assert by_variant["base"]["state"] == "base_state"
    assert by_variant["base"]["verdict"] == "DEFER"
    assert by_variant["tuned"]["state"] == "tuned_state"
    assert by_variant["tuned"]["verdict"] == "COMMIT"
    assert Path(router.get_active_path()) == (base if active == "base" else tuned)
    assert Path(router.get_shadow_path()) == (base if shadow == "base" else tuned)
    records = router.logger.read_recent()
    assert len(records) == 1
    assert records[0][active] == active_dec and records[0]["shadow"] == shadow_dec
    assert records[0]["signals"] == signals
    assert records[0]["changed"] is True
    assert records[0]["state_changed"] is True and records[0]["verdict_changed"] is True
    assert records[0]["active_mode"] == active and records[0]["shadow_mode_name"] == shadow
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 1
    llm.assert_not_called()


def test_shadow_disabled_creates_no_log(tmp_path, router_factory):
    path = router_factory(shadow_mode=False)
    log_path = tmp_path / "unused" / "shadow.jsonl"
    router = ShadowRouter(str(path), log_path=str(log_path))
    active, shadow = router.route("disabled", {"domain": "general", "risk_score": 0.3})
    assert active["state"] == "general_balanced_v1"
    assert shadow is None and router.logger is None
    assert not log_path.parent.exists()


def test_bundled_config_is_available_outside_source_directory():
    assert Path(load_active_states_path()).is_file()
    assert Path(get_shadow_path()).is_file()
    active, shadow = ShadowRouter().route("bundled", {"domain": "general", "risk_score": 0.3})
    assert active["state"] == "general_balanced_v1" and shadow is None


def test_missing_shadow_variant(tmp_path, router_factory):
    router = ShadowRouter(str(router_factory(shadow_mode=True, tuned_path=str(tmp_path / "missing.json"))),
                          log_path=str(tmp_path / "shadow.jsonl"))
    active, shadow = router.route("missing", {"domain": "general"})
    assert active is not None and shadow is None
    assert router.select_and_verdict("unknown", {}) is None
    assert router.logger.read_recent() == []


def test_shadow_logger_round_trip_and_malformed_lines(tmp_path):
    logger = ShadowCompareLogger(str(tmp_path / "nested" / "compare.jsonl"))
    assert logger.read_recent() == []
    logger.log({"request_id": "one", "text": "한글"})
    logger.log({"request_id": "two", "ts": "fixed-time"})
    assert len(logger.read_recent()) == 2
    assert logger.read_recent(1) == [{"request_id": "two", "ts": "fixed-time"}]
    with logger.path.open("a", encoding="utf-8") as stream:
        stream.write("\ninvalid json\n")
    assert [r["request_id"] for r in logger.read_recent()] == ["one", "two"]
    assert logger.read_recent()[0]["text"] == "한글"


@pytest.fixture
def breaker(tmp_path, router_factory, monkeypatch):
    notifications = Mock()
    monkeypatch.setattr("core.circuit_breaker.notify_error", notifications)
    cfg = BreakerConfig(state_file=str(tmp_path / "breaker" / "state.json"),
                        router_file=str(router_factory(shadow_mode=True)), fail_threshold=3)
    return CircuitBreaker(cfg), notifications


def test_breaker_trip_persists_and_disables_shadow(breaker):
    circuit, notifications = breaker
    assert circuit.is_tripped() is False
    for index in range(2):
        assert circuit.record_failure(f"failure-{index}") is None
        assert circuit.get_status()["consecutive_failures"] == index + 1
        assert json.loads(circuit.router_path.read_text())["shadow_mode"] is True
    assert circuit.record_failure("third") == "Circuit breaker tripped after 3 failures"
    assert circuit.is_tripped() is True
    assert CircuitBreaker(circuit.cfg).is_tripped() is True
    router = json.loads(circuit.router_path.read_text())
    assert router["shadow_mode"] is False
    assert router["last_switch_reason"] == "circuit_breaker: third"
    assert circuit.get_status()["last_failure_reason"] == "third"
    assert circuit.get_status()["threshold"] == 3
    assert circuit.record_failure("fourth") is None
    assert circuit.get_status()["consecutive_failures"] == 4
    notifications.assert_called_once()
    state = json.loads(circuit.state_path.read_text())
    assert state["failure_history"][0]["reason"] == "fourth"


def test_success_resets_count_but_requires_manual_recovery(breaker):
    circuit, _ = breaker
    circuit.record_failure("one")
    circuit.record_success()
    assert circuit.get_status()["consecutive_failures"] == 0
    for _ in range(3):
        circuit.record_failure("trip")
    circuit.record_success()
    assert circuit.get_status()["consecutive_failures"] == 0
    assert circuit.is_tripped() is True
    assert json.loads(circuit.router_path.read_text())["shadow_mode"] is False
    circuit.reset()
    assert circuit.is_tripped() is False
    assert circuit.get_status()["tripped_ts"] == ""
    assert json.loads(circuit.router_path.read_text())["shadow_mode"] is True


def test_success_can_preserve_failures_and_history_is_bounded(breaker):
    circuit, notifications = breaker
    circuit.cfg.reset_on_success = False
    circuit.record_failure("keep")
    circuit.record_success()
    assert circuit.get_status()["consecutive_failures"] == 1
    for index in range(15):
        circuit.record_failure(str(index))
    assert len(json.loads(circuit.state_path.read_text())["failure_history"]) == 10
    notifications.assert_called_once()

