#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Auto Rollback Guard v2 - 운영 안전장치 (Label + Verdict 통합)

두 가지 품질 지표 모두 사용:
1. Label 기반 (outcome.label): good_rate, bad_overdefer_rate, bad_overcommit_rate
2. Verdict 기반: COMMIT/DEFER/REJECT 분포

Reference Snapshot 방식:
- 첫 실행 시 현재 품질을 reference로 저장
- 이후 실행에서 reference 대비 악화 감지 → 롤백

Commands:
  check   - 현재 상태 점검 (롤백 필요 여부)
  apply   - tuned를 운영에 적용
  revert  - base로 복귀
  auto    - 자동 롤백/승격 체크

Env:
  LOG=logs/audit_trail.labeled.jsonl
  ROUTER=config/active_states.json
  WINDOW=200
  MIN_LABELLED=50
  
  # Label 기반 임계값
  MAX_BAD_OVERCOMMIT_DELTA=0.03
  MAX_BAD_REJECT_DELTA=0.03
  MAX_GOOD_DROP=0.03
  
  # Verdict 기반 임계값
  OVERCOMMIT_DELTA_MAX=0.15
  DEFER_MIN_RATE=0.10
  
  PROMOTE=0 (1이면 자동 승격 허용)
  DISCORD_WEBHOOK_URL / SLACK_WEBHOOK_URL (선택)
"""

import json
import os
import shutil
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Paths
CONFIG_DIR = ROOT / "config"
BASE_PATH = CONFIG_DIR / "states.standard.json"
TUNED_PATH = CONFIG_DIR / "states.standard.tuned.json"
ROUTER_PATH = Path(os.getenv("ROUTER", str(CONFIG_DIR / "active_states.json")))
BACKUP_DIR = CONFIG_DIR / "backups"
REF_PATH = ROOT / "logs" / "quality_reference.json"

# Log paths
LOG_PATH = Path(os.getenv("LOG", str(ROOT / "logs" / "audit_trail.labeled.jsonl")))
AUDIT_LOG = ROOT / "logs" / "audit_trail.jsonl"

# Thresholds
WINDOW = int(os.getenv("WINDOW", "200"))
MIN_LABELLED = int(os.getenv("MIN_LABELLED", "50"))
MIN_SAMPLES = int(os.getenv("MIN_SAMPLES", "20"))

# Label-based thresholds
MAX_BAD_OVERCOMMIT_DELTA = float(os.getenv("MAX_BAD_OVERCOMMIT_DELTA", "0.03"))
MAX_BAD_REJECT_DELTA = float(os.getenv("MAX_BAD_REJECT_DELTA", "0.03"))
MAX_GOOD_DROP = float(os.getenv("MAX_GOOD_DROP", "0.03"))

# Verdict-based thresholds
OVERCOMMIT_DELTA_MAX = float(os.getenv("OVERCOMMIT_DELTA_MAX", "0.15"))
OVERREJECT_DELTA_MAX = float(os.getenv("OVERREJECT_DELTA_MAX", "0.10"))
DEFER_MIN_RATE = float(os.getenv("DEFER_MIN_RATE", "0.10"))
SCORE_DROP_MAX = float(os.getenv("SCORE_DROP_MAX", "0.05"))

# Promote thresholds
PROMOTE = os.getenv("PROMOTE", "0") == "1"
PROMOTE_GOOD_GAIN = float(os.getenv("PROMOTE_GOOD_GAIN", "0.03"))
PROMOTE_BAD_DROP = float(os.getenv("PROMOTE_BAD_DROP", "0.02"))

from core.state_selector import StateSelector
from core.verdict_engine import VerdictEngine
from core.notify_webhook import notify_warning, notify_success, notify_error
from core.circuit_breaker import CircuitBreaker, BreakerConfig


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


def read_jsonl(p: Path, window: int = None) -> List[Dict[str, Any]]:
    if not p.exists():
        return []
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if window:
        lines = lines[-window:] if len(lines) > window else lines
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return out


def backup_file(src: Path, label: str) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = BACKUP_DIR / f"{src.stem}_{label}_{ts}.json"
    if src.exists():
        shutil.copy2(src, dst)
    return dst


def load_router() -> Dict[str, Any]:
    if not ROUTER_PATH.exists():
        return {
            "active": "base",
            "shadow": "tuned",
            "base_path": str(BASE_PATH),
            "tuned_path": str(TUNED_PATH),
            "shadow_mode": True,
        }
    return json.loads(ROUTER_PATH.read_text(encoding="utf-8"))


def save_router(doc: Dict[str, Any]) -> None:
    ROUTER_PATH.parent.mkdir(parents=True, exist_ok=True)
    ROUTER_PATH.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def save_reference(metrics: Dict[str, Any]) -> None:
    REF_PATH.parent.mkdir(parents=True, exist_ok=True)
    REF_PATH.write_text(json.dumps({
        "ts": now_kst_iso(),
        "metrics": metrics
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def load_reference() -> Optional[Dict[str, Any]]:
    if not REF_PATH.exists():
        return None
    try:
        return json.loads(REF_PATH.read_text(encoding="utf-8")).get("metrics")
    except Exception:
        return None


# ============================================================
# Label-based metrics (outcome.label)
# ============================================================

def compute_label_metrics(rows: List[Dict]) -> Dict[str, float]:
    """Label 기반 품질 지표 계산"""
    labels = Counter()
    n = 0
    for r in rows:
        lab = (r.get("outcome") or {}).get("label")
        if not lab:
            continue
        labels[lab] += 1
        n += 1
    
    if n == 0:
        return {"n": 0, "good": 0.0, "bad_overdefer": 0.0, "bad_overcommit": 0.0, "bad_reject": 0.0}
    
    return {
        "n": n,
        "good": labels.get("good", 0) / n,
        "bad_overdefer": labels.get("bad_overdefer", 0) / n,
        "bad_overcommit": labels.get("bad_overcommit", 0) / n,
        "bad_reject": labels.get("bad_reject", 0) / n,
    }


def compare_label_metrics(base: Dict, current: Dict) -> Dict[str, float]:
    """Label 지표 delta 계산 (current - base)"""
    return {k: current.get(k, 0.0) - base.get(k, 0.0) 
            for k in ("good", "bad_overdefer", "bad_overcommit", "bad_reject")}


def should_rollback_by_label(delta: Dict[str, float]) -> Tuple[bool, List[str]]:
    """Label 기반 롤백 판단"""
    reasons = []
    rollback = False
    
    if delta["bad_overcommit"] >= MAX_BAD_OVERCOMMIT_DELTA:
        rollback = True
        reasons.append(f"bad_overcommit +{delta['bad_overcommit']:.2%} > {MAX_BAD_OVERCOMMIT_DELTA:.0%}")
    
    if delta["bad_reject"] >= MAX_BAD_REJECT_DELTA:
        rollback = True
        reasons.append(f"bad_reject +{delta['bad_reject']:.2%} > {MAX_BAD_REJECT_DELTA:.0%}")
    
    if (-delta["good"]) >= MAX_GOOD_DROP:
        rollback = True
        reasons.append(f"good_rate -{-delta['good']:.2%} > {MAX_GOOD_DROP:.0%}")
    
    return rollback, reasons


def should_promote_by_label(delta: Dict[str, float]) -> Tuple[bool, List[str]]:
    """Label 기반 승격 판단"""
    reasons = []
    
    if (delta["good"] >= PROMOTE_GOOD_GAIN and
        delta["bad_overcommit"] <= -PROMOTE_BAD_DROP and
        delta["bad_reject"] <= -PROMOTE_BAD_DROP):
        reasons.append(f"good +{delta['good']:.2%}")
        reasons.append(f"bad_overcommit {delta['bad_overcommit']:+.2%}")
        reasons.append(f"bad_reject {delta['bad_reject']:+.2%}")
        return True, reasons
    
    return False, []


# ============================================================
# Verdict-based metrics (replay)
# ============================================================

def compute_verdict_metrics(states_path: Path, logs: List[Dict]) -> Dict[str, Any]:
    """Verdict 기반 품질 지표 (replay)"""
    if not states_path.exists():
        return {"error": f"not found: {states_path}"}
    
    selector = StateSelector(str(states_path))
    engine = VerdictEngine(str(states_path))
    
    verdicts = Counter()
    scores = []
    
    for rec in logs:
        signals = (rec.get("state_selection") or {}).get("signals") or {}
        if not signals:
            continue
        
        sel = selector.select(signals, top_k=1)
        cand = (sel.get("candidates") or [{}])[0]
        state = cand.get("state") or sel.get("chosen_state")
        score = float(cand.get("score", 0.0))
        scores.append(score)
        
        v = engine.decide(
            chosen_state=state,
            state_score=score,
            signals=signals,
            extracted_evidence_count=signals.get("evidence_count"),
            extracted_evidence_quality=signals.get("evidence_quality")
        ).verdict
        
        verdicts[v] += 1
    
    total = sum(verdicts.values()) or 1
    avg_score = sum(scores) / len(scores) if scores else 0.0
    
    return {
        "total": total,
        "verdicts": dict(verdicts),
        "rates": {
            "COMMIT": verdicts.get("COMMIT", 0) / total,
            "DEFER": verdicts.get("DEFER", 0) / total,
            "REJECT": verdicts.get("REJECT", 0) / total,
        },
        "avg_score": avg_score,
    }


def should_rollback_by_verdict(base_m: Dict, tuned_m: Dict) -> Tuple[bool, List[str]]:
    """Verdict 기반 롤백 판단"""
    reasons = []
    rollback = False
    
    if "error" in base_m or "error" in tuned_m:
        return False, ["cannot compare (missing files)"]
    
    if tuned_m["total"] < MIN_SAMPLES:
        return False, [f"insufficient samples ({tuned_m['total']} < {MIN_SAMPLES})"]
    
    base_r = base_m["rates"]
    tuned_r = tuned_m["rates"]
    
    commit_delta = tuned_r["COMMIT"] - base_r["COMMIT"]
    if commit_delta > OVERCOMMIT_DELTA_MAX:
        rollback = True
        reasons.append(f"COMMIT +{commit_delta:.2%} > {OVERCOMMIT_DELTA_MAX:.0%}")
    
    reject_delta = tuned_r["REJECT"] - base_r["REJECT"]
    if reject_delta > OVERREJECT_DELTA_MAX:
        rollback = True
        reasons.append(f"REJECT +{reject_delta:.2%} > {OVERREJECT_DELTA_MAX:.0%}")
    
    if tuned_r["DEFER"] < DEFER_MIN_RATE:
        rollback = True
        reasons.append(f"DEFER {tuned_r['DEFER']:.2%} < {DEFER_MIN_RATE:.0%}")
    
    score_drop = base_m["avg_score"] - tuned_m["avg_score"]
    if score_drop > SCORE_DROP_MAX:
        rollback = True
        reasons.append(f"score drop {score_drop:.4f} > {SCORE_DROP_MAX}")
    
    return rollback, reasons


# ============================================================
# Commands
# ============================================================

def cmd_check():
    """현재 상태 점검"""
    router = load_router()
    active = router.get("active", "base")
    
    print("\n🔍 Auto Rollback Guard - Check")
    print("=" * 70)
    print(f"Active: {active}")
    print(f"Router: {ROUTER_PATH}")
    
    # Label 기반 체크
    labeled_logs = read_jsonl(LOG_PATH, WINDOW)
    label_metrics = compute_label_metrics(labeled_logs)
    
    print("\n📊 Label Metrics (labeled logs):")
    print(f"   n: {label_metrics['n']}")
    print(f"   good: {label_metrics['good']:.2%}")
    print(f"   bad_overdefer: {label_metrics['bad_overdefer']:.2%}")
    print(f"   bad_overcommit: {label_metrics['bad_overcommit']:.2%}")
    print(f"   bad_reject: {label_metrics['bad_reject']:.2%}")
    
    # Reference 비교
    ref = load_reference()
    if ref:
        delta = compare_label_metrics(ref, label_metrics)
        rollback, reasons = should_rollback_by_label(delta)
        print("\n📈 vs Reference:")
        print(f"   good: {delta['good']:+.2%}")
        print(f"   bad_overcommit: {delta['bad_overcommit']:+.2%}")
        print(f"   bad_reject: {delta['bad_reject']:+.2%}")
        if rollback:
            print(f"\n   ⚠️ ROLLBACK RECOMMENDED: {', '.join(reasons)}")
        else:
            print(f"\n   ✅ Label check: OK")
    else:
        print("\n   ℹ️ No reference snapshot (run 'auto' to create)")
    
    # Verdict 기반 체크
    audit_logs = read_jsonl(AUDIT_LOG, WINDOW)
    if audit_logs and BASE_PATH.exists():
        base_m = compute_verdict_metrics(BASE_PATH, audit_logs)
        print(f"\n📊 Verdict Metrics (base):")
        print(f"   total: {base_m.get('total', 0)}")
        print(f"   COMMIT: {base_m.get('rates', {}).get('COMMIT', 0):.2%}")
        print(f"   DEFER: {base_m.get('rates', {}).get('DEFER', 0):.2%}")
        print(f"   REJECT: {base_m.get('rates', {}).get('REJECT', 0):.2%}")
        
        if TUNED_PATH.exists():
            tuned_m = compute_verdict_metrics(TUNED_PATH, audit_logs)
            rollback, reasons = should_rollback_by_verdict(base_m, tuned_m)
            print(f"\n📊 Verdict Metrics (tuned):")
            print(f"   total: {tuned_m.get('total', 0)}")
            print(f"   COMMIT: {tuned_m.get('rates', {}).get('COMMIT', 0):.2%}")
            print(f"   DEFER: {tuned_m.get('rates', {}).get('DEFER', 0):.2%}")
            print(f"   REJECT: {tuned_m.get('rates', {}).get('REJECT', 0):.2%}")
            
            if rollback:
                print(f"\n   ⚠️ VERDICT ROLLBACK: {', '.join(reasons)}")
            else:
                print(f"\n   ✅ Verdict check: OK")


def cmd_apply():
    """tuned를 운영에 적용"""
    if not TUNED_PATH.exists():
        print(f"❌ Tuned not found: {TUNED_PATH}")
        return
    
    router = load_router()
    
    # Backup
    backup_file(ROUTER_PATH, "pre_apply")
    
    router["active"] = "tuned"
    router["shadow"] = "base"
    router["shadow_mode"] = True
    router["last_switch_reason"] = "manual apply"
    router["last_switch_ts"] = now_kst_iso()
    
    save_router(router)
    
    # Update reference
    labeled_logs = read_jsonl(LOG_PATH, WINDOW)
    save_reference(compute_label_metrics(labeled_logs))
    
    print("✅ Applied: tuned is now active")
    print("   shadow=base for safety monitoring")
    
    # 🔔 웹훅 알림
    notify_success(
        title="✅ APPLIED: active=tuned",
        message="manual apply executed",
        extra={"ts": now_kst_iso()}
    )


def cmd_revert():
    """base로 복귀"""
    router = load_router()
    
    backup_file(ROUTER_PATH, "pre_revert")
    
    router["active"] = "base"
    router["shadow"] = "tuned"
    router["shadow_mode"] = True
    router["last_switch_reason"] = "manual revert"
    router["last_switch_ts"] = now_kst_iso()
    
    save_router(router)
    
    # Update reference
    labeled_logs = read_jsonl(LOG_PATH, WINDOW)
    save_reference(compute_label_metrics(labeled_logs))
    
    print("✅ Reverted: base is now active")
    
    # 🔔 웹훅 알림
    notify_warning(
        title="⏪ REVERTED: active=base",
        message="manual revert executed",
        extra={"ts": now_kst_iso()}
    )


def cmd_auto():
    """자동 롤백/승격 체크"""
    router = load_router()
    active = router.get("active", "base")
    
    # Label 기반 체크
    labeled_logs = read_jsonl(LOG_PATH, WINDOW)
    current_metrics = compute_label_metrics(labeled_logs)
    
    if current_metrics["n"] < MIN_LABELLED:
        print(f"⚠️ Not enough labeled samples: {current_metrics['n']} < {MIN_LABELLED}")
        
        # Reference가 없으면 생성
        if not load_reference():
            save_reference(current_metrics)
            print("ℹ️ Created reference snapshot")
        return
    
    ref = load_reference()
    if not ref:
        save_reference(current_metrics)
        print("ℹ️ Created reference snapshot (run again to compare)")
        return
    
    delta = compare_label_metrics(ref, current_metrics)
    
    print("\n🔄 Auto Rollback Guard")
    print("=" * 70)
    print(f"Active: {active}")
    print(f"Samples: {current_metrics['n']}")
    print(f"Delta vs reference:")
    print(f"   good: {delta['good']:+.2%}")
    print(f"   bad_overcommit: {delta['bad_overcommit']:+.2%}")
    print(f"   bad_reject: {delta['bad_reject']:+.2%}")
    
    # 롤백 체크 (active=tuned일 때)
    if active == "tuned":
        rollback, reasons = should_rollback_by_label(delta)
        if rollback:
            backup_file(ROUTER_PATH, "auto_rollback")
            
            router["active"] = "base"
            router["shadow"] = "tuned"
            router["last_switch_reason"] = f"auto_rollback: {', '.join(reasons)}"
            router["last_switch_ts"] = now_kst_iso()
            save_router(router)
            
            save_reference(current_metrics)
            
            print(f"\n⚠️ AUTO ROLLBACK executed")
            print(f"   Reason: {', '.join(reasons)}")
            
            # 🔔 웹훅 알림
            notify_warning(
                title="⚠️ ROLLBACK: active=base",
                message=f"auto rollback executed\nwindow={WINDOW}, labelled={current_metrics['n']}",
                extra={
                    "reason": reasons,
                    "delta": {k: round(v, 4) for k, v in delta.items()},
                    "current": {k: round(v, 4) for k, v in current_metrics.items()},
                }
            )
            return
    
    # 승격 체크 (active=base이고 PROMOTE=1일 때)
    if active == "base" and PROMOTE:
        promote, reasons = should_promote_by_label(delta)
        if promote:
            backup_file(ROUTER_PATH, "auto_promote")
            
            router["active"] = "tuned"
            router["shadow"] = "base"
            router["last_switch_reason"] = f"auto_promote: {', '.join(reasons)}"
            router["last_switch_ts"] = now_kst_iso()
            save_router(router)
            
            save_reference(current_metrics)
            
            print(f"\n✅ AUTO PROMOTE executed")
            print(f"   Reason: {', '.join(reasons)}")
            
            # 🔔 웹훅 알림
            notify_success(
                title="✅ PROMOTED: active=tuned",
                message=f"auto promote executed\nwindow={WINDOW}, labelled={current_metrics['n']}",
                extra={
                    "reason": reasons,
                    "delta": {k: round(v, 4) for k, v in delta.items()},
                }
            )
            return
    
    print("\n✅ No action needed")
    print(f"   Active: {active}")


def guarded_main():
    """Circuit Breaker 연동"""
    breaker = CircuitBreaker(BreakerConfig(fail_threshold=3))
    
    # 이미 tripped 상태면 스킵
    if breaker.is_tripped():
        print("⚠️ Circuit breaker is tripped. Run: python -m core.circuit_breaker reset")
        return
    
    if len(sys.argv) < 2:
        print("Usage: python3 tools/auto_rollback_guard.py <command>")
        print()
        print("Commands:")
        print("  check   - 현재 상태 점검")
        print("  apply   - tuned를 운영에 적용")
        print("  revert  - base로 복귀")
        print("  auto    - 자동 롤백/승격 체크")
        print()
        print("Env:")
        print(f"  WINDOW={WINDOW}")
        print(f"  MIN_LABELLED={MIN_LABELLED}")
        print(f"  MAX_BAD_OVERCOMMIT_DELTA={MAX_BAD_OVERCOMMIT_DELTA}")
        print(f"  MAX_GOOD_DROP={MAX_GOOD_DROP}")
        print(f"  PROMOTE={1 if PROMOTE else 0}")
        return
    
    try:
        cmd = sys.argv[1].lower()
        
        if cmd == "check":
            cmd_check()
        elif cmd == "apply":
            cmd_apply()
        elif cmd == "revert":
            cmd_revert()
        elif cmd == "auto":
            cmd_auto()
        else:
            print(f"❌ Unknown command: {cmd}")
            return
        
        breaker.record_success()
    except Exception as e:
        breaker.record_failure(f"{type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    from core.crash_reporter import run_with_crash_report
    
    exit(run_with_crash_report(
        script_name="auto_rollback_guard",
        func=guarded_main,
        extra_env_keys=["WINDOW", "MIN_LABELLED", "PROMOTE", "DISCORD_WEBHOOK_URL", "SLACK_WEBHOOK_URL"],
        use_circuit_breaker=False,  # guarded_main에서 직접 처리
    ))
