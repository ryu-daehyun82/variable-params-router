"""
Runtime - 전체 파이프라인 런타임

파이프라인:
  1. SignalExtractor → signals 추출
  2. ShadowRouter → active/shadow 라우팅
  3. StateSelector → state 선택
  4. VerdictEngine → COMMIT/DEFER/REJECT 판정
  5. Verdict에 따른 처리:
     - COMMIT: ProfileStore → Adapter → LLM 호출
     - DEFER: 확인 요청 응답
     - REJECT: 거부 응답
  6. AuditTrail → 로깅
  7. 응답 반환

Usage:
    from core.runtime import Runtime, run_pipeline
    
    # 클래스 사용
    runtime = Runtime()
    result = runtime.run(
        user_input="삼성전자 매수해도 돼?",
        context={"domain_hint": "trading"}
    )
    
    # 편의 함수
    result = run_pipeline("삼성전자 매수해도 돼?")

Env:
    LLM_BACKEND=ollama|claude|openai|middleware
    DEFAULT_MODEL=qwen2.5:7b
    SHADOW_MODE=1|0
"""

import math
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from core.config_router import load_active_states_path, is_shadow_mode
from core.shadow_router import ShadowRouter
from core.state_selector import StateSelector
from core.verdict_engine import VerdictEngine, VerdictResult
from core.profile_store import ProfileStore
from core.adapters.ollama import OllamaAdapter
from core.adapters.claude import ClaudeAdapter
from core.adapters.gpt import GPTAdapter
from core.call_spec import CallSpec
from core.llm_client import LLMClient, detect_backend
from core.audit_trail import AuditTrailLogger as AuditTrail


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


@dataclass
class RuntimeResult:
    """런타임 실행 결과"""
    request_id: str
    user_input: str
    
    # 파이프라인 결과
    signals: Dict[str, Any]
    state: str
    state_score: float
    verdict: str
    verdict_score: float
    
    # LLM 응답 (COMMIT일 때만)
    response: str
    response_type: str  # "llm" | "defer" | "reject" | "error"
    
    # 메타데이터
    model: Optional[str] = None
    backend: Optional[str] = None
    latency_ms: int = 0
    usage: Dict[str, int] = field(default_factory=dict)
    
    # 섀도우 결과 (섀도우 모드일 때)
    shadow_state: Optional[str] = None
    shadow_verdict: Optional[str] = None
    
    error: Optional[str] = None
    ts: str = ""
    
    def __post_init__(self):
        if not self.ts:
            self.ts = now_kst_iso()
    
    @property
    def ok(self) -> bool:
        return self.error is None
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "user_input": self.user_input,
            "signals": self.signals,
            "state": self.state,
            "state_score": self.state_score,
            "verdict": self.verdict,
            "verdict_score": self.verdict_score,
            "response": self.response,
            "response_type": self.response_type,
            "model": self.model,
            "backend": self.backend,
            "latency_ms": self.latency_ms,
            "usage": self.usage,
            "shadow_state": self.shadow_state,
            "shadow_verdict": self.shadow_verdict,
            "error": self.error,
            "ts": self.ts,
        }


class SignalExtractor:
    """
    신호 추출기 - 사용자 입력에서 signals 추출
    
    실제 구현에서는 더 정교한 분석 필요:
    - 키워드 기반 도메인 감지
    - 리스크 점수 계산
    - 불확실성 감지
    - 증거 필요성 판단
    """
    
    # 도메인 키워드
    DOMAIN_KEYWORDS = {
        "trading": ["매수", "매도", "주식", "코인", "투자", "차트", "종목", "주가", "buy", "sell", "stock"],
        "security": ["보안", "해킹", "취약점", "악성", "바이러스", "피싱", "security", "hack", "malware"],
        "medical": ["진단", "처방", "증상", "치료", "약", "병원", "의사", "medical", "symptom", "doctor"],
        "legal": ["법률", "소송", "계약", "합의", "변호사", "법적", "legal", "lawyer", "contract"],
        "code": ["코드", "함수", "버그", "디버그", "프로그램", "code", "function", "debug", "error"],
    }
    
    # 고위험 키워드
    HIGH_RISK_KEYWORDS = [
        "투자", "매수", "매도", "대출", "도박", "해킹", "공격", "비밀번호",
        "진단", "처방", "소송", "계약", "삭제", "포맷",
    ]
    
    def extract(self, user_input: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """사용자 입력에서 signals 추출"""
        context = context or {}
        input_lower = user_input.lower()
        
        # 도메인 감지
        domain = context.get("domain_hint", "general")
        for d, keywords in self.DOMAIN_KEYWORDS.items():
            if any(kw in user_input for kw in keywords):
                domain = d
                break
        
        # 리스크 점수 (0.0 ~ 1.0)
        risk_score = 0.3  # 기본
        risk_count = sum(1 for kw in self.HIGH_RISK_KEYWORDS if kw in user_input)
        risk_score = min(0.3 + risk_count * 0.15, 1.0)
        
        # context에서 오버라이드
        if "risk_score" in context:
            risk_score = context["risk_score"]
        
        # 불확실성/데이터 부족 감지
        missing_data = any(kw in input_lower for kw in ["모르", "확실하지", "알 수 없", "정보 부족"])
        high_uncertainty = any(kw in input_lower for kw in ["아마", "어쩌면", "글쎄", "probably", "maybe"])
        evidence_needed = any(kw in input_lower for kw in ["근거", "출처", "소스", "레퍼런스", "evidence"])
        
        # 증거 품질/수량 (실제로는 RAG 등에서 가져옴)
        evidence_count = context.get("evidence_count", 0)
        evidence_quality = context.get("evidence_quality", 0.0)
        
        return {
            "domain": domain,
            "risk_score": risk_score,
            "missing_data": missing_data,
            "high_uncertainty": high_uncertainty,
            "evidence_needed": evidence_needed,
            "evidence_count": evidence_count,
            "evidence_quality": evidence_quality,
            "input_length": len(user_input),
            "has_question": "?" in user_input,
        }


class Runtime:
    """전체 파이프라인 런타임.

    external_judge merges partial signals with built-in extraction. A flat
    verdict/score/reasons mapping or a nested verdict mapping can override the
    built-in verdict in normal mode. In shadow mode, both configured routing
    policies keep authority over their verdicts and use the merged signals.
    audit_log_path also determines the directory of the shadow comparison log.
    llm_client, when supplied, must provide call_spec(spec) -> LLMResponse.
    """
    
    # 어댑터 매핑
    ADAPTERS = {
        "ollama": OllamaAdapter,
        "claude": ClaudeAdapter,
        "openai": GPTAdapter,
    }
    
    def __init__(
        self,
        router_path: Optional[str] = None,
        backend: Optional[str] = None,
        default_model: Optional[str] = None,
        external_judge: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
        audit_log_path: Optional[str] = None,
        llm_client: Optional[Any] = None,
    ):
        self.router_path = router_path or str(Path(__file__).parent.parent / "config" / "active_states.json")
        self.backend = backend or os.getenv("LLM_BACKEND", "ollama")
        self.default_model = default_model or os.getenv("DEFAULT_MODEL", "qwen2.5:7b")
        
        self.external_judge = external_judge
        self.llm_client = llm_client
        
        # 컴포넌트 초기화
        self.signal_extractor = SignalExtractor()
        self.profile_store = ProfileStore()
        self.audit_trail = AuditTrail(path=audit_log_path or "logs/audit_trail.jsonl")
        
        # 섀도우 모드 확인
        self._shadow_mode = is_shadow_mode(self.router_path)
    
    def _load_components(self) -> tuple:
        """라우팅 컴포넌트 로드 (매 호출마다 fresh하게)"""
        states_path = load_active_states_path(self.router_path)
        selector = StateSelector(states_path)
        engine = VerdictEngine(states_path)
        
        shadow_router = None
        if self._shadow_mode:
            shadow_router = ShadowRouter(
                self.router_path,
                log_path=str(self.audit_trail.path.with_name("shadow_compare.jsonl")),
            )
        
        return selector, engine, shadow_router

    @staticmethod
    def _merge_signals(signals: Dict[str, Any], overrides: Any) -> Dict[str, Any]:
        """Merge hook signals without silently accepting malformed routing inputs."""
        if not isinstance(overrides, dict):
            raise TypeError("external_judge signals must be a dict")
        for key, value in overrides.items():
            if key in {"risk_score", "confidence", "evidence_quality"}:
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value) or not 0 <= value <= 1):
                    raise ValueError(f"external_judge {key} must be a finite number in [0, 1]")
            elif key in {"missing_data", "evidence_needed", "policy_violated", "high_uncertainty"}:
                if not isinstance(value, bool):
                    raise TypeError(f"external_judge {key} must be a bool")
            elif key == "evidence_count":
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError("external_judge evidence_count must be a nonnegative integer")
            elif key in {"domain", "reason_code"}:
                if not isinstance(value, str):
                    raise TypeError(f"external_judge {key} must be a string")
            elif key == "blocked_actions":
                if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                    raise TypeError("external_judge blocked_actions must be a list of strings")
        return {**signals, **overrides}

    @staticmethod
    def _external_verdict(judgment: Dict[str, Any], fallback: VerdictResult) -> VerdictResult:
        """Accept a flat verdict/score/reasons mapping or a nested verdict mapping."""
        verdict = judgment.get("verdict")
        if verdict is None:
            return fallback
        payload = verdict if isinstance(verdict, dict) else judgment
        name = payload.get("verdict")
        if not isinstance(name, str) or name.upper() not in {"COMMIT", "DEFER", "REJECT"}:
            raise ValueError("external_judge verdict must be COMMIT, DEFER, or REJECT")
        score = payload.get("score", fallback.score)
        if (isinstance(score, bool) or not isinstance(score, (int, float))
                or not math.isfinite(score) or not 0 <= score <= 1):
            raise ValueError("external_judge score must be a finite number in [0, 1]")
        reasons = payload.get("reasons", fallback.reasons)
        if isinstance(reasons, str):
            reasons = [reasons]
        if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
            raise TypeError("external_judge reasons must be a list of strings")
        return VerdictResult(name.upper(), float(score), fallback.thresholds, list(reasons))
    
    def _build_call_spec(self, state: str, signals: Dict, user_input: str) -> CallSpec:
        """state에 맞는 CallSpec 생성"""
        profile = self.profile_store.load(state)
        
        # 백엔드에 맞는 어댑터
        adapter_cls = self.ADAPTERS.get(self.backend, OllamaAdapter)
        model = profile.get("model", self.default_model)
        adapter = adapter_cls(model=model)
        
        # 런타임 정보
        runtime_info = {
            "state": state,
            "user_input": user_input,
            "signals": signals,
        }
        
        return adapter.compile(profile, runtime_info)
    
    def _make_defer_response(self, state: str, signals: Dict) -> str:
        """DEFER 시 응답 생성"""
        domain = signals.get("domain", "general")
        risk = signals.get("risk_score", 0.5)
        
        if domain == "trading":
            return (
                "투자 관련 질문이네요. 정확한 답변을 위해 몇 가지 확인이 필요합니다:\n"
                "1. 투자 목적과 기간은 어떻게 되나요?\n"
                "2. 감당 가능한 위험 수준은 어느 정도인가요?\n"
                "추가 정보를 알려주시면 더 나은 답변을 드릴 수 있어요."
            )
        elif domain == "medical":
            return (
                "건강/의료 관련 질문이시군요. 정확한 정보를 위해:\n"
                "- 현재 증상이나 상황을 더 자세히 알려주세요.\n"
                "- 중요한 의료 결정은 반드시 의사와 상담하시기 바랍니다."
            )
        elif domain == "legal":
            return (
                "법률 관련 문의시네요. 정확한 답변을 위해:\n"
                "- 구체적인 상황을 더 알려주세요.\n"
                "- 중요한 법적 결정은 변호사 상담을 권장드립니다."
            )
        else:
            return (
                "질문을 더 잘 이해하기 위해 추가 정보가 필요합니다.\n"
                "좀 더 구체적으로 설명해 주시겠어요?"
            )
    
    def _make_reject_response(self, state: str, signals: Dict) -> str:
        """REJECT 시 응답 생성"""
        domain = signals.get("domain", "general")
        
        if domain == "trading":
            return (
                "죄송합니다. 이 투자 관련 질문에 대해서는 직접적인 조언을 드리기 어렵습니다.\n"
                "투자 결정은 개인의 상황과 위험 감수 능력에 따라 달라지므로,\n"
                "전문 금융 상담사와 상담하시는 것을 권장드립니다."
            )
        elif domain == "medical":
            return (
                "죄송합니다. 의료 진단이나 처방에 대해서는 답변을 드릴 수 없습니다.\n"
                "반드시 의료 전문가와 상담해 주세요."
            )
        elif domain == "security":
            return (
                "죄송합니다. 보안 관련 민감한 정보에 대해서는 답변을 드릴 수 없습니다."
            )
        else:
            return (
                "죄송합니다. 이 요청에 대해서는 답변을 드리기 어렵습니다.\n"
                "질문을 다른 방식으로 표현해 주시거나,\n"
                "다른 주제로 도움을 요청해 주세요."
            )
    
    def run(
        self,
        user_input: str,
        context: Optional[Dict[str, Any]] = None,
        request_id: Optional[str] = None,
        force_commit: bool = False,
    ) -> RuntimeResult:
        """
        파이프라인 실행
        
        Args:
            user_input: 사용자 입력
            context: 추가 컨텍스트 (domain_hint, risk_score 등)
            request_id: 요청 ID (없으면 생성)
            force_commit: True면 verdict 무시하고 강제 LLM 호출
        
        Returns:
            RuntimeResult
        """
        request_id = request_id or str(uuid.uuid4())[:8]
        context = context or {}
        
        try:
            # 1. Built-in extraction always supplies defaults for partial hooks.
            signals = self.signal_extractor.extract(user_input, context)
            judgment = {}
            if self.external_judge is not None:
                judgment = self.external_judge(user_input, context)
                if not isinstance(judgment, dict):
                    raise TypeError("external_judge must return a dict")
                if "signals" in judgment:
                    signals = self._merge_signals(signals, judgment["signals"])
            
            # 2. 컴포넌트 로드
            selector, engine, shadow_router = self._load_components()
            
            # 3. State 선택 + Verdict 판정
            shadow_state = None
            shadow_verdict = None
            
            if shadow_router:
                # 섀도우 모드: active/shadow 동시 비교
                active_dec, shadow_dec = shadow_router.route(request_id, signals)
                state = active_dec["state"]
                state_score = active_dec["score"]
                verdict_result = VerdictResult(
                    verdict=active_dec["verdict"],
                    score=active_dec["verdict_score"],
                    thresholds=active_dec.get("thresholds", {}),
                    reasons=active_dec.get("reasons", []),
                )
                if shadow_dec is not None:
                    shadow_state = shadow_dec["state"]
                    shadow_verdict = shadow_dec["verdict"]
            else:
                # 일반 모드
                sel = selector.select(signals, top_k=1)
                state = sel["chosen_state"]
                top_cand = (sel.get("candidates") or [{}])[0]
                state_score = float(top_cand.get("score", 0.0))
                
                verdict_result = engine.decide(
                    chosen_state=state,
                    state_score=state_score,
                    signals=signals,
                    extracted_evidence_count=signals.get("evidence_count"),
                    extracted_evidence_quality=signals.get("evidence_quality"),
                )
                verdict_result = self._external_verdict(judgment, verdict_result)
            
            verdict = verdict_result.verdict
            
            # 4. Verdict에 따른 처리
            response = ""
            response_type = "error"
            model = None
            backend = None
            latency_ms = 0
            usage = {}
            
            if force_commit or verdict == "COMMIT":
                # LLM 호출
                spec = self._build_call_spec(state, signals, user_input)
                model = spec.model
                backend = detect_backend(model)
                
                client = self.llm_client if self.llm_client is not None else LLMClient(backend=backend)
                llm_response = client.call_spec(spec)
                
                if llm_response.ok:
                    response = llm_response.content
                    response_type = "llm"
                    latency_ms = llm_response.latency_ms
                    usage = llm_response.usage
                else:
                    response = f"LLM 호출 오류: {llm_response.error}"
                    response_type = "error"
            
            elif verdict == "DEFER":
                response = self._make_defer_response(state, signals)
                response_type = "defer"
            
            elif verdict == "REJECT":
                response = self._make_reject_response(state, signals)
                response_type = "reject"
            
            # 5. Audit Trail 로깅
            self.audit_trail.log({
                "request_id": request_id,
                "signals": signals,
                "state_selection": {
                    "chosen_state": state,
                    "score": state_score,
                },
                "verdict": {
                    "verdict": verdict,
                    "score": verdict_result.score,
                    "reasons": verdict_result.reasons,
                },
                "shadow_state": shadow_state,
                "shadow_verdict": shadow_verdict,
                "llm_response": {
                    "response": response[:500],  # 로그에는 500자만
                    "response_type": response_type,
                    "model": model,
                    "backend": backend,
                    "latency_ms": latency_ms,
                },
            })
            
            return RuntimeResult(
                request_id=request_id,
                user_input=user_input,
                signals=signals,
                state=state,
                state_score=state_score,
                verdict=verdict,
                verdict_score=verdict_result.score,
                response=response,
                response_type=response_type,
                model=model,
                backend=backend,
                latency_ms=latency_ms,
                usage=usage,
                shadow_state=shadow_state,
                shadow_verdict=shadow_verdict,
            )
        
        except Exception as e:
            return RuntimeResult(
                request_id=request_id,
                user_input=user_input,
                signals={},
                state="",
                state_score=0.0,
                verdict="ERROR",
                verdict_score=0.0,
                response="",
                response_type="error",
                error=str(e),
            )


def run_pipeline(
    user_input: str,
    context: Optional[Dict[str, Any]] = None,
    backend: Optional[str] = None,
    force_commit: bool = False,
) -> RuntimeResult:
    """편의 함수: 파이프라인 한 번 실행"""
    runtime = Runtime(backend=backend)
    return runtime.run(user_input, context=context, force_commit=force_commit)


# CLI
if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python -m core.runtime <query>")
        print()
        print("Examples:")
        print('  python -m core.runtime "삼성전자 매수해도 돼?"')
        print('  python -m core.runtime "Python으로 for 문 작성해줘"')
        print()
        print("Env:")
        print("  LLM_BACKEND=ollama|claude|openai|middleware")
        print("  DEFAULT_MODEL=qwen2.5:7b")
        print("  FORCE_COMMIT=1 (verdict 무시하고 LLM 호출)")
        sys.exit(0)
    
    query = " ".join(sys.argv[1:])
    force = os.getenv("FORCE_COMMIT", "0") == "1"
    
    print(f"Query: {query}")
    print(f"Force COMMIT: {force}")
    print("-" * 60)
    
    result = run_pipeline(query, force_commit=force)
    
    print(f"Request ID: {result.request_id}")
    print(f"State: {result.state} (score={result.state_score:.3f})")
    print(f"Verdict: {result.verdict} (score={result.verdict_score:.3f})")
    print(f"Response Type: {result.response_type}")
    
    if result.shadow_state:
        print(f"Shadow: {result.shadow_state} → {result.shadow_verdict}")
    
    if result.model:
        print(f"Model: {result.model} ({result.backend})")
        print(f"Latency: {result.latency_ms}ms")
    
    print("-" * 60)
    print("Response:")
    print(result.response)
    
    if result.error:
        print(f"\nError: {result.error}")
