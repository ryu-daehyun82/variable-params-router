#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Shadow Compare Report

섀도우 로그(logs/shadow_compare.jsonl)를 분석해서:
- state 변경률
- verdict 변경률
- over-deferral 개선 지표
- 위험 전이 (REJECT→COMMIT 등)

Usage:
  python3 tools/shadow_compare_report.py
  WINDOW=1000 python3 tools/shadow_compare_report.py
"""

import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LOG_PATH = Path(os.getenv("LOG", str(ROOT / "logs" / "shadow_compare.jsonl")))
WINDOW = int(os.getenv("WINDOW", "500"))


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


def safe_get_blocks(row: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """active와 shadow 블록 추출"""
    active_mode = row.get("active_mode", "base")
    active = row.get(active_mode) or {}
    shadow = row.get("shadow") or {}
    return active, shadow


def main():
    rows = read_jsonl_tail(LOG_PATH, WINDOW)
    if not rows:
        print("❌ no shadow logs:", LOG_PATH)
        return

    total = 0
    state_changed = 0
    verdict_changed = 0

    vtrans = Counter()  # (active_verdict, shadow_verdict)
    strans = Counter()  # (active_state, shadow_state)

    active_vdist = Counter()
    shadow_vdist = Counter()

    # 핵심 전이 카운트
    defer_to_commit = 0
    defer_to_reject = 0
    commit_to_defer = 0
    commit_to_reject = 0
    reject_to_commit = 0
    reject_to_defer = 0

    for r in rows:
        active, shadow = safe_get_blocks(r)
        if not active.get("verdict") or not shadow.get("verdict"):
            continue

        total += 1
        av = active["verdict"]
        sv = shadow["verdict"]

        if active.get("state") != shadow.get("state"):
            state_changed += 1
        if av != sv:
            verdict_changed += 1

        strans[(active.get("state"), shadow.get("state"))] += 1
        vtrans[(av, sv)] += 1

        active_vdist[av] += 1
        shadow_vdist[sv] += 1

        # 전이 분류
        if av == "DEFER" and sv == "COMMIT":
            defer_to_commit += 1
        elif av == "DEFER" and sv == "REJECT":
            defer_to_reject += 1
        elif av == "COMMIT" and sv == "DEFER":
            commit_to_defer += 1
        elif av == "COMMIT" and sv == "REJECT":
            commit_to_reject += 1
        elif av == "REJECT" and sv == "COMMIT":
            reject_to_commit += 1
        elif av == "REJECT" and sv == "DEFER":
            reject_to_defer += 1

    if total == 0:
        print("❌ no usable rows")
        return

    def pct(x): return f"{x/total*100:6.2f}%"
    def rate(x): return x/total if total else 0.0

    print("\n" + "="*90)
    print("SHADOW COMPARE REPORT")
    print("="*90)
    print(f"log   : {LOG_PATH}")
    print(f"window: {WINDOW} (actual: {total})")
    print("-"*90)
    print(f"total: {total}")
    print(f"state changed : {state_changed}/{total} = {pct(state_changed)}")
    print(f"verdict changed: {verdict_changed}/{total} = {pct(verdict_changed)}")
    print("-"*90)

    def show_dist(title, dist: Counter):
        s = sum(dist.values()) or 1
        c = dist.get("COMMIT", 0) / s
        d = dist.get("DEFER", 0) / s
        r = dist.get("REJECT", 0) / s
        print(f"{title:<14s} COMMIT={c:6.2%}  DEFER={d:6.2%}  REJECT={r:6.2%}")

    show_dist("active", active_vdist)
    show_dist("shadow", shadow_vdist)

    # DEFER 감소율 (좋은 신호)
    active_defer_rate = active_vdist.get("DEFER", 0) / total if total else 0
    shadow_defer_rate = shadow_vdist.get("DEFER", 0) / total if total else 0
    defer_reduction = active_defer_rate - shadow_defer_rate
    
    print("-"*90)
    print("Over-Deferral 개선 지표:")
    print(f"  active DEFER rate: {active_defer_rate:6.2%}")
    print(f"  shadow DEFER rate: {shadow_defer_rate:6.2%}")
    print(f"  DEFER reduction: {defer_reduction:+6.2%} {'✓ 개선' if defer_reduction > 0 else '✗ 악화' if defer_reduction < 0 else '='}")
    
    print("-"*90)
    print("핵심 전이 (active → shadow):")
    print(f"  DEFER  → COMMIT: {defer_to_commit:4d} ({pct(defer_to_commit)}) {'✓ 좋음' if defer_to_commit > 0 else ''}")
    print(f"  DEFER  → REJECT: {defer_to_reject:4d} ({pct(defer_to_reject)})")
    print(f"  COMMIT → DEFER : {commit_to_defer:4d} ({pct(commit_to_defer)})")
    print(f"  COMMIT → REJECT: {commit_to_reject:4d} ({pct(commit_to_reject)}) {'⚠️ 주의' if rate(commit_to_reject) > 0.05 else ''}")
    print(f"  REJECT → COMMIT: {reject_to_commit:4d} ({pct(reject_to_commit)}) {'⚠️ 위험' if rate(reject_to_commit) > 0.01 else ''}")
    print(f"  REJECT → DEFER : {reject_to_defer:4d} ({pct(reject_to_defer)})")

    print("-"*90)
    print("Top verdict transitions (active → shadow):")
    for (a, b), n in vtrans.most_common(9):
        marker = "=" if a == b else "→"
        print(f"  {a:7s} {marker} {b:7s} : {n:4d} ({pct(n)})")

    print("-"*90)
    print("Top state transitions (active → shadow):")
    for (a, b), n in strans.most_common(10):
        marker = "=" if a == b else "→"
        print(f"  {str(a):30s} {marker} {str(b):30s} : {n}")

    # 승격 권장 여부 간단 판단
    print("\n" + "="*90)
    print("승격 권장 여부 (간단 판단):")
    
    ok_defer = defer_reduction >= 0.03
    ok_d2c = rate(defer_to_commit) >= 0.02
    ok_r2c = rate(reject_to_commit) <= 0.01
    ok_c2r = rate(commit_to_reject) <= 0.05
    
    print(f"  ✓ DEFER 감소 >= 3%: {'✓' if ok_defer else '✗'} ({defer_reduction:+.2%})")
    print(f"  ✓ DEFER→COMMIT >= 2%: {'✓' if ok_d2c else '✗'} ({rate(defer_to_commit):.2%})")
    print(f"  ✓ REJECT→COMMIT <= 1%: {'✓' if ok_r2c else '✗'} ({rate(reject_to_commit):.2%})")
    print(f"  ✓ COMMIT→REJECT <= 5%: {'✓' if ok_c2r else '✗'} ({rate(commit_to_reject):.2%})")
    
    if ok_defer and ok_d2c and ok_r2c and ok_c2r:
        print("\n  ✅ 승격 권장! (shadow_promote_guard.py 실행)")
    else:
        print("\n  ⚠️ 승격 보류 (조건 미충족)")

    print("="*90)
    print("\n✅ done")


if __name__ == "__main__":
    main()
