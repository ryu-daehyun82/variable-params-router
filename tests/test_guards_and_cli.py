from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from tools import auto_rollback_guard as rollback
from tools import shadow_promote_guard as promote

ROOT = Path(__file__).resolve().parents[1]


def test_safe_get_blocks_supports_active_variants():
    base = {"verdict": "DEFER"}
    tuned = {"verdict": "COMMIT"}
    assert promote.safe_get_blocks({"base": base, "shadow": tuned}) == (base, tuned)
    assert promote.safe_get_blocks({"active_mode": "tuned", "tuned": tuned, "shadow": base}) == (tuned, base)
    assert promote.safe_get_blocks({}) == ({}, {})
    assert promote.safe_get_blocks({"base": None, "shadow": None}) == ({}, {})


def test_distribution_rates():
    assert promote.dist_rates(Counter(), 0) == {"COMMIT": 0.0, "DEFER": 0.0, "REJECT": 0.0}
    assert promote.dist_rates(Counter(COMMIT=2, DEFER=1, REJECT=1), 4) == {"COMMIT": 0.5, "DEFER": 0.25, "REJECT": 0.25}


def test_jsonl_readers_missing_blank_invalid_and_window(tmp_path):
    path = tmp_path / "events.jsonl"
    assert promote.read_jsonl_tail(path, 2) == [] and rollback.read_jsonl(path) == []
    path.write_text('{"id": 1}\n\ninvalid\n{"id": 2}\n{"id": 3}\n', encoding="utf-8")
    assert promote.read_jsonl_tail(path, 2) == [{"id": 2}, {"id": 3}]
    assert rollback.read_jsonl(path, 2) == [{"id": 2}, {"id": 3}]
    assert promote.read_jsonl_tail(path, 10) == [{"id": 1}, {"id": 2}, {"id": 3}]
    assert rollback.read_jsonl(path) == [{"id": 1}, {"id": 2}, {"id": 3}]


@pytest.fixture
def promotion(tmp_path, monkeypatch):
    log = tmp_path / "compare.jsonl"
    router = tmp_path / "router.json"
    router.write_text(json.dumps({"active": "base", "shadow": "tuned", "shadow_mode": True}), encoding="utf-8")
    for name, value in {"LOG_PATH": log, "ROUTER_PATH": router, "WINDOW": 100, "MIN_SAMPLES": 4,
                        "MIN_DEFER_REDUCTION": 0.25, "MIN_DEFER_TO_COMMIT_GAIN": 0.25,
                        "MAX_REJECT_TO_COMMIT": 0.0, "MAX_COMMIT_TO_REJECT": 0.0, "APPLY": True}.items():
        monkeypatch.setattr(promote, name, value)
    notification = Mock()
    monkeypatch.setattr(promote, "notify_success", notification)
    return log, router, notification


def write_transitions(path, transitions):
    rows = [{"base": {"verdict": active}, "shadow": {"verdict": shadow}, "active_mode": "base"}
            for active, shadow in transitions]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


GOOD_TRANSITIONS = [("DEFER", "COMMIT"), ("DEFER", "DEFER"), ("COMMIT", "COMMIT"), ("COMMIT", "COMMIT")]


def test_promotion_at_exact_threshold_applies_and_flips_shadow(promotion, capsys):
    log, router, notification = promotion
    write_transitions(log, GOOD_TRANSITIONS)
    promote.main()
    doc = json.loads(router.read_text())
    assert doc["active"] == "tuned" and doc["shadow"] == "base"
    assert doc["shadow_mode"] is True and doc["last_switch_ts"]
    assert "PROMOTED" in capsys.readouterr().out
    notification.assert_called_once()


@pytest.mark.parametrize("transitions,reason", [
    (GOOD_TRANSITIONS[:3], "not enough samples"),
    ([("DEFER", "DEFER")] * 4, "PROMOTE decision: ❌ NO"),
    (GOOD_TRANSITIONS[:3] + [("REJECT", "COMMIT")], "safety:reject->commit"),
    (GOOD_TRANSITIONS[:3] + [("COMMIT", "REJECT")], "safety:commit->reject"),
])
def test_promotion_rejects_insufficient_or_unsafe_samples(promotion, capsys, transitions, reason):
    log, router, notification = promotion
    before = router.read_bytes()
    write_transitions(log, transitions)
    promote.main()
    assert router.read_bytes() == before
    assert reason in capsys.readouterr().out
    notification.assert_not_called()


def test_promotion_dry_run_and_already_promoted(promotion, monkeypatch, capsys):
    log, router, notification = promotion
    write_transitions(log, GOOD_TRANSITIONS)
    before = router.read_bytes()
    monkeypatch.setattr(promote, "APPLY", False)
    promote.main()
    assert router.read_bytes() == before
    assert "dry-run: set APPLY=1" in capsys.readouterr().out
    monkeypatch.setattr(promote, "APPLY", True)
    router.write_text(json.dumps({"active": "tuned", "shadow": "base"}))
    promote.main()
    assert "active is not base" in capsys.readouterr().out
    notification.assert_not_called()


@pytest.fixture
def thresholds(monkeypatch):
    for name, value in {
        "MAX_BAD_OVERCOMMIT_DELTA": 0.125, "MAX_BAD_REJECT_DELTA": 0.125, "MAX_GOOD_DROP": 0.125,
        "PROMOTE_GOOD_GAIN": 0.125, "PROMOTE_BAD_DROP": 0.125,
        "MIN_SAMPLES": 4, "OVERCOMMIT_DELTA_MAX": 0.125, "OVERREJECT_DELTA_MAX": 0.125,
        "DEFER_MIN_RATE": 0.125, "SCORE_DROP_MAX": 0.125,
    }.items():
        monkeypatch.setattr(rollback, name, value)


def test_label_metrics_and_deltas():
    rows = [{"outcome": {"label": label}} for label in ("good", "good", "bad_overcommit", "bad_reject")]
    metrics = rollback.compute_label_metrics(rows + [{}, {"outcome": None}])
    assert metrics == {"n": 4, "good": 0.5, "bad_overdefer": 0.0, "bad_overcommit": 0.25, "bad_reject": 0.25}
    empty = rollback.compute_label_metrics([])
    assert empty["n"] == 0 and empty["good"] == 0
    delta = rollback.compare_label_metrics(empty, metrics)
    assert delta == {"good": 0.5, "bad_overdefer": 0, "bad_overcommit": 0.25, "bad_reject": 0.25}


@pytest.mark.parametrize("key,value", [("bad_overcommit", 0.125), ("bad_reject", 0.125), ("good", -0.125)])
def test_label_rollback_inclusive_boundaries(thresholds, key, value):
    delta = {"good": 0.0, "bad_overdefer": 0.0, "bad_overcommit": 0.0, "bad_reject": 0.0}
    assert rollback.should_rollback_by_label(delta) == (False, [])
    delta[key] = value
    result, reasons = rollback.should_rollback_by_label(delta)
    assert result is True and len(reasons) == 1
    delta[key] = value * 0.999
    assert rollback.should_rollback_by_label(delta) == (False, [])


def test_label_promotion_requires_all_improvements(thresholds):
    delta = {"good": 0.125, "bad_overcommit": -0.125, "bad_reject": -0.125}
    assert rollback.should_promote_by_label(delta)[0] is True
    for key in delta:
        worse = {**delta, key: 0.0}
        assert rollback.should_promote_by_label(worse) == (False, [])


def baseline_metrics():
    return {"total": 8, "rates": {"COMMIT": 0.5, "DEFER": 0.375, "REJECT": 0.125}, "avg_score": 0.75}


@pytest.mark.parametrize("change,reason", [
    ({"COMMIT": 0.75, "DEFER": 0.125}, "COMMIT"),
    ({"REJECT": 0.375, "COMMIT": 0.25}, "REJECT"),
    ({"DEFER": 0.0}, "DEFER"),
    ({"avg_score": 0.5}, "score drop"),
])
def test_verdict_rollback_conditions(thresholds, change, reason):
    base = baseline_metrics()
    tuned = deepcopy(base)
    for key, value in change.items():
        if key == "avg_score":
            tuned[key] = value
        else:
            tuned["rates"][key] = value
    result, reasons = rollback.should_rollback_by_verdict(base, tuned)
    assert result is True and any(reason in r for r in reasons)


def test_verdict_rollback_strict_boundaries_and_insufficient_data(thresholds):
    base = baseline_metrics()
    tuned = {"total": 8, "rates": {"COMMIT": 0.625, "DEFER": 0.125, "REJECT": 0.25}, "avg_score": 0.625}
    assert rollback.should_rollback_by_verdict(base, tuned) == (False, [])
    tuned["total"] = 3
    assert "insufficient samples" in rollback.should_rollback_by_verdict(base, tuned)[1][0]
    assert rollback.should_rollback_by_verdict({"error": "missing"}, tuned)[0] is False


def test_replay_verdict_metrics_without_llm(states_factory, tmp_path):
    states = states_factory([{"name": "test", "domain": "general", "thresholds": {"commit": 0.6, "defer": 0.3}}])
    metrics = rollback.compute_verdict_metrics(states, [
        {"state_selection": {"signals": {"domain": "general", "risk_score": 0.5}}},
        {"state_selection": {"signals": {"domain": "other", "risk_score": 0.5}}}, {},
    ])
    assert metrics["total"] == 2 and metrics["verdicts"] == {"COMMIT": 1, "REJECT": 1}
    assert metrics["rates"] == {"COMMIT": 0.5, "DEFER": 0.0, "REJECT": 0.5}
    assert "error" in rollback.compute_verdict_metrics(tmp_path / "missing.json", [])


def test_auto_rollback_writes_only_isolated_router_reference_and_backup(tmp_path, monkeypatch):
    router = tmp_path / "config" / "router.json"
    router.parent.mkdir()
    router.write_text(json.dumps({"active": "tuned", "shadow": "base", "shadow_mode": True}))
    log = tmp_path / "labels.jsonl"
    log.write_text(json.dumps({"outcome": {"label": "bad_overcommit"}}) + "\n")
    for name, value in {"ROUTER_PATH": router, "LOG_PATH": log, "REF_PATH": tmp_path / "reference.json",
                        "BACKUP_DIR": tmp_path / "backups", "WINDOW": 100, "MIN_LABELLED": 1,
                        "MAX_BAD_OVERCOMMIT_DELTA": 0.125, "MAX_BAD_REJECT_DELTA": 0.125,
                        "MAX_GOOD_DROP": 0.125}.items():
        monkeypatch.setattr(rollback, name, value)
    notification = Mock()
    monkeypatch.setattr(rollback, "notify_warning", notification)
    rollback.save_reference({"good": 1.0, "bad_overcommit": 0.0, "bad_reject": 0.0})
    rollback.cmd_auto()
    assert json.loads(router.read_text())["active"] == "base"
    assert json.loads(router.read_text())["shadow"] == "tuned"
    assert rollback.load_reference()["bad_overcommit"] == 1.0
    backups = list((tmp_path / "backups").glob("*.json"))
    assert len(backups) == 1 and json.loads(backups[0].read_text())["active"] == "tuned"
    notification.assert_called_once()


@pytest.mark.parametrize("args,expected", [
    (["list"], ["(8개)", "trading_conservative_v1", "general_balanced_v1"]),
    (["show", "trading_conservative_v1"], ['"state_id": "trading_conservative_v1"', '"domain": "trading"']),
    (["test", "Python으로 for 문 작성해줘"], ["Python으로 for 문 작성해줘", "Verdict Engine", "CallSpec", "Audit Trail 기록됨"]),
])
def test_cli_commands_offline_in_temporary_workdir(tmp_path, args, expected):
    # sitecustomize applies the network ban inside each fresh Python process too.
    (tmp_path / "sitecustomize.py").write_text(
        "import socket, urllib.request\n"
        "from pathlib import Path\n"
        "def blocked(*args, **kwargs):\n"
        "    Path('network-attempt').touch()\n"
        "    raise AssertionError('offline subprocess network access')\n"
        "socket.socket.connect = blocked\n"
        "socket.socket.connect_ex = blocked\n"
        "socket.create_connection = blocked\n"
        "socket.getaddrinfo = blocked\n"
        "urllib.request.urlopen = blocked\n", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run([sys.executable, str(ROOT / "cli.py"), *args], cwd=tmp_path,
                            env=env, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr == ""
    assert not (tmp_path / "network-attempt").exists()
    for text in expected:
        assert text in result.stdout
    if args == ["list"]:
        assert len([line for line in result.stdout.splitlines() if line.endswith("_v1")]) == 8
    if args[0] == "test":
        records = [json.loads(line) for line in (tmp_path / "logs" / "audit_trail.jsonl").read_text().splitlines()]
        assert len(records) == 1
        assert records[0]["adapter"]["name"] == "ollama"
    else:
        assert not (tmp_path / "logs").exists()

