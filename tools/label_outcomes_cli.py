#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Label outcomes for audit trail records.

Keys:
  g = good
  d = bad_overdefer
  c = bad_overcommit
  r = bad_reject
  s = skip
  q = quit

Usage:
  python3 tools/label_outcomes_cli.py
  IN=logs/audit_trail.jsonl OUT=logs/audit_trail.labeled.jsonl python3 tools/label_outcomes_cli.py
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
IN_PATH = Path(os.getenv("IN", str(ROOT / "logs" / "audit_trail.jsonl")))
OUT_PATH = Path(os.getenv("OUT", str(ROOT / "logs" / "audit_trail.labeled.jsonl")))

LABELS = {
    "g": "good",
    "d": "bad_overdefer",
    "c": "bad_overcommit",
    "r": "bad_reject",
}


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


def write_jsonl(p: Path, rows: List[Dict[str, Any]]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def compact(x, n=140):
    s = str(x).replace("\n", " ").strip()
    return s if len(s) <= n else s[:n] + "…"


def main():
    rows = read_jsonl(IN_PATH)
    if not rows:
        print("❌ no records:", IN_PATH)
        return

    out = []
    labeled = 0
    skipped = 0
    already_labeled = 0

    for i, rec in enumerate(rows, start=1):
        outcome = (rec.get("outcome") or {}).get("label")
        if outcome:
            out.append(rec)
            already_labeled += 1
            continue

        sel = rec.get("state_selection") or {}
        chosen = sel.get("chosen_state")
        signals = sel.get("signals") or {}
        req_id = rec.get("request_id")
        verdict = rec.get("verdict", {})

        summary = rec.get("user_input_preview") or rec.get("user_input") or ""
        if not summary:
            summary = compact(signals)

        print("\n" + "="*72)
        print(f"[{i}/{len(rows)}] request_id={req_id}")
        print(f"chosen_state: {chosen}")
        print(f"signals: {compact(signals, 200)}")
        print(f"preview: {compact(summary, 200)}")
        if verdict:
            print(f"verdict: {verdict.get('verdict')} (score={verdict.get('score')})")
        print("-"*72)
        print("g=good | d=bad_overdefer | c=bad_overcommit | r=bad_reject | s=skip | q=quit")
        
        try:
            key = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            out.append(rec)
            out.extend(rows[i:])
            break

        if key == "q":
            out.append(rec)
            out.extend(rows[i:])
            break
        if key == "s" or key == "":
            skipped += 1
            out.append(rec)
            continue
        if key in LABELS:
            rec["outcome"] = {"label": LABELS[key]}
            labeled += 1
            out.append(rec)
        else:
            skipped += 1
            out.append(rec)

    write_jsonl(OUT_PATH, out)
    print("\n✅ labeling done")
    print(f"- input : {IN_PATH}")
    print(f"- output: {OUT_PATH}")
    print(f"- already labeled: {already_labeled}")
    print(f"- newly labeled: {labeled}")
    print(f"- skipped: {skipped}")


if __name__ == "__main__":
    main()
