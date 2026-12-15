#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Health Ping (Self-test)

shadow_mode가 OFF여도 시스템이 살아있는지 확인.
LLM 호출 없이 파이프라인 정상 동작 검증.

검증 항목:
  - router config 파싱
  - states 파일 파싱
  - selector.select() 동작
  - verdict_engine.decide() 동작
  - 로그 디렉토리 쓰기 가능

Usage:
  python tools/health_ping.py

Env:
  ROUTER=config/active_states.json
  PING_LOG=logs/health_ping.jsonl
"""

import json
import os
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.config_router import load_router, load_active_states_path
from core.state_selector import StateSelector
from core.verdict_engine import VerdictEngine
from core.notify_webhook import notify_error


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


def append_jsonl(path: Path, rec: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main():
    router_path = os.getenv("ROUTER", str(ROOT / "config" / "active_states.json"))
    ping_log = Path(os.getenv("PING_LOG", str(ROOT / "logs" / "health_ping.jsonl")))
    
    errors = []
    result = {}
    
    # 1. Router 로드
    try:
        router = load_router(router_path)
        result["router_active"] = router.get("active")
        result["shadow_mode"] = router.get("shadow_mode")
    except Exception as e:
        errors.append(f"router load failed: {e}")
        router = {}
    
    # 2. Active states path
    try:
        active_states_path = load_active_states_path(router_path)
        result["active_states_path"] = active_states_path
    except Exception as e:
        errors.append(f"active_states_path failed: {e}")
        active_states_path = str(ROOT / "config" / "states.standard.json")
    
    # 3. 로그 디렉토리 쓰기 테스트
    try:
        ping_log.parent.mkdir(parents=True, exist_ok=True)
        test_file = ping_log.parent / ".write_test"
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink(missing_ok=True)
    except Exception as e:
        errors.append(f"log write test failed: {e}")
    
    # 4. 합성 signals로 selector 테스트
    signals = {
        "domain": "trading",
        "risk_score": 0.5,
        "missing_data": False,
        "high_uncertainty": False,
        "evidence_needed": False,
        "evidence_count": 1,
        "evidence_quality": 0.8,
    }
    
    try:
        selector = StateSelector(active_states_path)
        sel = selector.select(signals, top_k=1)
        state = sel["chosen_state"]
        top_score = (sel.get("candidates") or [{}])[0].get("score", 0.0)
        result["chosen_state"] = state
        result["score"] = round(float(top_score), 4)
    except Exception as e:
        errors.append(f"selector failed: {e}")
        state = None
        top_score = 0.0
    
    # 5. Verdict engine 테스트
    try:
        engine = VerdictEngine(active_states_path)
        v = engine.decide(
            chosen_state=state or "unknown",
            state_score=float(top_score),
            signals=signals,
            extracted_evidence_count=signals["evidence_count"],
            extracted_evidence_quality=signals["evidence_quality"],
        )
        result["verdict"] = v.verdict
        result["verdict_score"] = round(v.score, 4)
    except Exception as e:
        errors.append(f"verdict_engine failed: {e}")
    
    # 결과 기록
    status = "ok" if not errors else "error"
    rec = {
        "ts": now_kst_iso(),
        "status": status,
        "errors": errors,
        **result,
    }
    
    append_jsonl(ping_log, rec)
    
    if errors:
        print("❌ Health ping FAILED")
        for err in errors:
            print(f"   - {err}")
        return 1
    
    print("✅ Health ping OK")
    print(json.dumps(rec, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        code = main()
        sys.exit(code)
    except Exception as e:
        notify_error(
            title="🔴 HEALTH PING FAILED",
            message=f"{type(e).__name__}: {e}",
            extra={"ts": now_kst_iso()}
        )
        raise
