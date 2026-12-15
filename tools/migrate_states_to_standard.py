#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Migrate config/states.json to standard schema:

{
  "version": "1.0",
  "defaults": {...},
  "states": [ {stateObj}, ... ]
}

Supports legacy shapes:
1) {"states":[{"name":"A", ...}, ...]}
2) {"states":{"A": {...}, "B": {...}}}
3) {"A": {...}, "B": {...}}  (top-level keys are states)

Usage:
  python3 tools/migrate_states_to_standard.py
  OVERWRITE=1 python3 tools/migrate_states_to_standard.py  # 원본 덮어쓰기
"""

import json
import os
from pathlib import Path
from copy import deepcopy
from datetime import datetime
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
IN_PATH = ROOT / "config" / "states.json"
OUT_PATH = ROOT / "config" / "states.standard.json"
OVERWRITE = os.getenv("OVERWRITE", "0") == "1"

META_KEYS = {"_meta", "meta", "description", "desc", "version", "schema"}


def read_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def write_json(p: Path, data: Any):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def as_state_obj(name: str, v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        obj = deepcopy(v)
    else:
        obj = {"value": v}
    obj.setdefault("name", name)
    obj.setdefault("description", obj.get("desc", obj.get("summary", "")))
    
    # normalize keys
    if "riskLevel" in obj and "risk_level" not in obj:
        obj["risk_level"] = obj.pop("riskLevel")
    if "riskScore" in obj and "risk_score" not in obj:
        obj["risk_score"] = obj.pop("riskScore")
    if "responseFormat" in obj and "output" not in obj:
        obj["output"] = obj.pop("responseFormat")
    if "toolPolicy" in obj and "tools" not in obj:
        obj["tools"] = obj.pop("toolPolicy")
    return obj


def normalize_to_list(states_json: Any) -> List[Dict[str, Any]]:
    # Case A: {"states": [...]}
    if isinstance(states_json, dict) and isinstance(states_json.get("states"), list):
        out = []
        for item in states_json["states"]:
            if isinstance(item, dict):
                name = item.get("name") or item.get("state_id", "")
                out.append(as_state_obj(name, item))
        return out

    # Case B: {"states": {"A": {...}}}
    if isinstance(states_json, dict) and isinstance(states_json.get("states"), dict):
        out = []
        for k, v in states_json["states"].items():
            out.append(as_state_obj(k, v))
        return out

    # Case C: {"A": {...}, "B": {...}} (top-level)
    if isinstance(states_json, dict):
        out = []
        for k, v in states_json.items():
            if k in META_KEYS:
                continue
            if not isinstance(v, (dict, str, int, float, bool, list)):
                continue
            out.append(as_state_obj(k, v))
        return out

    raise ValueError("Unsupported states.json shape")


def infer_defaults(states: List[Dict[str, Any]]) -> Dict[str, Any]:
    def most_common(key: str):
        vals = [s.get(key) for s in states if s.get(key) is not None]
        if not vals:
            return None
        freq = {}
        for v in vals:
            freq[v] = freq.get(v, 0) + 1
        return sorted(freq.items(), key=lambda x: x[1], reverse=True)[0][0]

    domain = most_common("domain")
    style = most_common("style")
    evidence = most_common("evidence")

    rl = [s.get("risk_level") for s in states if isinstance(s.get("risk_level"), int)]
    risk_level = None
    if rl:
        rl_sorted = sorted(rl)
        risk_level = rl_sorted[len(rl_sorted)//2]

    defaults = {}
    if domain: defaults["domain"] = domain
    if style: defaults["style"] = style
    if evidence: defaults["evidence"] = evidence
    if risk_level is not None: defaults["risk_level"] = risk_level
    return defaults


def ensure_standard_fields(state: Dict[str, Any]) -> Dict[str, Any]:
    s = deepcopy(state)
    s.setdefault("domain", None)
    s.setdefault("risk_level", s.get("risk_level", None))
    s.setdefault("style", None)
    s.setdefault("evidence", None)
    if "desc" in s and "description" not in s:
        s["description"] = s.pop("desc")
    return s


def main():
    if not IN_PATH.exists():
        raise FileNotFoundError(f"Missing {IN_PATH}")

    src = read_json(IN_PATH)
    states = normalize_to_list(src)
    states = [ensure_standard_fields(s) for s in states]
    states.sort(key=lambda x: x.get("name", ""))

    standard = {
        "version": "1.0",
        "defaults": infer_defaults(states),
        "states": states,
        "_meta": {
            "migrated_from": str(IN_PATH),
            "migrated_at": datetime.now().isoformat(timespec="seconds"),
            "note": "표준 스키마로 변환됨. 기존 필드는 최대한 유지."
        }
    }

    out = IN_PATH if OVERWRITE else OUT_PATH
    write_json(out, standard)
    print("✅ migrated states.json -> standard")
    print(f"- input : {IN_PATH}")
    print(f"- output: {out}")
    print(f"- states: {len(states)}")
    if not OVERWRITE:
        print("ℹ️ 원본 덮어쓰려면: OVERWRITE=1 python3 tools/migrate_states_to_standard.py")


if __name__ == "__main__":
    main()
