#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Guard All Orchestrator + Markdown Report

단일 명령으로 전체 가드 파이프라인 실행 + 리포트 저장:
  1) health_ping
  2) shadow_promote_guard (dry/apply)
  3) auto_rollback_guard auto
  4) shadow_compare_report

특징:
  - 단계별 실행 결과 출력
  - 마크다운 리포트 자동 저장 (logs/reports/)
  - 실패 시 웹훅 알림
  - Circuit Breaker 연동

Usage:
  python tools/guard_all.py              # 드라이런
  APPLY=1 python tools/guard_all.py      # 승격 포함
  STOP_ON_FAIL=0 python tools/guard_all.py  # 실패해도 계속

Env:
  APPLY=0|1              # 승격 적용 여부
  STOP_ON_FAIL=1|0       # 실패 시 중단 (기본 1)
  WINDOW=500             # 섀도우 윈도우
  MIN_SAMPLES=200        # 최소 샘플
  ROLL_WINDOW=200        # 롤백 윈도우
  MIN_LABELLED=50        # 최소 레이블 샘플
  USE_BREAKER=1|0        # Circuit Breaker 사용 (기본 1)
  REPORTS_DIR=logs/reports  # 리포트 저장 디렉토리
  RUN_REPLAY=0|1         # replay_compare_report 포함
  RUN_STATE_MATRIX=0|1   # state_transition_matrix 포함
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.notify_webhook import notify_success, notify_error
from core.report_writer import MarkdownReportWriter, StepResult


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


def env_bool(name: str, default: str = "0") -> bool:
    return os.getenv(name, default) in ("1", "true", "yes", "y", "on")


def run_step(name: str, cmd: List[str], env_extra: Optional[Dict[str, str]] = None) -> Tuple[int, str]:
    """단계 실행"""
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    
    print(f"\n{'='*70}")
    print(f"🔄 {name}")
    print(f"{'='*70}")
    
    try:
        result = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            timeout=120,  # 2분 타임아웃
        )
        output = result.stdout
        if result.stderr:
            output += f"\n[stderr]\n{result.stderr}"
        
        print(output)
        return result.returncode, output
    
    except subprocess.TimeoutExpired:
        msg = "TIMEOUT (120s)"
        print(f"⚠️ {msg}")
        return 1, msg
    except Exception as e:
        msg = f"ERROR: {e}"
        print(f"❌ {msg}")
        return 1, msg


def main():
    stop_on_fail = env_bool("STOP_ON_FAIL", "1")
    apply_promote = env_bool("APPLY", "0")
    use_breaker = env_bool("USE_BREAKER", "1")
    run_replay = env_bool("RUN_REPLAY", "0")
    run_state_matrix = env_bool("RUN_STATE_MATRIX", "0")
    
    # 환경변수
    window = os.getenv("WINDOW", "500")
    min_samples = os.getenv("MIN_SAMPLES", "200")
    roll_window = os.getenv("ROLL_WINDOW", "200")
    min_labelled = os.getenv("MIN_LABELLED", "50")
    reports_dir = os.getenv("REPORTS_DIR", "logs/reports")
    
    shadow_log = os.getenv("SHADOW_LOG", "logs/shadow_compare.jsonl")
    log = os.getenv("LOG", "logs/audit_trail.labeled.jsonl")
    base = os.getenv("BASE", "config/states.standard.json")
    tuned = os.getenv("TUNED", "config/states.standard.tuned.json")
    
    # Circuit Breaker
    breaker = None
    if use_breaker:
        try:
            from core.circuit_breaker import CircuitBreaker, BreakerConfig
            breaker = CircuitBreaker(BreakerConfig(fail_threshold=3))
            
            if breaker.is_tripped():
                print("⚠️ Circuit breaker is tripped!")
                print("   Run: python -m core.circuit_breaker reset")
                return 1
        except Exception:
            pass
    
    # Report Writer
    writer = MarkdownReportWriter(reports_dir=reports_dir)
    step_results: List[StepResult] = []
    
    # 단계 정의
    steps = [
        ("health_ping", ["python3", "tools/health_ping.py"], {}),
        
        (f"shadow_promote_guard ({'APPLY' if apply_promote else 'DRY'})", 
         ["python3", "tools/shadow_promote_guard.py"],
         {"WINDOW": window, "MIN_SAMPLES": min_samples, "APPLY": "1" if apply_promote else "0"}),
        
        ("auto_rollback_guard auto",
         ["python3", "tools/auto_rollback_guard.py", "auto"],
         {"WINDOW": roll_window, "MIN_LABELLED": min_labelled}),
        
        ("shadow_compare_report",
         ["python3", "tools/shadow_compare_report.py"],
         {"LOG": shadow_log, "WINDOW": window}),
    ]
    
    # 옵션 단계
    if run_replay:
        steps.append((
            "replay_compare_report",
            ["python3", "tools/replay_compare_report.py"],
            {"LOG": log, "BASE": base, "TUNED": tuned}
        ))
    
    if run_state_matrix:
        steps.append((
            "replay_state_transition_matrix",
            ["python3", "tools/replay_state_transition_matrix.py"],
            {"LOG": log, "BASE": base, "TUNED": tuned}
        ))
    
    # 실행
    summary = []
    failed = False
    fail_step = None
    
    meta = {
        "ts": now_kst_iso(),
        "apply_promote": apply_promote,
        "stop_on_fail": stop_on_fail,
        "env": {
            "WINDOW": window,
            "MIN_SAMPLES": min_samples,
            "ROLL_WINDOW": roll_window,
            "MIN_LABELLED": min_labelled,
            "RUN_REPLAY": run_replay,
            "RUN_STATE_MATRIX": run_state_matrix,
        }
    }
    
    for name, cmd, env_extra in steps:
        code, output = run_step(name, cmd, env_extra)
        
        step_results.append(StepResult(
            name=name,
            cmd=cmd,
            env_overrides=env_extra,
            code=code,
            output=output
        ))
        
        ok = (code == 0)
        summary.append({"step": name, "ok": ok, "code": code})
        
        if not ok:
            failed = True
            fail_step = name
            
            if breaker:
                try:
                    breaker.record_failure(f"{name} failed (code={code})")
                except Exception:
                    pass
            
            # 실패 시 즉시 리포트 저장
            meta["status"] = "FAILED"
            meta["failed_step"] = fail_step
            report_path = writer.write(
                title="Guard All Report",
                meta=meta,
                steps=step_results
            )
            
            # 웹훅 알림
            notify_error(
                title=f"🔴 GUARD_ALL FAILED: {name}",
                message=f"code={code}\nreport: {report_path.name}",
                extra={
                    "ts": now_kst_iso(),
                    "report_path": str(report_path),
                    "cmd": " ".join(cmd),
                    "summary": summary,
                }
            )
            
            if stop_on_fail:
                print(f"\n❌ Stopped at: {name}")
                print(f"📄 Report saved: {report_path}")
                return 1
        else:
            if breaker:
                try:
                    breaker.record_success()
                except Exception:
                    pass
    
    # 최종 리포트 저장
    meta["status"] = "FAILED" if failed else "OK"
    if fail_step:
        meta["failed_step"] = fail_step
    
    report_path = writer.write(
        title="Guard All Report",
        meta=meta,
        steps=step_results
    )
    
    # 결과 출력
    print("\n" + "="*70)
    print("📋 GUARD ALL SUMMARY")
    print("="*70)
    
    for item in summary:
        status = "✅" if item["ok"] else "❌"
        print(f"  {status} {item['step']}")
    
    print(f"\n📄 Report saved: {report_path}")
    
    if not failed:
        print("\n✅ All steps completed successfully!")
        notify_success(
            title="✅ GUARD_ALL OK",
            message=f"All {len(steps)} steps completed\nreport: {report_path.name}",
            extra={
                "ts": now_kst_iso(),
                "report_path": str(report_path),
                "summary": summary
            }
        )
        return 0
    else:
        print(f"\n⚠️ Some steps failed (STOP_ON_FAIL={stop_on_fail})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
