#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Replay compare report WITH verdict:
- Uses labeled audit trail JSONL
- Recomputes state selection using:
   A) base config
   B) tuned config
- Computes verdict using VerdictEngine for each side
- Compares:
   - state change rate
   - top1 score delta
   - verdict distribution changes (COMMIT/DEFER/REJECT)
   - over-deferral rate by label

Usage:
  python3 tools/replay_compare_report.py
  LOG=logs/audit_trail.labeled.jsonl python3 tools/replay_compare_report.py
"""

import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LOG_PATH = Path(os.getenv("LOG", str(ROOT / "logs" / "audit_trail.labeled.jsonl")))
BASE_PATH = Path(os.getenv("BASE", str(ROOT / "config" / "states.standard.json")))
TUNED_PATH = Path(os.getenv("TUNED", str(ROOT / "config" / "states.standard.tuned.json")))

from core.state_selector import StateSelector
from core.verdict_engine import VerdictEngine


def read_jsonl(p: Path) -> List[Dict[str, Any]]:
    out = []
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def top1(sel: Dict[str, Any]) -> Tuple[str, float]:
    cands = sel.get("candidates") or []
    if not cands:
        return sel.get("chosen_state"), 0.0
    return cands[0]["state"], float(cands[0]["score"])


def is_conservative_state(state_name: str) -> bool:
    s = (state_name or "").lower()
    return ("conservative" in s) or ("safe" in s)


def get_evidence_metrics(signals: Dict[str, Any]) -> Tuple[Any, Any]:
    return signals.get("evidence_count"), signals.get("evidence_quality")


def main():
    rows = read_jsonl(LOG_PATH)
    if not rows:
        print("❌ no labeled logs:", LOG_PATH)
        return
    
    if not BASE_PATH.exists():
        print("❌ missing base states file:", BASE_PATH)
        return
    
    if not TUNED_PATH.exists():
        print("ℹ️ tuned file not found, using base for both:", TUNED_PATH)
        tuned_path = BASE_PATH
    else:
        tuned_path = TUNED_PATH

    base_selector = StateSelector(str(BASE_PATH))
    tuned_selector = StateSelector(str(tuned_path))
    base_verdict = VerdictEngine(str(BASE_PATH))
    tuned_verdict = VerdictEngine(str(tuned_path))

    total = 0
    state_changed = 0
    score_delta_sum = 0.0

    vdist_base = Counter()
    vdist_tuned = Counter()
    vtrans = Counter()

    by_label = defaultdict(lambda: {
        "n": 0,
        "state_changed": 0,
        "avg_dscore": 0.0,
        "cons_base": 0,
        "cons_tuned": 0,
        "v_base": Counter(),
        "v_tuned": Counter(),
        "v_trans": Counter()
    })

    dist_base_state = Counter()
    dist_tuned_state = Counter()

    for rec in rows:
        outcome = (rec.get("outcome") or {}).get("label")
        sel0 = rec.get("state_selection") or {}
        signals = sel0.get("signals") or {}
        if not signals or not outcome:
            continue

        sb = base_selector.select(signals, top_k=5)
        st = tuned_selector.select(signals, top_k=5)

        b_state, b_score = top1(sb)
        t_state, t_score = top1(st)

        dist_base_state[b_state] += 1
        dist_tuned_state[t_state] += 1

        ev_cnt, ev_q = get_evidence_metrics(signals)

        vb = base_verdict.decide(
            chosen_state=b_state,
            state_score=b_score,
            signals=signals,
            extracted_evidence_count=ev_cnt,
            extracted_evidence_quality=ev_q
        ).verdict

        vt = tuned_verdict.decide(
            chosen_state=t_state,
            state_score=t_score,
            signals=signals,
            extracted_evidence_count=ev_cnt,
            extracted_evidence_quality=ev_q
        ).verdict

        total += 1
        changed = (b_state != t_state)
        if changed:
            state_changed += 1

        dscore = (t_score - b_score)
        score_delta_sum += dscore

        vdist_base[vb] += 1
        vdist_tuned[vt] += 1
        vtrans[(vb, vt)] += 1

        bucket = by_label[outcome]
        bucket["n"] += 1
        bucket["state_changed"] += 1 if changed else 0
        bucket["cons_base"] += 1 if is_conservative_state(b_state) else 0
        bucket["cons_tuned"] += 1 if is_conservative_state(t_state) else 0
        bucket["avg_dscore"] = bucket["avg_dscore"] + (dscore - bucket["avg_dscore"]) / bucket["n"]
        bucket["v_base"][vb] += 1
        bucket["v_tuned"][vt] += 1
        bucket["v_trans"][(vb, vt)] += 1

    if total == 0:
        print("❌ no usable labeled records (need outcome.label + signals)")
        return

    def pct(x): return f"{x*100:6.2f}%"

    print("\n" + "="*96)
    print("REPLAY COMPARE REPORT (WITH VERDICT)")
    print("="*96)
    print(f"logs : {LOG_PATH}")
    print(f"base : {BASE_PATH.name}")
    print(f"tuned: {tuned_path.name}")
    print("-"*96)
    print(f"total samples: {total}")
    print(f"state change rate: {state_changed}/{total} = {pct(state_changed/total)}")
    print(f"avg top1 score delta (tuned-base): {score_delta_sum/total:+.4f}")
    print("-"*96)

    def dist_line(title: str, dist: Counter):
        s = sum(dist.values()) or 1
        parts = []
        for k in ("COMMIT", "DEFER", "REJECT"):
            parts.append(f"{k}:{pct(dist.get(k,0)/s)}")
        print(f"{title:<16s} " + "  ".join(parts))

    dist_line("verdict base", vdist_base)
    dist_line("verdict tuned", vdist_tuned)

    print("-"*96)
    print("by outcome.label (state/cons + verdict shares):")
    for label, m in sorted(by_label.items(), key=lambda x: x[0]):
        n = m["n"]
        if n == 0:
            continue
        cb = m["cons_base"]/n
        ct = m["cons_tuned"]/n
        vb = m["v_base"]
        vt = m["v_tuned"]
        defshare_b = (vb.get("DEFER",0)/n)
        defshare_t = (vt.get("DEFER",0)/n)
        com_b = (vb.get("COMMIT",0)/n)
        com_t = (vt.get("COMMIT",0)/n)

        print(
            f"- {label:15s} n={n:4d}  changed={pct(m['state_changed']/n)}  "
            f"cons(base→tuned)={pct(cb)}→{pct(ct)}  "
            f"DEFER={pct(defshare_b)}→{pct(defshare_t)}  "
            f"COMMIT={pct(com_b)}→{pct(com_t)}  "
            f"avgΔscore={m['avg_dscore']:+.4f}"
        )

    print("-"*96)
    print("verdict transitions base -> tuned (counts):")
    for a in ("COMMIT","DEFER","REJECT"):
        row = []
        for b in ("COMMIT","DEFER","REJECT"):
            row.append(f"{vtrans.get((a,b),0):4d}")
        print(f"{a:7s} -> " + "  ".join(row) + "   (to COMMIT/DEFER/REJECT)")

    print("-"*96)
    print("top chosen states (base):")
    for k, v in dist_base_state.most_common(10):
        print(f"  {k:30s} {v}")
    print("-"*96)
    print("top chosen states (tuned):")
    for k, v in dist_tuned_state.most_common(10):
        print(f"  {k:30s} {v}")

    print("\n✅ done")


if __name__ == "__main__":
    main()
