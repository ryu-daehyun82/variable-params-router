#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Replay STATE TRANSITION MATRIX (base -> tuned)

- Reads labeled audit trail JSONL
- Replays state selection with base/tuned states
- Builds:
    1) full transition matrix
    2) by outcome.label matrix
    3) conservative <-> aggressive summary

Usage:
  python3 tools/replay_state_transition_matrix.py
"""

import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LOG_PATH = Path(os.getenv("LOG", str(ROOT / "logs" / "audit_trail.labeled.jsonl")))
BASE_PATH = Path(os.getenv("BASE", str(ROOT / "config" / "states.standard.json")))
TUNED_PATH = Path(os.getenv("TUNED", str(ROOT / "config" / "states.standard.tuned.json")))

from core.state_selector import StateSelector


def read_jsonl(p: Path) -> List[Dict]:
    out = []
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def top1_state(sel: Dict) -> str:
    cands = sel.get("candidates") or []
    if cands:
        return cands[0]["state"]
    return sel.get("chosen_state")


def is_conservative(state: str) -> bool:
    s = (state or "").lower()
    return ("conservative" in s) or ("safe" in s)


def is_aggressive(state: str) -> bool:
    s = (state or "").lower()
    return ("aggressive" in s) or ("risk" in s)


def main():
    rows = read_jsonl(LOG_PATH)
    if not rows:
        print("❌ no labeled logs:", LOG_PATH)
        return

    if not BASE_PATH.exists():
        print("❌ missing base states:", BASE_PATH)
        return
    
    if not TUNED_PATH.exists():
        print("ℹ️ tuned file not found, using base for comparison")
        tuned_path = BASE_PATH
    else:
        tuned_path = TUNED_PATH

    base_sel = StateSelector(str(BASE_PATH))
    tuned_sel = StateSelector(str(tuned_path))

    matrix = Counter()
    by_label = defaultdict(Counter)
    flow = Counter()

    for rec in rows:
        outcome = (rec.get("outcome") or {}).get("label")
        signals = (rec.get("state_selection") or {}).get("signals") or {}
        if not signals or not outcome:
            continue

        sb = base_sel.select(signals, top_k=1)
        st = tuned_sel.select(signals, top_k=1)

        b_state = top1_state(sb)
        t_state = top1_state(st)

        matrix[(b_state, t_state)] += 1
        by_label[outcome][(b_state, t_state)] += 1

        # classify flow
        if is_conservative(b_state) and is_conservative(t_state):
            flow["cons→cons"] += 1
        elif is_conservative(b_state) and is_aggressive(t_state):
            flow["cons→agg"] += 1
        elif is_aggressive(b_state) and is_conservative(t_state):
            flow["agg→cons"] += 1
        elif is_aggressive(b_state) and is_aggressive(t_state):
            flow["agg→agg"] += 1
        else:
            flow["other"] += 1

    total = sum(matrix.values())
    if total == 0:
        print("❌ no usable samples")
        return

    def pct(n): return f"{n/total*100:6.2f}%"

    print("\n" + "="*96)
    print("STATE TRANSITION MATRIX (base → tuned)")
    print("="*96)
    print(f"logs : {LOG_PATH.name}")
    print(f"base : {BASE_PATH.name}")
    print(f"tuned: {tuned_path.name}")
    print("-"*96)
    print(f"total samples: {total}")
    print("-"*96)

    print("Top state transitions (count | share):")
    for (b, t), n in matrix.most_common(15):
        marker = "→" if b != t else "="
        print(f"  {b:30s} {marker} {t:30s}  {n:4d}  {pct(n)}")

    print("-"*96)
    print("Conservative / Aggressive flow summary:")
    for k in ("cons→cons", "cons→agg", "agg→cons", "agg→agg", "other"):
        n = flow.get(k, 0)
        print(f"  {k:12s}: {n:4d}  {pct(n)}")

    print("-"*96)
    print("By outcome.label:")
    for label, mat in sorted(by_label.items(), key=lambda x: x[0]):
        nlab = sum(mat.values())
        if nlab == 0:
            continue
        
        print(f"\n[{label}] n={nlab}")
        
        cc = ca = ac = aa = other = 0
        for (b, t), n in mat.items():
            if is_conservative(b) and is_conservative(t): cc += n
            elif is_conservative(b) and is_aggressive(t): ca += n
            elif is_aggressive(b) and is_conservative(t): ac += n
            elif is_aggressive(b) and is_aggressive(t): aa += n
            else: other += n
        
        print(
            f"  cons→cons={cc/nlab:6.2%}  "
            f"cons→agg={ca/nlab:6.2%}  "
            f"agg→cons={ac/nlab:6.2%}  "
            f"agg→agg={aa/nlab:6.2%}  "
            f"other={other/nlab:6.2%}"
        )

        print("  top transitions:")
        for (b, t), n in mat.most_common(5):
            marker = "→" if b != t else "="
            print(f"    {b} {marker} {t} : {n}")

    print("\n" + "="*96)
    print("해석 가이드:")
    print("- bad_overdefer에서 cons→agg ↑ 좋음 (보수→공격 전환)")
    print("- bad_overcommit에서 cons→agg 과도 ↑ 나쁨")
    print("- cons→cons만 줄고 다양성 안 늘면 튜닝 효과 없음")
    print("="*96)

    print("\n✅ done")


if __name__ == "__main__":
    main()
