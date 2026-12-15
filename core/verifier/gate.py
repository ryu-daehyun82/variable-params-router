"""
판정 게이트 (Verifier Gate)
- COMMIT / DEFER / REJECT 최종 판정
"""
from typing import Dict, Any, Optional
from enum import Enum


class Verdict(Enum):
    COMMIT = "COMMIT"   # 확정/실행
    DEFER = "DEFER"     # 보류/관망
    REJECT = "REJECT"   # 거부/안함


class VerifierGate:
    """상태 기반 판정 게이트"""
    
    def __init__(self, state: Dict[str, Any]):
        self.state = state
    
    def judge(
        self,
        model_response: str,
        confidence: float = 0.5,
        evidence_count: int = 0,
        signals: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        판정 수행
        
        Returns:
            {
                "verdict": "COMMIT" | "DEFER" | "REJECT",
                "reason": str,
                "confidence": float,
                "requires_followup": bool
            }
        """
        signals = signals or {}
        
        # 상태에서 요구사항 추출
        evidence_required = self.state.get("evidence") == "required"
        risk_level = self.state.get("risk", "mid")
        assertiveness = self.state.get("assertiveness", "balanced")
        
        # 기본 판정
        verdict = Verdict.COMMIT
        reason = "default_commit"
        requires_followup = False
        
        # 1. 근거 부족 시
        if evidence_required and evidence_count < 1:
            verdict = Verdict.DEFER
            reason = "evidence_required_but_missing"
            requires_followup = True
        
        # 2. 신뢰도 기반 판정
        if assertiveness == "conservative":
            # 보수적: 높은 신뢰도 요구
            if confidence < 0.8:
                verdict = Verdict.DEFER
                reason = f"confidence_too_low_{confidence:.2f}"
            if confidence < 0.5:
                verdict = Verdict.REJECT
                reason = f"confidence_very_low_{confidence:.2f}"
        elif assertiveness == "balanced":
            # 균형: 중간 신뢰도 요구
            if confidence < 0.6:
                verdict = Verdict.DEFER
                reason = f"confidence_below_threshold_{confidence:.2f}"
        # open: 낮은 신뢰도도 허용
        
        # 3. 고위험 상태에서 추가 제약
        if risk_level == "high":
            if confidence < 0.9:
                verdict = Verdict.DEFER
                reason = f"high_risk_requires_high_confidence_{confidence:.2f}"
                requires_followup = True
        
        # 4. 조건부 감지 시
        if signals.get("conditional_detected") and self.state.get("conditional_guard") == "on":
            if verdict == Verdict.COMMIT:
                verdict = Verdict.DEFER
                reason = "conditional_statement_detected"
                requires_followup = True
        
        # 5. DEFER 과잉 감지 시
        if signals.get("over_defer"):
            # 이미 너무 많이 DEFER했으면 강제 결정 유도
            if verdict == Verdict.DEFER:
                reason += "_but_over_defer_detected"
                requires_followup = True
        
        return {
            "verdict": verdict.value,
            "reason": reason,
            "confidence": confidence,
            "evidence_count": evidence_count,
            "requires_followup": requires_followup,
            "state_id": self.state.get("state_id"),
        }


def judge(
    state: Dict[str, Any],
    model_response: str,
    confidence: float = 0.5,
    evidence_count: int = 0,
    signals: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """편의 함수"""
    gate = VerifierGate(state)
    return gate.judge(model_response, confidence, evidence_count, signals)
