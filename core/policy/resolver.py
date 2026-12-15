"""
상태 전이 결정기 (State Resolver)
- signals + context → next_state_id 결정
"""
from typing import Dict, Any, Optional, List
from .registry import get_state, get_default_state, get_all_states


class StateResolver:
    """신호와 컨텍스트를 기반으로 다음 상태 결정"""
    
    def __init__(self):
        self.current_state_id = "general_balanced_v1"
        self.transition_history: List[Dict[str, Any]] = []
    
    def resolve(
        self,
        signals: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        신호와 컨텍스트로 다음 상태 결정
        
        signals 예시:
        {
            "over_defer": True,
            "domain": "trading",
            "risk_level": "high",
            "conditional_detected": False
        }
        """
        context = context or {}
        next_state_id = self.current_state_id
        reason = "no_change"
        
        # 1. 도메인 기반 전이 (최우선)
        domain = signals.get("domain") or context.get("domain")
        if domain:
            domain_state_map = {
                "trading": "trading_conservative_v1",
                "security": "security_strict_v1",
                "quran": "quran_strict_v1",
                "care": "care_balanced_v1",
                "creative": "creative_open_v1",
                "qa": "qa_strict_v1",
            }
            if domain in domain_state_map:
                next_state_id = domain_state_map[domain]
                reason = f"domain_{domain}"
        
        # 2. 위험도 기반 전이
        if signals.get("risk_level") == "high":
            next_state_id = "qa_strict_v1"
            reason = "high_risk_detected"
        
        # 3. DEFER 과잉 시 근거 모드로
        if signals.get("over_defer"):
            next_state_id = "general_evidence_v1"
            reason = "over_defer"
        
        # 4. 조건부 사실 감지 시 엄격 모드
        if signals.get("conditional_detected"):
            current = get_state(self.current_state_id) or {}
            if current.get("conditional_guard") != "on":
                next_state_id = "qa_strict_v1"
                reason = "conditional_guard_activated"
        
        # 전이 기록
        if next_state_id != self.current_state_id:
            self.transition_history.append({
                "from": self.current_state_id,
                "to": next_state_id,
                "reason": reason,
                "signals": signals,
            })
            self.current_state_id = next_state_id
        
        return {
            "state_id": next_state_id,
            "state": get_state(next_state_id) or get_default_state(),
            "reason": reason,
            "changed": next_state_id != self.current_state_id,
        }
    
    def get_current_state(self) -> Dict[str, Any]:
        """현재 상태 반환"""
        return get_state(self.current_state_id) or get_default_state()
    
    def force_state(self, state_id: str, reason: str = "manual"):
        """강제 상태 변경 (사람 승인용)"""
        if get_state(state_id):
            self.transition_history.append({
                "from": self.current_state_id,
                "to": state_id,
                "reason": reason,
                "manual": True,
            })
            self.current_state_id = state_id
    
    def get_history(self) -> List[Dict[str, Any]]:
        """전이 이력 반환"""
        return self.transition_history.copy()
