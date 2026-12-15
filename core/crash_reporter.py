"""
Crash Reporter - 예외 발생 시 웹훅 알림 + Circuit Breaker 연동

Usage:
    from core.crash_reporter import run_with_crash_report
    
    def main():
        # 실제 작업
        pass
    
    if __name__ == "__main__":
        exit(run_with_crash_report("script_name", main))
"""

import os
import sys
import traceback
from datetime import datetime, timezone, timedelta
from typing import Callable, Any, List, Optional, Dict

from core.notify_webhook import notify_error
from core.circuit_breaker import CircuitBreaker, BreakerConfig


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


def run_with_crash_report(
    script_name: str,
    func: Callable[[], Any],
    extra_env_keys: Optional[List[str]] = None,
    use_circuit_breaker: bool = True,
    breaker_threshold: int = 3,
) -> int:
    """
    함수를 실행하고 예외 발생 시 알림 + Circuit Breaker 기록.
    
    Args:
        script_name: 스크립트 이름 (알림에 표시)
        func: 실행할 함수
        extra_env_keys: 알림에 포함할 환경변수 키 목록
        use_circuit_breaker: Circuit Breaker 사용 여부
        breaker_threshold: 연속 실패 임계값
    
    Returns:
        0: 성공, 1: 실패
    """
    extra_env_keys = extra_env_keys or []
    
    # Circuit Breaker 초기화
    breaker = None
    if use_circuit_breaker:
        breaker = CircuitBreaker(BreakerConfig(fail_threshold=breaker_threshold))
        
        # 이미 tripped 상태면 실행 안 함
        if breaker.is_tripped():
            print(f"⚠️ Circuit breaker is tripped. Run 'python -m core.circuit_breaker reset' to recover.")
            return 1
    
    try:
        func()
        
        # 성공 기록
        if breaker:
            breaker.record_success()
        
        return 0
    
    except SystemExit as e:
        # 명시적 exit은 예외로 처리 안 함
        if breaker and (e.code is None or e.code == 0):
            breaker.record_success()
        return e.code if isinstance(e.code, int) else 0
    
    except KeyboardInterrupt:
        print("\n⚠️ Interrupted")
        return 130
    
    except Exception as e:
        # 에러 정보 수집
        exc_type = type(e).__name__
        exc_msg = str(e)
        tb = traceback.format_exc()
        
        # 환경변수 수집
        env_info = {}
        for key in extra_env_keys:
            val = os.getenv(key)
            if val:
                # 민감 정보 마스킹
                if "WEBHOOK" in key or "SECRET" in key or "TOKEN" in key:
                    env_info[key] = val[:10] + "..." if len(val) > 10 else "***"
                else:
                    env_info[key] = val
        
        # 콘솔 출력
        print(f"\n❌ CRASH in {script_name}")
        print(f"   {exc_type}: {exc_msg}")
        print("-" * 60)
        print(tb)
        
        # 웹훅 알림
        notify_error(
            title=f"🔴 CRASH: {script_name}",
            message=f"{exc_type}: {exc_msg}",
            extra={
                "traceback": tb[-1500:],  # 마지막 1500자
                "env": env_info,
                "ts": now_kst_iso(),
            }
        )
        
        # Circuit Breaker 기록
        if breaker:
            breaker.record_failure(f"{exc_type}: {exc_msg}")
        
        return 1


def guarded_main(
    main_func: Callable[[], Any],
    script_name: str = "script",
    env_keys: Optional[List[str]] = None,
) -> int:
    """
    간단한 래퍼
    
    Usage:
        if __name__ == "__main__":
            exit(guarded_main(main, "shadow_promote_guard"))
    """
    return run_with_crash_report(
        script_name=script_name,
        func=main_func,
        extra_env_keys=env_keys or ["WINDOW", "MIN_SAMPLES", "APPLY", "DISCORD_WEBHOOK_URL"],
    )
