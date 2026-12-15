"""
Shadow Router - A/B 비교를 위한 섀도우 라우팅

- active: 실제 실행 (LLM 호출 포함)
- shadow: 시뮬레이션 (state+verdict만, LLM 호출 X)

매 요청마다 동일 signals로 base/tuned 비교해서 로그에 쌓음.
"""
import json
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.state_selector import StateSelector
from core.verdict_engine import VerdictEngine
from core.config_router import load_router

ROOT = Path(__file__).parent.parent


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


def _to_primitive(obj: Any) -> Any:
    """dataclass/dict를 JSON 직렬화 가능 형태로 변환"""
    if is_dataclass(obj):
        return asdict(obj)
    if isinstance(obj, dict):
        return {k: _to_primitive(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_primitive(v) for v in obj]
    return obj


class ShadowCompareLogger:
    """섀도우 비교 로그 기록"""
    
    def __init__(self, path: str = None):
        if path is None:
            path = ROOT / "logs" / "shadow_compare.jsonl"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, rec: Dict[str, Any]) -> None:
        rec = dict(rec)
        rec.setdefault("ts", now_kst_iso())
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_to_primitive(rec), ensure_ascii=False) + "\n")

    def read_recent(self, n: int = 100) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        tail = lines[-n:] if len(lines) > n else lines
        out = []
        for ln in tail:
            if ln.strip():
                try:
                    out.append(json.loads(ln))
                except Exception:
                    pass
        return out


class ShadowRouter:
    """
    섀도우 라우터
    
    - active: 실제 실행 경로
    - shadow: 비교용 시뮬레이션 경로
    
    Usage:
        router = ShadowRouter()
        active_dec, shadow_dec = router.route(request_id, signals)
        # active_dec로 실제 LLM 호출
        # shadow_dec는 비교 로그만 (LLM 호출 X)
    """

    def __init__(self, router_path: str = None, log_path: Optional[str] = None):
        if router_path is None:
            router_path = ROOT / "config" / "active_states.json"
        self.router_path = Path(router_path)
        
        self.router = load_router(str(self.router_path))

        self.base_path = self.router.get("base_path", str(ROOT / "config" / "states.standard.json"))
        self.tuned_path = self.router.get("tuned_path", str(ROOT / "config" / "states.standard.tuned.json"))

        self.active = self.router.get("active", "base")
        self.shadow = self.router.get("shadow", "tuned")
        self.shadow_mode = bool(self.router.get("shadow_mode", False))

        # selectors/engines 초기화
        self._selectors: Dict[str, StateSelector] = {}
        self._engines: Dict[str, VerdictEngine] = {}
        
        # base 로드
        if Path(self.base_path).exists():
            self._selectors["base"] = StateSelector(self.base_path)
            self._engines["base"] = VerdictEngine(self.base_path)
        
        # tuned 로드 (없을 수 있음)
        if Path(self.tuned_path).exists():
            self._selectors["tuned"] = StateSelector(self.tuned_path)
            self._engines["tuned"] = VerdictEngine(self.tuned_path)

        self.logger = ShadowCompareLogger(path=log_path) if self.shadow_mode else None

    def _get_path(self, which: str) -> str:
        return self.base_path if which == "base" else self.tuned_path

    def select_and_verdict(self, which: str, signals: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """state 선택 + verdict 계산"""
        if which not in self._selectors:
            return None
        
        sel = self._selectors[which].select(signals, top_k=1)
        state = sel["chosen_state"]
        cand = (sel.get("candidates") or [{}])[0]
        score = float(cand.get("score", 0.0))
        
        ev_cnt = signals.get("evidence_count")
        ev_q = signals.get("evidence_quality")

        verdict_res = self._engines[which].decide(
            chosen_state=state,
            state_score=score,
            signals=signals,
            extracted_evidence_count=ev_cnt,
            extracted_evidence_quality=ev_q
        )
        
        return {
            "state": state,
            "score": round(score, 4),
            "verdict": verdict_res.verdict,
            "verdict_score": round(verdict_res.score, 4),
            "thresholds": verdict_res.thresholds,
            "reasons": verdict_res.reasons,
            "rules_fired": sel.get("rules_fired", [])[:5],  # 상위 5개만
        }

    def route(self, request_id: str, signals: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """
        라우팅 수행
        
        Returns:
            - active_decision: 실제 실행용 결정 (LLM 호출에 사용)
            - shadow_decision: 비교용 결정 (로그만, LLM 호출 X)
        """
        # active 결정
        active_dec = self.select_and_verdict(self.active, signals)
        
        # shadow 결정 (shadow_mode가 켜져 있을 때만)
        shadow_dec = None
        if self.shadow_mode and self.shadow in self._selectors:
            shadow_dec = self.select_and_verdict(self.shadow, signals)
            
            # 비교 로그 기록
            if self.logger and active_dec and shadow_dec:
                log_rec = {
                    "request_id": request_id,
                    "signals": signals,
                    self.active: active_dec,
                    "shadow": shadow_dec,
                    "active_mode": self.active,
                    "shadow_mode_name": self.shadow,
                    "changed": (
                        active_dec["state"] != shadow_dec["state"] or 
                        active_dec["verdict"] != shadow_dec["verdict"]
                    ),
                    "state_changed": active_dec["state"] != shadow_dec["state"],
                    "verdict_changed": active_dec["verdict"] != shadow_dec["verdict"],
                }
                self.logger.log(log_rec)

        return active_dec, shadow_dec

    def get_active_path(self) -> str:
        """현재 활성 states 파일 경로"""
        return self._get_path(self.active)
    
    def get_shadow_path(self) -> str:
        """섀도우 states 파일 경로"""
        return self._get_path(self.shadow)


# 편의 함수
_router: Optional[ShadowRouter] = None


def get_shadow_router(router_path: str = None) -> ShadowRouter:
    global _router
    if _router is None:
        _router = ShadowRouter(router_path)
    return _router
