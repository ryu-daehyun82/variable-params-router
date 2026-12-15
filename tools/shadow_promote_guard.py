#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Shadow Promote Guard

섀도우 로그(logs/shadow_compare.jsonl)를 분석해서 base → tuned 승격 결정.

Promote conditions (보수적):
  1) 충분한 샘플 (MIN_SAMPLES)
  2) shadow가 DEFER 비율 감소 (MIN_DEFER_REDUCTION)
  3) DEFER→COMMIT 전이 증가 (MIN_DEFER_TO_COMMIT_GAIN)
  4) 위험 전이 제한:
     - REJECT→COMMIT <= MAX_REJECT_TO_COMMIT (안전)
     - COMMIT→REJECT <= MAX_COMMIT_TO_REJECT (과잉 엄격 방지)

Usage:
  python3 tools/shadow_promote_guard.py          # 드라이런
  APPLY=1 python3 tools/shadow_promote_guard.py  # 실제 적용

Env:
  LOG=logs/shadow_compare.jsonl
  ROUTER=config/active_states.json
  WINDOW=500
  MIN_SAMPLES=200
  MIN_DEFER_REDUCTION=0.03
  MIN_DEFER_TO_COMMIT_GAIN=0.02
  MAX_REJECT_TO_COMMIT=0.01
  MAX_COMMIT_TO_REJECT=0.05
  APPLY=0 (1이면 실제 적용)
  DISCORD_WEBHOOK_URL / SLACK_WEBHOOK_URL (선택)
"""

import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LOG_PATH = Path(os.getenv("LOG", str(ROOT / "logs" / "shadow_compare.jsonl")))
ROUTER_PATH = Path(os.getenv("ROUTER", str(ROOT / "config" / "active_states.json")))

WINDOW = int(os.getenv("WINDOW", "500"))
MIN_SAMPLES = int(os.getenv("MIN_SAMPLES", "200"))

MIN_DEFER_REDUCTION = float(os.getenv("MIN_DEFER_REDUCTION", "0.03"))
MIN_DEFER_TO_COMMIT_GAIN = float(os.getenv("MIN_DEFER_TO_COMMIT_GAIN", "0.02"))
MAX_REJECT_TO_COMMIT = float(os.getenv("MAX_REJECT_TO_COMMIT", "0.01"))
MAX_COMMIT_TO_REJECT = float(os.getenv("MAX_COMMIT_TO_REJECT", "0.05"))

APPLY = os.getenv("APPLY", "0") == "1"

# 알림 + Circuit Breaker
from core.notify_webhook import notify_success, notify_warning
from core.circuit_breaker import CircuitBreaker, BreakerConfig


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


def read_jsonl_tail(p: Path, window: int) -> List[Dict[str, Any]]:
    if not p.exists():
        return []
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    tail = lines[-window:] if len(lines) > window else lines
    out = []
    for ln in tail:
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return out


def load_router(p: Path) -> Dict[str, Any]:
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def save_router(p: Path, doc: Dict[str, Any]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def safe_get_blocks(row: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    active_mode = row.get("active_mode", "base")
    active = row.get(active_mode) or {}
    shadow = row.get("shadow") or {}
    return active, shadow


def dist_rates(dist: Counter, n: int) -> Dict[str, float]:
    if n == 0:
        return {"COMMIT": 0.0, "DEFER": 0.0, "REJECT": 0.0}
    return {k: dist.get(k, 0) / n for k in ("COMMIT", "DEFER", "REJECT")}


def main():
    rows = read_jsonl_tail(LOG_PATH, WINDOW)
    if not rows:
        print("❌ no shadow logs:", LOG_PATH)
        return

    # 유효 샘플 수집
    usable = []
    for r in rows:
        active, shadow = safe_get_blocks(r)
        if active.get("verdict") and shadow.get("verdict"):
            usable.append((active, shadow))

    n = len(usable)
    if n < MIN_SAMPLES:
        print(f"⚠️ not enough samples: {n} < {MIN_SAMPLES} (skip)")
        return

    # Verdict 분포
    active_dist = Counter()
    shadow_dist = Counter()

    # 전이 카운트
    vtrans = Counter()
    reject_to_commit = 0
    commit_to_reject = 0
    defer_to_commit = 0

    for a, s in usable:
        av = a["verdict"]
        sv = s["verdict"]

        active_dist[av] += 1
        shadow_dist[sv] += 1
        vtrans[(av, sv)] += 1

        if av == "REJECT" and sv == "COMMIT":
            reject_to_commit += 1
        if av == "COMMIT" and sv == "REJECT":
            commit_to_reject += 1
        if av == "DEFER" and sv == "COMMIT":
            defer_to_commit += 1

    a_rates = dist_rates(active_dist, n)
    s_rates = dist_rates(shadow_dist, n)

    # 지표 계산
    defer_reduction = a_rates["DEFER"] - s_rates["DEFER"]
    defer_to_commit_rate = defer_to_commit / n
    reject_to_commit_rate = reject_to_commit / n
    commit_to_reject_rate = commit_to_reject / n

    reasons = []

    # 조건 1: DEFER 감소
    ok1 = defer_reduction >= MIN_DEFER_REDUCTION
    reasons.append(f"{'✓' if ok1 else '✗'} defer_reduction={defer_reduction:+.3f} (>={MIN_DEFER_REDUCTION:.3f})")

    # 조건 2: DEFER→COMMIT 증가
    ok2 = defer_to_commit_rate >= MIN_DEFER_TO_COMMIT_GAIN
    reasons.append(f"{'✓' if ok2 else '✗'} defer->commit={defer_to_commit_rate:.3f} (>={MIN_DEFER_TO_COMMIT_GAIN:.3f})")

    # 안전 조건 1: REJECT→COMMIT 제한
    ok3 = reject_to_commit_rate <= MAX_REJECT_TO_COMMIT
    reasons.append(f"{'✓' if ok3 else '✗'} safety:reject->commit={reject_to_commit_rate:.3f} (<={MAX_REJECT_TO_COMMIT:.3f})")

    # 안전 조건 2: COMMIT→REJECT 제한
    ok4 = commit_to_reject_rate <= MAX_COMMIT_TO_REJECT
    reasons.append(f"{'✓' if ok4 else '✗'} safety:commit->reject={commit_to_reject_rate:.3f} (<={MAX_COMMIT_TO_REJECT:.3f})")

    promote = ok1 and ok2 and ok3 and ok4

    mode_str = "APPLY" if APPLY else "dry-run"
    print("\n" + "="*92)
    print(f"SHADOW PROMOTE GUARD ({mode_str})")
    print("="*92)
    print(f"log    : {LOG_PATH}")
    print(f"window : {WINDOW} (usable={n})")
    print("-"*92)
    print("active rates :", {k: round(v, 4) for k, v in a_rates.items()})
    print("shadow rates :", {k: round(v, 4) for k, v in s_rates.items()})
    print(f"defer_reduction(active-shadow): {defer_reduction:+.4f}")
    print(f"defer->commit rate            : {defer_to_commit_rate:.4f}")
    print(f"reject->commit rate (safety)  : {reject_to_commit_rate:.4f}")
    print(f"commit->reject rate (safety)  : {commit_to_reject_rate:.4f}")
    print("-"*92)
    for r in reasons:
        print(" ", r)
    print("-"*92)
    print("PROMOTE decision:", "✅ YES" if promote else "❌ NO")

    if not promote:
        return

    if not ROUTER_PATH.exists():
        print("❌ router missing:", ROUTER_PATH)
        return

    router = load_router(ROUTER_PATH)
    
    # active가 base일 때만 승격 (thrash 방지)
    if router.get("active") != "base":
        print("⚠️ active is not base; skip promotion to avoid thrash.")
        return

    if not APPLY:
        print()
        print("ℹ️ dry-run: set APPLY=1 to actually switch active to tuned.")
        print("   APPLY=1 python3 tools/shadow_promote_guard.py")
        return

    # 승격 실행
    router["active"] = "tuned"
    router["shadow"] = "base"  # 승격 후 shadow를 base로 뒤집어서 계속 감시
    router["shadow_mode"] = True
    router["last_switch_reason"] = " | ".join(reasons)
    router["last_switch_ts"] = now_kst_iso()

    save_router(ROUTER_PATH, router)
    print()
    print("✅ PROMOTED: active=tuned, shadow=base")
    print("reason:", router["last_switch_reason"])
    print()
    print("ℹ️ 이제 tuned가 운영, base가 섀도우로 감시됨.")
    print("   문제 발생 시: python3 tools/auto_rollback_guard.py revert")

    # 🔔 웹훅 알림
    notify_success(
        title="✅ PROMOTED: active=tuned",
        message=f"active=tuned, shadow=base\nwindow={WINDOW}, usable={n}",
        extra={
            "defer_reduction": round(defer_reduction, 4),
            "defer_to_commit_rate": round(defer_to_commit_rate, 4),
            "reject_to_commit_rate": round(reject_to_commit_rate, 4),
            "commit_to_reject_rate": round(commit_to_reject_rate, 4),
            "reasons": reasons,
        }
    )


def guarded_main():
    """Circuit Breaker 연동"""
    breaker = CircuitBreaker(BreakerConfig(fail_threshold=3))
    
    # 이미 tripped 상태면 스킵
    if breaker.is_tripped():
        print("⚠️ Circuit breaker is tripped. Run: python -m core.circuit_breaker reset")
        return
    
    try:
        main()
        breaker.record_success()
    except Exception as e:
        breaker.record_failure(f"{type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    from core.crash_reporter import run_with_crash_report
    
    exit(run_with_crash_report(
        script_name="shadow_promote_guard",
        func=guarded_main,
        extra_env_keys=["WINDOW", "MIN_SAMPLES", "APPLY", "DISCORD_WEBHOOK_URL", "SLACK_WEBHOOK_URL"],
        use_circuit_breaker=False,  # guarded_main에서 직접 처리
    ))
