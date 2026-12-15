#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Offline tuner (SAFE):
- reads logs/audit_trail.jsonl
- focuses on reducing over-deferral and improving separation
- updates:
  - states.standard.json -> states[].signals.weights (small step)
  - optionally thresholds.defer (tiny step)

Conservative by design:
- clamps weights to [-1.0, +1.0]
- step size very small
- requires minimum samples per state

Usage:
  python3 tools/tune_state_weights.py
  MIN_SAMPLES=20 LR=0.02 python3 tools/tune_state_weights.py
  TUNE_THRESHOLDS=1 python3 tools/tune_state_weights.py
"""

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "logs" / "audit_trail.jsonl"
STATES_PATH = ROOT / "config" / "states.standard.json"
OUT_PATH = ROOT / "config" / "states.standard.tuned.json"

MIN_SAMPLES = int(os.getenv("MIN_SAMPLES", "30"))
LR = float(os.getenv("LR", "0.03"))  # tiny learning rate
TUNE_THRESHOLDS = os.getenv("TUNE_THRESHOLDS", "0") == "1"


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def signal_to_float(v: Any) -> float:
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        x = float(v)
        return clamp(x, 0.0, 1.0) if 0 <= x <= 1 else clamp(x/10.0, 0.0, 1.0)
    if isinstance(v, str):
        s = v.lower().strip()
        if s in ("high", "true", "yes", "y"):
            return 1.0
        if s in ("medium", "mid"):
            return 0.5
        if s in ("low", "false", "no", "n"):
            return 0.0
    return 0.0


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def load_states(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def save_states(path: Path, doc: Dict[str, Any]):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    logs = read_jsonl(LOG_PATH)
    if not logs:
        print("❌ no logs found:", LOG_PATH)
        print("ℹ️ outcome.label 필드가 있어야 튜닝 가능:")
        print('   {"outcome": {"label": "good|bad_overdefer|bad_overcommit|bad_reject"}}')
        return

    states_doc = load_states(STATES_PATH)
    states = states_doc.get("states", [])
    index = {s.get("name") or s.get("state_id"): s for s in states if s.get("name") or s.get("state_id")}

    # collect per-state samples
    per_state: Dict[str, List] = {}
    labeled_count = 0
    
    for rec in logs:
        sel = rec.get("state_selection") or {}
        st = sel.get("chosen_state")
        signals = sel.get("signals") or {}
        outcome = (rec.get("outcome") or {}).get("label")
        
        if not st or not outcome:
            continue
        
        labeled_count += 1
        per_state.setdefault(st, []).append((signals, outcome))

    if labeled_count == 0:
        print("❌ no labeled logs found")
        print("ℹ️ 로그에 outcome.label 필드 추가 필요:")
        print("   good / bad_overdefer / bad_overcommit / bad_reject")
        return

    print(f"📊 labeled logs: {labeled_count}")
    
    changed_states = 0
    stats = {"good": 0, "bad_overdefer": 0, "bad_overcommit": 0, "bad_reject": 0}

    for st_name, samples in per_state.items():
        if st_name not in index:
            continue
        if len(samples) < MIN_SAMPLES:
            print(f"⏭️ {st_name}: {len(samples)} samples (< {MIN_SAMPLES}), skipping")
            continue

        st = index[st_name]
        weights = ((st.get("signals") or {}).get("weights")) or {}
        if not isinstance(weights, dict):
            weights = {}

        # accumulate deltas
        delta: Dict[str, float] = {k: 0.0 for k in weights.keys()}

        for signals, outcome in samples:
            stats[outcome] = stats.get(outcome, 0) + 1
            
            md = signal_to_float(signals.get("missing_data"))
            hu = signal_to_float(signals.get("high_uncertainty"))
            rs = signal_to_float(signals.get("risk_score"))
            en = signal_to_float(signals.get("evidence_needed"))

            # ensure keys exist
            for k in ("missing_data", "high_uncertainty", "risk_score", "evidence_needed"):
                if k not in weights:
                    weights[k] = 0.25  # neutral starter
                    delta.setdefault(k, 0.0)

            if outcome == "bad_overdefer":
                # push away from deferral-only triggers
                delta["missing_data"] -= 0.6 * md
                delta["high_uncertainty"] -= 0.2 * hu
                delta["evidence_needed"] += 0.2 * en

            elif outcome == "bad_overcommit":
                # commit too easily => strengthen risk/uncertainty
                delta["risk_score"] += 0.6 * rs
                delta["high_uncertainty"] += 0.3 * hu

            elif outcome == "bad_reject":
                # reject too harsh => soften uncertainty
                delta["high_uncertainty"] -= 0.2 * hu

            elif outcome == "good":
                # mild reinforcement
                delta["risk_score"] += 0.05 * rs
                delta["missing_data"] += 0.05 * md
                delta["high_uncertainty"] += 0.05 * hu
                delta["evidence_needed"] += 0.05 * en

        # apply update
        updated = False
        for k, dv in delta.items():
            old_w = float(weights.get(k, 0.0))
            new_w = old_w + LR * dv
            new_w = clamp(new_w, -1.0, 1.0)
            if abs(new_w - old_w) > 1e-9:
                weights[k] = round(new_w, 4)
                updated = True

        # optional threshold tuning (super tiny)
        if TUNE_THRESHOLDS:
            th = st.get("thresholds") or {}
            defer = float(th.get("defer", 0.45))
            overdefer_rate = sum(1 for _, o in samples if o == "bad_overdefer") / len(samples)
            if overdefer_rate >= 0.25:
                defer = clamp(defer - 0.01, 0.20, 0.70)
                th["defer"] = round(defer, 3)
                st["thresholds"] = th
                updated = True

        if updated:
            st.setdefault("signals", {})
            st["signals"]["weights"] = weights
            changed_states += 1
            print(f"✏️ {st_name}: weights updated")

    tuned = deepcopy(states_doc)
    tuned["_meta"] = tuned.get("_meta", {})
    tuned["_meta"]["tuned_from"] = str(STATES_PATH)
    tuned["_meta"]["tuned_states"] = changed_states
    tuned["_meta"]["sample_stats"] = stats

    save_states(OUT_PATH, tuned)

    print()
    print("✅ tuning done")
    print(f"- tuned states: {changed_states}")
    print(f"- output: {OUT_PATH}")
    print(f"- stats: {stats}")
    if not TUNE_THRESHOLDS:
        print("ℹ️ threshold 튜닝: TUNE_THRESHOLDS=1")


if __name__ == "__main__":
    main()
