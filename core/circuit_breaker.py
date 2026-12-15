"""
Circuit Breaker - 연속 실패 시 shadow_mode 자동 OFF

연속 N회 실패 시:
1. shadow_mode = false로 전환
2. 웹훅 알림
3. 수동 복구 필요

Usage:
    breaker = CircuitBreaker()
    try:
        main()
        breaker.record_success()
    except Exception as e:
        breaker.record_failure(str(e))
        raise
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, Any, Optional, List

from core.notify_webhook import notify_error


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


@dataclass
class BreakerConfig:
    """Circuit Breaker 설정"""
    state_file: str = "logs/circuit_breaker.json"
    router_file: str = "config/active_states.json"
    fail_threshold: int = 3  # 연속 N회 실패 시 차단
    reset_on_success: bool = True  # 성공 시 카운트 리셋


@dataclass
class BreakerState:
    """Circuit Breaker 상태"""
    consecutive_failures: int = 0
    last_failure_ts: str = ""
    last_failure_reason: str = ""
    tripped: bool = False
    tripped_ts: str = ""
    failure_history: List[Dict[str, Any]] = field(default_factory=list)


class CircuitBreaker:
    """
    Circuit Breaker 패턴 구현
    
    - 연속 실패 카운트 추적
    - threshold 초과 시 shadow_mode OFF
    - 웹훅 알림
    """
    
    def __init__(self, cfg: BreakerConfig = None):
        self.cfg = cfg or BreakerConfig()
        self.state_path = Path(self.cfg.state_file)
        self.router_path = Path(self.cfg.router_file)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
    
    def _load_state(self) -> BreakerState:
        if not self.state_path.exists():
            return BreakerState()
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return BreakerState(
                consecutive_failures=data.get("consecutive_failures", 0),
                last_failure_ts=data.get("last_failure_ts", ""),
                last_failure_reason=data.get("last_failure_reason", ""),
                tripped=data.get("tripped", False),
                tripped_ts=data.get("tripped_ts", ""),
                failure_history=data.get("failure_history", [])[:10],  # 최근 10개만
            )
        except Exception:
            return BreakerState()
    
    def _save_state(self, state: BreakerState) -> None:
        data = {
            "consecutive_failures": state.consecutive_failures,
            "last_failure_ts": state.last_failure_ts,
            "last_failure_reason": state.last_failure_reason,
            "tripped": state.tripped,
            "tripped_ts": state.tripped_ts,
            "failure_history": state.failure_history[:10],
        }
        self.state_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
    
    def _load_router(self) -> Dict[str, Any]:
        if not self.router_path.exists():
            return {}
        return json.loads(self.router_path.read_text(encoding="utf-8"))
    
    def _save_router(self, doc: Dict[str, Any]) -> None:
        self.router_path.parent.mkdir(parents=True, exist_ok=True)
        self.router_path.write_text(
            json.dumps(doc, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
    
    def is_tripped(self) -> bool:
        """Circuit이 열려있는지 (차단 상태인지)"""
        return self._load_state().tripped
    
    def get_status(self) -> Dict[str, Any]:
        """현재 상태 조회"""
        state = self._load_state()
        return {
            "consecutive_failures": state.consecutive_failures,
            "tripped": state.tripped,
            "tripped_ts": state.tripped_ts,
            "last_failure_reason": state.last_failure_reason,
            "threshold": self.cfg.fail_threshold,
        }
    
    def record_success(self) -> None:
        """성공 기록 - 카운트 리셋"""
        state = self._load_state()
        
        if self.cfg.reset_on_success:
            state.consecutive_failures = 0
        
        # tripped 상태는 수동 리셋 필요 (자동 복구 안 함)
        self._save_state(state)
    
    def record_failure(self, reason: str) -> Optional[str]:
        """
        실패 기록
        
        Returns:
            차단 시 메시지, 아니면 None
        """
        state = self._load_state()
        
        state.consecutive_failures += 1
        state.last_failure_ts = now_kst_iso()
        state.last_failure_reason = reason
        state.failure_history.insert(0, {
            "ts": now_kst_iso(),
            "reason": reason[:200],
        })
        state.failure_history = state.failure_history[:10]
        
        # 이미 tripped 상태면 카운트만 증가
        if state.tripped:
            self._save_state(state)
            return None
        
        # threshold 초과 시 차단
        if state.consecutive_failures >= self.cfg.fail_threshold:
            state.tripped = True
            state.tripped_ts = now_kst_iso()
            self._save_state(state)
            
            # shadow_mode OFF
            if self.router_path.exists():
                router = self._load_router()
                router["shadow_mode"] = False
                router["last_switch_reason"] = f"circuit_breaker: {reason[:100]}"
                router["last_switch_ts"] = now_kst_iso()
                self._save_router(router)
            
            msg = f"Circuit breaker tripped after {state.consecutive_failures} failures"
            
            # 웹훅 알림
            notify_error(
                title="🔴 CIRCUIT BREAKER TRIPPED",
                message=f"shadow_mode disabled\n연속 {state.consecutive_failures}회 실패",
                extra={
                    "reason": reason[:200],
                    "consecutive_failures": state.consecutive_failures,
                    "threshold": self.cfg.fail_threshold,
                }
            )
            
            print(f"⚠️ {msg}")
            return msg
        
        self._save_state(state)
        return None
    
    def reset(self) -> None:
        """수동 리셋 - tripped 상태 해제"""
        state = self._load_state()
        state.consecutive_failures = 0
        state.tripped = False
        state.tripped_ts = ""
        self._save_state(state)
        
        # shadow_mode 다시 켜기
        if self.router_path.exists():
            router = self._load_router()
            router["shadow_mode"] = True
            router["last_switch_reason"] = "circuit_breaker_reset"
            router["last_switch_ts"] = now_kst_iso()
            self._save_router(router)
        
        print("✅ Circuit breaker reset")


# CLI
if __name__ == "__main__":
    import sys
    
    breaker = CircuitBreaker()
    
    if len(sys.argv) < 2:
        print("Usage: python -m core.circuit_breaker <command>")
        print()
        print("Commands:")
        print("  status - 현재 상태 조회")
        print("  reset  - 차단 해제")
        print("  test   - 테스트 실패 기록")
        sys.exit(0)
    
    cmd = sys.argv[1]
    
    if cmd == "status":
        status = breaker.get_status()
        print(json.dumps(status, ensure_ascii=False, indent=2))
    
    elif cmd == "reset":
        breaker.reset()
    
    elif cmd == "test":
        result = breaker.record_failure("test failure")
        if result:
            print(result)
        else:
            print(f"Recorded failure. Count: {breaker.get_status()['consecutive_failures']}")
