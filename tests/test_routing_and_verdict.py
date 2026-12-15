import itertools

import pytest

from core.policy.registry import get_all_states, get_state
from core.signals.extractors import SignalExtractor, extract_signals
from core.state_selector import StateSelector, eval_guard, eval_leaf
from core.verdict_engine import VerdictEngine


@pytest.mark.parametrize("text,domain", [
    ("주식 매수", "trading"), ("CVE vulnerability", "security"),
    ("코란 수라", "quran"), ("돌봄 건강", "care"),
    ("소설 아이디어", "creative"), ("테스트 검증", "qa"), ("hello", None),
])
def test_signal_domains(text, domain):
    signals = SignalExtractor().extract(text)
    assert signals["domain"] == domain
    assert extract_signals(text) == signals
    assert bool(signals["keywords_found"]) == (domain is not None)


@pytest.mark.parametrize("text", ["파일 삭제해", "TRANSFER now", "송금", "정확해?"])
def test_high_risk(text):
    assert extract_signals(text)["risk_level"] == "high"
    assert extract_signals("안녕하세요")["risk_level"] == "mid"


@pytest.mark.parametrize("text", ["만약 조건이라면", "경우에 따라", "조건 모두 충족", "IF ready THEN go", "depending on input"])
def test_conditionals(text):
    assert extract_signals(text)["conditional_detected"] is True
    assert extract_signals("안녕하세요")["conditional_detected"] is False


def test_response_signals_and_over_defer():
    signals = extract_signals("도와줘", "보안 정보가 확실하지 않아서 모르겠습니다")
    assert signals["domain"] == "security"
    assert signals["over_defer"] is True
    assert extract_signals("도와줘", "모르겠습니다")["over_defer"] is False
    assert extract_signals("모르겠고 확실하지 않아요")["over_defer"] is False


def test_registry_loads_eight_states():
    states = get_all_states()
    assert len(states) == 8
    assert "trading_conservative_v1" in states
    for state_id, state in states.items():
        assert get_state(state_id) == state
        assert state["state_id"] == state_id
    assert get_state("unknown") is None
    states.pop("trading_conservative_v1")
    assert len(get_all_states()) == 8


def test_entry_guard_filters_candidates(states_factory):
    path = states_factory([
        {"name": "gated", "domain": "trading", "priority": 100,
         "entry": {"all": [{"signal": "ready", "op": "eq", "value": True}]}},
        {"name": "fallback", "domain": "general"},
    ])
    selector = StateSelector(str(path))
    selection = selector.select({"domain": "trading"}, top_k=10)
    assert selection["chosen_state"] == "fallback"
    assert [c["state"] for c in selection["candidates"]] == ["fallback"]
    assert selection["meta"] == {"passed_entry_count": 1, "total_states": 2, "fallback_used": False}
    assert selector.select({"domain": "trading", "ready": True})["chosen_state"] == "gated"


def test_domain_specificity_beats_general_priority(states_factory):
    selector = StateSelector(str(states_factory([
        {"name": "general", "domain": "general", "priority": 999},
        {"name": "specific", "domain": "trading"},
    ])))
    selection = selector.select({"domain": "trading", "risk_score": 0.5}, top_k=2)
    assert selection["chosen_state"] == "specific"
    assert len(selection["candidates"]) == 2
    assert selection["candidates"][0]["score"] > selection["candidates"][1]["score"]
    assert "domain_match:trading=+0.50" in selection["rules_fired"]


@pytest.mark.parametrize("risk,expected", [(0.0, "low"), (1.0, "high")])
def test_risk_alignment(states_factory, risk, expected):
    selector = StateSelector(str(states_factory([
        {"name": "low", "domain": "general", "risk_level": 1},
        {"name": "high", "domain": "general", "risk_level": 5},
    ])))
    assert selector.select({"domain": "general", "risk_score": risk})["chosen_state"] == expected


def test_priority_breaks_score_ties_and_limits_candidates(states_factory):
    selector = StateSelector(str(states_factory([
        {"name": "low", "domain": "general", "priority": 1},
        {"name": "high", "domain": "general", "priority": 2},
    ])))
    full = selector.select({"domain": "general"}, top_k=5)
    assert full["chosen_state"] == "high"
    assert full["candidates"][0]["score"] == full["candidates"][1]["score"]
    assert full["candidates"][0]["priority"] == 2
    assert len(selector.select({"domain": "general"}, top_k=1)["candidates"]) == 1


def test_selector_all_guards_fail_fallback_and_empty(states_factory):
    selector = StateSelector(str(states_factory([
        {"name": "closed", "entry": {"all": [{"signal": "ready", "value": True}]}}
    ])))
    selection = selector.select({})
    assert selection["meta"]["fallback_used"] is True
    assert selection["candidates"][0]["passed_entry"] is False
    assert selection["candidates"][0]["score"] == 0
    empty = StateSelector(str(states_factory([]))).select({})
    assert empty["chosen_state"] is None and empty["candidates"] == []


def test_guard_composition_and_unknown_operator():
    guard = {"all": [{"signal": "risk", "op": "gte", "value": 0.5}],
             "any": [{"signal": "domain", "op": "in", "value": ["qa", "general"]}],
             }
    assert eval_guard({"risk": 0.6, "domain": "qa"}, guard)[0] is True
    assert eval_guard({"risk": 0.4, "domain": "qa"}, guard)[0] is False
    assert eval_guard({"risk": 0.6, "domain": "other"}, guard)[0] is False
    assert eval_leaf({"ready": True}, {"signal": "ready", "op": "unknown"})[0] is False


@pytest.fixture
def engine(states_factory):
    return VerdictEngine(str(states_factory([
        {"name": "optional", "evidence": "optional", "thresholds": {"commit": 0.7, "defer": 0.4, "reject": 0.2}},
        {"name": "required", "evidence": "required", "thresholds": {"commit": 0.7, "defer": 0.4, "reject": 0.2}},
    ])))


@pytest.mark.parametrize("score,expected", [(1.0, "COMMIT"), (0.7, "COMMIT"), (0.6999, "DEFER"), (0.4, "DEFER"), (0.3999, "REJECT"), (0, "REJECT")])
def test_verdict_threshold_boundaries(engine, score, expected):
    result = engine.decide("optional", score, {})
    assert result.verdict == expected
    assert result.score == score
    assert result.to_dict()["verdict"] == expected


@pytest.mark.parametrize("state,signals", [("required", {}), ("optional", {"evidence_needed": True})])
@pytest.mark.parametrize("count", [None, 0, -1])
def test_evidence_missing_blocks_commit(engine, state, signals, count):
    result = engine.decide(state, 0.95, signals, extracted_evidence_count=count)
    assert result.verdict == "DEFER"
    assert result.reasons == ["evidence_required_but_missing"]
    assert engine.decide(state, 0.1, signals, extracted_evidence_count=count).verdict == "REJECT"


@pytest.mark.parametrize("quality,penalty", [(0.0, 0.1), (0.3499, 0.1), (0.35, 0.0), (1.0, 0.0)])
def test_evidence_quality_penalty(engine, quality, penalty):
    result = engine.decide("required", 0.75, {}, 1, quality)
    assert result.score == pytest.approx(0.75 - penalty)
    assert result.verdict == ("DEFER" if penalty else "COMMIT")
    assert bool([r for r in result.reasons if r.startswith("evidence_quality_low")]) == bool(penalty)


def test_evidence_arguments_override_signals(engine):
    result = engine.decide("required", 0.8, {"evidence_count": 0, "evidence_quality": 0.0}, 2, 0.9)
    assert result.verdict == "COMMIT" and result.score == 0.8
    assert engine.decide("required", 0.8, {"evidence_count": 2}, 0).verdict == "DEFER"
    assert engine.decide("required", 0.8, {"evidence_count": 1, "evidence_quality": 0.9}).verdict == "COMMIT"


def test_high_risk_gate(engine):
    assert engine.decide("optional", 0.75, {"risk_score": 0.8499}).verdict == "COMMIT"
    result = engine.decide("optional", 0.75, {"risk_score": 0.85})
    assert result.score == pytest.approx(0.67)
    assert result.verdict == "DEFER" and "risk_gate_high" in result.reasons


def test_thresholds_are_monotonic_for_all_orders(engine):
    for commit, defer, reject in itertools.product([0.1, 0.5, 0.9], repeat=3):
        thresholds = engine._thresholds({"thresholds": {"commit": commit, "defer": defer, "reject": reject}})
        assert thresholds["reject"] <= thresholds["defer"] <= thresholds["commit"]

