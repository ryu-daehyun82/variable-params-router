"""
Verdict Engine - 2단계 판정기

state 선택 후 COMMIT/DEFER/REJECT를 결정:
- state thresholds
- evidence constraints
- risk gates
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


def clamp01(x: float) -> float:
    if x < 0: return 0.0
    if x > 1: return 1.0
    return x


@dataclass
class VerdictResult:
    verdict: str                 # "COMMIT" | "DEFER" | "REJECT"
    score: float                 # 0..1
    thresholds: Dict[str, float] # {"commit":..., "defer":..., "reject":...}
    reasons: List[str]
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "verdict": self.verdict,
            "score": round(self.score, 4),
            "thresholds": self.thresholds,
            "reasons": self.reasons
        }


class VerdictEngine:
    """
    2단계 판정기:
    - state thresholds (commit/defer/reject)
    - evidence constraints
    - risk gates
    """

    def __init__(self, states_path: Optional[str] = None):
        if states_path:
            self.states_path = Path(states_path)
        else:
            self.states_path = Path(__file__).parent.parent / "config" / "states.standard.json"
        
        if self.states_path.exists():
            self.doc = json.loads(self.states_path.read_text(encoding="utf-8"))
        else:
            fallback = self.states_path.parent / "states.json"
            self.doc = json.loads(fallback.read_text(encoding="utf-8"))
        
        self.defaults = self.doc.get("defaults", {})
        self.states = {
            (s.get("name") or s.get("state_id")): s 
            for s in self.doc.get("states", []) 
            if s.get("name") or s.get("state_id")
        }

    def _get_state(self, state: str) -> Dict[str, Any]:
        return self.states.get(state, {})

    def _thresholds(self, st: Dict[str, Any]) -> Dict[str, float]:
        th = st.get("thresholds") or {}
        commit = float(th.get("commit", 0.75))
        defer  = float(th.get("defer",  0.45))
        reject = float(th.get("reject", 0.20))
        
        # enforce ordering
        reject = min(reject, defer, commit)
        defer  = min(max(defer, reject), commit)
        commit = max(commit, defer)
        
        return {"commit": commit, "defer": defer, "reject": reject}

    def decide(
        self,
        chosen_state: str,
        state_score: float,
        signals: Dict[str, Any],
        extracted_evidence_count: Optional[int] = None,
        extracted_evidence_quality: Optional[float] = None,
    ) -> VerdictResult:
        """
        판정 수행
        
        Args:
            chosen_state: 선택된 상태
            state_score: 상태 점수 (0~1)
            signals: 신호 딕셔너리
            extracted_evidence_count: 추출된 근거 수
            extracted_evidence_quality: 근거 품질 (0~1)
        """
        st = self._get_state(chosen_state)
        th = self._thresholds(st)

        reasons: List[str] = []
        score = clamp01(float(state_score))

        # evidence gating
        evidence_mode = st.get("evidence", self.defaults.get("evidence", "preferred"))
        evidence_needed = signals.get("evidence_needed") is True

        ev_cnt = extracted_evidence_count if extracted_evidence_count is not None else signals.get("evidence_count")
        ev_q = extracted_evidence_quality if extracted_evidence_quality is not None else signals.get("evidence_quality")

        if evidence_mode == "required" or evidence_needed:
            if not ev_cnt or int(ev_cnt) <= 0:
                reasons.append("evidence_required_but_missing")
                v = "REJECT" if score < th["reject"] else "DEFER"
                return VerdictResult(verdict=v, score=score, thresholds=th, reasons=reasons)

            if ev_q is not None and float(ev_q) < 0.35:
                reasons.append(f"evidence_quality_low({float(ev_q):.2f})")
                score = clamp01(score - 0.10)

        # risk gate
        risk_score = signals.get("risk_score")
        try:
            r = float(risk_score) if risk_score is not None else None
        except Exception:
            r = None
        if r is not None and r >= 0.85:
            reasons.append("risk_gate_high")
            score = clamp01(score - 0.08)

        # threshold decision
        if score >= th["commit"]:
            verdict = "COMMIT"
        elif score >= th["defer"]:
            verdict = "DEFER"
        else:
            verdict = "REJECT"

        reasons.append(f"threshold_decision(score={score:.3f})")
        return VerdictResult(verdict=verdict, score=score, thresholds=th, reasons=reasons)


# 편의 함수
_engine: Optional[VerdictEngine] = None


def get_engine(states_path: Optional[str] = None) -> VerdictEngine:
    global _engine
    if _engine is None:
        _engine = VerdictEngine(states_path)
    return _engine


def decide_verdict(
    chosen_state: str,
    state_score: float,
    signals: Dict[str, Any],
    evidence_count: Optional[int] = None,
    evidence_quality: Optional[float] = None,
) -> VerdictResult:
    """편의 함수: verdict 결정"""
    return get_engine().decide(
        chosen_state=chosen_state,
        state_score=state_score,
        signals=signals,
        extracted_evidence_count=evidence_count,
        extracted_evidence_quality=evidence_quality
    )
