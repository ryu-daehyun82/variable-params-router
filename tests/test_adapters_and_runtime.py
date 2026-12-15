from dataclasses import asdict
import hashlib
import json
from unittest.mock import Mock

import pytest

from core.adapters import ClaudeAdapter, GPTAdapter, OllamaAdapter
from core.audit_trail import AuditTrailLogger, build_audit_record, sha256_of
from core.call_spec import CallSpec
from core.llm_client import LLMResponse
from core.profile_store import ProfileStore
from core.runtime import Runtime, run_pipeline
from core.shadow_router import ShadowCompareLogger


def test_profile_defaults_schema_and_independent_loads():
    store = ProfileStore()
    trading = store.load("trading_conservative_v1")
    assert trading["sampling"] == {"temperature": 0.2, "top_p": 0.7, "max_tokens": 800}
    assert trading["tools"]["allow"] == ["calc", "price_fetch"]
    assert trading["output"]["type"] == "json_schema"
    assert trading["output"]["schema"] == store.load_schema("audit_answer_v1")
    trading["sampling"]["temperature"] = 999
    trading["tools"]["allow"].append("unexpected")
    assert store.load("trading_conservative_v1")["sampling"]["temperature"] == 0.2
    assert "unexpected" not in store.load("trading_conservative_v1")["tools"]["allow"]
    assert store.load("unknown")["sampling"]["max_tokens"] == 900
    assert len(store.list_states()) == 8
    with pytest.raises(FileNotFoundError):
        store.load_schema("unknown")
    store.reload()
    assert store.load("general_balanced_v1")["output"]["type"] == "text"


@pytest.mark.parametrize("adapter_cls,adapter_name", [(OllamaAdapter, "ollama"), (ClaudeAdapter, "claude"), (GPTAdapter, "gpt")])
def test_adapters_compile_complete_call_spec(adapter_cls, adapter_name):
    profile = ProfileStore().load("trading_conservative_v1")
    runtime = {"state": "trading_conservative_v1", "style": "auditor", "evidence": "required",
               "user_input": "Explain the plan", "context": {"risk_policy_summary": "preserve capital"}}
    spec = adapter_cls(model="test-model").compile(profile, runtime)
    assert isinstance(spec, CallSpec)
    assert spec.model == "test-model"
    assert spec.sampling.temperature == 0.2
    assert spec.sampling.top_p == 0.7 and spec.sampling.max_tokens == 800
    assert spec.output.schema == profile["output"]["schema"]
    assert spec.tool_policy.allow == ["calc", "price_fetch"]
    assert spec.tool_policy.deny == ["web_browse"] and spec.tool_policy.max_calls == 3
    assert spec.metadata["adapter"] == adapter_name
    assert spec.metadata["state"] == runtime["state"]
    prompt = spec.system + spec.messages[0]["content"]
    assert "Explain the plan" in prompt and "preserve capital" in prompt
    assert "감사관" in prompt and "근거가 부족하면 반드시 DEFER" in prompt
    assert spec.to_dict() == asdict(spec)
    if adapter_name == "ollama":
        assert spec.system == "" and "[USER]" in prompt
    else:
        assert spec.messages == [{"role": "user", "content": "Explain the plan"}]
    if adapter_name == "claude":
        assert spec.metadata["critique"] is True and "스스로" in spec.system


def test_adapter_json_contract_and_claude_critique_opt_out():
    profile = {"output": {"type": "json"}}
    spec = GPTAdapter("gpt-test").compile(profile, {"user_input": "json"})
    assert spec.output.json_mode is True
    claude = ClaudeAdapter("claude-test").compile(profile, {"critique": False})
    assert claude.metadata["critique"] is False and "스스로" not in claude.system


def test_audit_hash_and_record(tmp_path):
    obj = {"b": 2, "a": "한글"}
    expected = hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    assert sha256_of(obj) == "sha256:" + expected
    assert sha256_of(obj) == sha256_of({"a": "한글", "b": 2})
    assert sha256_of(obj) != sha256_of({"a": "한글", "b": 3})
    profile = ProfileStore().load("trading_conservative_v1")
    spec = GPTAdapter("gpt-test").compile(profile, {"user_input": "question"})
    assert sha256_of(spec) == sha256_of(spec.to_dict())
    verdict = {"verdict": "DEFER", "score": 0.5}
    record = build_audit_record("audit-1", "x" * 101, {"chosen_state": "trading_conservative_v1"},
                                profile, "gpt", spec.model, spec, verdict)
    assert record["user_input_preview"] == "x" * 100 + "..."
    assert record["profile_applied"]["profile_hash"] == sha256_of(profile)
    assert record["profile_applied"]["output"]["schema"] == "audit_answer_v1"
    assert record["adapter"]["call_spec_hash"] == sha256_of(spec)
    assert record["verdict"] == verdict
    logger = AuditTrailLogger(str(tmp_path / "nested" / "audit.jsonl"))
    assert logger.read_all() == []
    logger.log(record)
    logger.log({"request_id": "audit-2", "ts": "fixed"})
    assert "ts" not in record
    assert len(logger.read_all()) == 2
    assert logger.read_last(1) == [{"request_id": "audit-2", "ts": "fixed"}]
    assert logger.read_all()[0]["verdict"] == verdict


@pytest.fixture
def client():
    return Mock(call_spec=Mock(side_effect=lambda spec: LLMResponse(
        content="offline response", model=spec.model, backend="ollama",
        usage={"input_tokens": 3, "output_tokens": 2}, latency_ms=7)))


@pytest.fixture
def runtime_factory(tmp_path, router_factory, client):
    def make(**kwargs):
        kwargs.setdefault("router_path", str(router_factory()))
        kwargs.setdefault("audit_log_path", str(tmp_path / "audit.jsonl"))
        kwargs.setdefault("llm_client", client)
        return Runtime(**kwargs)
    return make


def test_runtime_commit_and_public_result(runtime_factory, client):
    runtime = runtime_factory(backend="ollama", default_model="offline-model")
    result = runtime.run("안녕하세요", request_id="commit-1")
    assert result.ok and result.error is None
    assert result.verdict == "COMMIT" and result.response_type == "llm"
    assert result.response == "offline response"
    assert result.state == "general_balanced_v1"
    assert result.model == "offline-model" and result.backend == "ollama"
    assert result.latency_ms == 7 and result.usage["output_tokens"] == 2
    assert result.to_dict() == asdict(result)
    client.call_spec.assert_called_once()
    spec = client.call_spec.call_args.args[0]
    assert isinstance(spec, CallSpec) and spec.model == "offline-model"
    assert runtime.audit_trail.read_all()[0]["verdict"]["verdict"] == "COMMIT"


@pytest.mark.parametrize("text,context,verdict", [
    ("주식 매수 매도 투자 정보 부족", {"risk_score": 0.95}, "DEFER"),
    ("코드 정보 부족", {}, "REJECT"),
    ("근거 출처 알려줘", {}, "DEFER"),
])
def test_runtime_blocks_high_risk_or_unverified_inputs(runtime_factory, client, text, context, verdict):
    runtime = runtime_factory()
    result = runtime.run(text, context, request_id="blocked")
    assert result.ok, result.error
    assert result.verdict == verdict and result.response_type == verdict.lower()
    assert result.response and result.model is None
    assert result.usage == {}
    client.call_spec.assert_not_called()


def test_runtime_signal_hook_merges_defaults_and_keeps_input_context(runtime_factory, client):
    overrides = {"domain": "security", "risk_score": 0.95, "confidence": 0.9, "missing_data": True,
                 "evidence_needed": True, "evidence_count": 0, "evidence_quality": 0.1,
                 "reason_code": "policy-check", "blocked_actions": ["execute"], "policy_violated": True}
    judge = Mock(return_value={"signals": overrides})
    runtime = runtime_factory(external_judge=judge)
    context = {"evidence_count": 10, "domain_hint": "general"}
    result = runtime.run("hello", context, request_id="signal-hook")
    judge.assert_called_once_with("hello", context)
    assert context == {"evidence_count": 10, "domain_hint": "general"}
    assert result.ok, result.error
    assert result.state == "security_strict_v1" and result.verdict == "DEFER"
    for key, value in overrides.items():
        assert result.signals[key] == value
    assert result.signals["input_length"] == 5 and result.signals["high_uncertainty"] is False
    assert result.signals["has_question"] is False
    client.call_spec.assert_not_called()


@pytest.mark.parametrize("payload,expected,score,reasons", [
    ({"verdict": "REJECT", "score": 0.05, "reasons": ["policy"]}, "REJECT", 0.05, ["policy"]),
    ({"verdict": {"verdict": "DEFER", "score": 0.45, "reasons": ["needs-data"]}}, "DEFER", 0.45, ["needs-data"]),
    ({"verdict": "commit", "score": 0.99, "reasons": "approved"}, "COMMIT", 0.99, ["approved"]),
])
def test_external_verdict_formats(runtime_factory, client, payload, expected, score, reasons):
    runtime = runtime_factory(external_judge=lambda text, context: payload)
    text = "코드 정보 부족" if expected == "COMMIT" else "안녕하세요"
    result = runtime.run(text, request_id="verdict-hook")
    assert result.ok, result.error
    assert result.verdict == expected and result.verdict_score == score
    assert runtime.audit_trail.read_all()[0]["verdict"]["reasons"] == reasons
    assert client.call_spec.call_count == (1 if expected == "COMMIT" else 0)


@pytest.mark.parametrize("payload", [{}, {"score": 0.1, "reasons": ["no verdict"]}, {"verdict": "COMMIT"}])
def test_partial_hook_preserves_builtin_defaults(runtime_factory, payload):
    result = runtime_factory(external_judge=lambda text, context: payload).run("안녕하세요")
    assert result.ok and result.verdict == "COMMIT"


@pytest.mark.parametrize("payload", [
    None, [], {"signals": []}, {"signals": {"risk_score": "high"}},
    {"signals": {"confidence": float("nan")}}, {"signals": {"evidence_count": -1}},
    {"signals": {"missing_data": "yes"}}, {"signals": {"domain": 1}},
    {"signals": {"blocked_actions": "execute"}}, {"verdict": "INVALID"},
    {"verdict": "COMMIT", "score": float("inf")},
    {"verdict": {"score": 0.9}}, {"verdict": "COMMIT", "reasons": [1]},
])
def test_malformed_hook_returns_error_without_llm(runtime_factory, client, payload):
    result = runtime_factory(external_judge=lambda text, context: payload).run("안녕하세요")
    assert not result.ok and result.verdict == "ERROR"
    assert "external_judge" in result.error
    client.call_spec.assert_not_called()


def test_shadow_mode_uses_routing_verdicts_and_isolated_logs(runtime_factory, client, router_factory, states_factory, tmp_path):
    base = states_factory([{"name": "general_balanced_v1", "domain": "general", "evidence": "required",
                            "thresholds": {"commit": 0.6, "defer": 0.4}}])
    tuned = states_factory([{"name": "general_evidence_v1", "domain": "general", "evidence": "required",
                             "thresholds": {"commit": 0.9, "defer": 0.4}}])
    router = router_factory(shadow_mode=True, base_path=str(base), tuned_path=str(tuned))
    audit = tmp_path / "isolated" / "audit.jsonl"
    judge = Mock(return_value={"signals": {"evidence_count": 1, "evidence_quality": 0.2},
                              "verdict": "REJECT", "score": 0.0, "reasons": ["ignored-in-shadow"]})
    runtime = runtime_factory(router_path=str(router), audit_log_path=str(audit), external_judge=judge)
    result = runtime.run("안녕하세요", request_id="runtime-shadow")
    assert result.ok, result.error
    assert result.state == "general_balanced_v1" and result.verdict == "DEFER"
    assert result.shadow_state == "general_evidence_v1" and result.shadow_verdict == "DEFER"
    assert result.verdict_score == pytest.approx(result.state_score - 0.1, abs=0.0001)
    client.call_spec.assert_not_called()
    compare = ShadowCompareLogger(str(audit.with_name("shadow_compare.jsonl"))).read_recent()
    assert len(compare) == 1 and compare[0]["request_id"] == "runtime-shadow"
    assert compare[0]["base"]["verdict"] == result.verdict
    assert compare[0]["base"]["verdict_score"] == result.verdict_score
    record = runtime.audit_trail.read_all()[0]
    assert record["shadow_state"] == result.shadow_state
    assert record["shadow_verdict"] == result.shadow_verdict


def test_shadow_commit_calls_only_active_llm(runtime_factory, client, router_factory):
    runtime = runtime_factory(router_path=str(router_factory(shadow_mode=True)))
    result = runtime.run("안녕하세요", request_id="one-call")
    assert result.ok and result.response_type == "llm"
    assert result.shadow_state and result.shadow_verdict
    client.call_spec.assert_called_once()


def test_missing_tuned_file_keeps_active_result(runtime_factory, client, router_factory, tmp_path):
    runtime = runtime_factory(router_path=str(router_factory(shadow_mode=True, tuned_path=str(tmp_path / "missing.json"))))
    result = runtime.run("안녕하세요")
    assert result.ok and result.verdict == "COMMIT"
    assert result.shadow_state is None and result.shadow_verdict is None
    client.call_spec.assert_called_once()


def test_default_client_is_built_only_at_commit(runtime_factory, client, monkeypatch):
    factory = Mock(return_value=client)
    monkeypatch.setattr("core.runtime.LLMClient", factory)
    runtime = runtime_factory(llm_client=None)
    factory.assert_not_called()
    assert runtime.run("코드 정보 부족").verdict == "REJECT"
    factory.assert_not_called()
    assert runtime.run("안녕하세요").response == "offline response"
    factory.assert_called_once_with(backend="ollama")


def test_default_audit_path_remains_relative_to_workdir(tmp_path, client, router_factory):
    runtime = Runtime(str(router_factory()), "ollama", "offline-model", llm_client=client)
    result = runtime.run("안녕하세요")
    assert result.ok and result.response == "offline response"
    assert runtime.audit_trail.path.resolve() == tmp_path / "logs" / "audit_trail.jsonl"
    assert len(runtime.audit_trail.read_all()) == 1


def test_force_commit_and_llm_error_compatibility(runtime_factory, client):
    runtime = runtime_factory()
    forced = runtime.run("코드 정보 부족", force_commit=True)
    assert forced.ok and forced.verdict == "REJECT" and forced.response_type == "llm"
    client.call_spec.return_value = LLMResponse("", "offline", "ollama", error="offline failure")
    client.call_spec.side_effect = None
    failed = runtime.run("안녕하세요")
    assert failed.response_type == "error" and "offline failure" in failed.response


def test_run_pipeline_existing_signature(tmp_path, client, monkeypatch):
    original = Runtime
    factory = Mock(side_effect=lambda **kwargs: original(**kwargs, llm_client=client,
                   audit_log_path=str(tmp_path / "pipeline.jsonl")))
    monkeypatch.setattr("core.runtime.Runtime", factory)
    result = run_pipeline("안녕하세요", context={"risk_score": 0.3}, backend="ollama", force_commit=False)
    assert result.ok and result.response == "offline response"
    factory.assert_called_once_with(backend="ollama")

