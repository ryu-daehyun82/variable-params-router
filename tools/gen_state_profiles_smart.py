#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Smart generator for config/state_profiles.json from config/states.json

Features:
- Extracts per-state attributes: risk, domain, style, evidence, tools, output
- Uses name hints for inference
- Adds missing states only (safe)
- FILL_BLANKS=1 to fill missing fields for existing profiles

Usage:
  python3 tools/gen_state_profiles_smart.py
  FILL_BLANKS=1 python3 tools/gen_state_profiles_smart.py
"""

import json
import os
from pathlib import Path
from copy import deepcopy
from datetime import datetime
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
STATES_PATH = ROOT / "config" / "states.json"
PROFILES_PATH = ROOT / "config" / "state_profiles.json"
SCHEMAS_DIR = ROOT / "config" / "schemas"

FILL_BLANKS = os.getenv("FILL_BLANKS", "0") == "1"

DEFAULTS = {
    "_defaults": {
        "sampling": {"temperature": 0.4, "top_p": 0.9, "max_tokens": 900},
        "system_rules": [
            "모르는 것은 모른다고 말하고, 근거가 없으면 단정하지 않는다.",
            "추측이 섞이면 '가정'으로 분리해 명시한다.",
            "근거 부족 시 최소 질문만 요청한다."
        ],
        "output": {"type": "text"},
        "tools": {"allow": [], "deny": [], "max_calls": 0}
    }
}


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def deep_merge_keep_existing(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """base 위에 patch를 머지하되 기존 값 유지"""
    out = deepcopy(base)
    for k, v in patch.items():
        if k not in out:
            out[k] = deepcopy(v)
            continue
        if isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge_keep_existing(out[k], v)
        elif isinstance(out[k], list) and isinstance(v, list):
            if len(out[k]) == 0:
                out[k] = deepcopy(v)
    return out


def deep_merge_overwrite(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    """patch가 base를 덮어씀"""
    out = deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge_overwrite(out[k], v)
        else:
            out[k] = deepcopy(v)
    return out


def normalize_states(states_json: Any) -> Dict[str, Dict[str, Any]]:
    """states.json을 {state_name: state_obj} 형태로 정규화"""
    if isinstance(states_json, dict) and "states" in states_json:
        s = states_json["states"]
        if isinstance(s, list):
            out = {}
            for item in s:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("state_id", "")
                    if name:
                        out[name] = item
            return out
        if isinstance(s, dict):
            return {k: (v if isinstance(v, dict) else {"value": v}) for k, v in s.items()}

    if isinstance(states_json, dict):
        meta_keys = {"_meta", "meta", "version", "description", "defaults"}
        return {k: (v if isinstance(v, dict) else {"value": v}) 
                for k, v in states_json.items() if k not in meta_keys}

    raise ValueError("Unsupported states.json shape")


def get_any(d: Dict[str, Any], keys: List[str], default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def parse_risk(state_obj: Dict[str, Any]) -> Optional[float]:
    """risk 값을 0~1 float로 변환"""
    v = get_any(state_obj, ["risk", "risk_score", "risk_level"])
    if v is None:
        return None
    if isinstance(v, (int, float)):
        if isinstance(v, int) and 1 <= v <= 5:
            return (v - 1) / 4.0
        if 0 <= float(v) <= 1:
            return float(v)
        return float(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("low", "safe", "conservative"):
            return 0.2
        if s in ("medium", "mid", "normal"):
            return 0.5
        if s in ("high", "aggressive", "risky"):
            return 0.8
    return None


def guess_from_name(name: str) -> Dict[str, Any]:
    """이름에서 힌트 추출"""
    lower = name.lower()
    info = {"domain": None, "conservatism": None, "style": None, "evidence": None}

    if "trading" in lower or "trade" in lower:
        info["domain"] = "trading"
    if "security" in lower:
        info["domain"] = "security"
    if "care" in lower:
        info["domain"] = "care"
    if "quran" in lower:
        info["domain"] = "quran"
    if "creative" in lower:
        info["domain"] = "creative"
    if "qa" in lower:
        info["domain"] = "qa"
        
    if "audit" in lower or "auditor" in lower:
        info["style"] = "auditor"
    if "evidence" in lower:
        info["evidence"] = "required"
    if "conservative" in lower or "safe" in lower:
        info["conservatism"] = "conservative"
    if "aggressive" in lower or "risk" in lower:
        info["conservatism"] = "aggressive"
    if "strict" in lower:
        info["conservatism"] = "conservative"
    if "open" in lower or "balanced" in lower:
        info["conservatism"] = None
        
    return info


def sampling_from_risk(risk01: Optional[float], conservatism: Optional[str]) -> Dict[str, Any]:
    """risk와 보수성에 따라 샘플링 파라미터 결정"""
    if conservatism == "conservative":
        return {"temperature": 0.2, "top_p": 0.7, "max_tokens": 800}
    if conservatism == "aggressive":
        return {"temperature": 0.55, "top_p": 0.95, "max_tokens": 900}

    if risk01 is None:
        return {"temperature": 0.35, "top_p": 0.9, "max_tokens": 900}

    temp = 0.2 + (0.6 - 0.2) * risk01
    top_p = 0.7 + (0.98 - 0.7) * risk01
    max_tokens = 800 + int(200 * risk01)
    return {"temperature": round(temp, 2), "top_p": round(top_p, 2), "max_tokens": max_tokens}


def infer_output(domain: Optional[str], style: Optional[str], evidence: Optional[str], 
                 state_obj: Dict[str, Any]) -> Dict[str, Any]:
    fmt = get_any(state_obj, ["output", "format", "response_format"])
    if isinstance(fmt, dict):
        return fmt
    if isinstance(fmt, str):
        f = fmt.lower()
        if "json_schema" in f:
            return {"type": "json_schema", "schema_ref": "audit_answer_v1"}
        if "json" in f:
            return {"type": "json"}
        if "text" in f:
            return {"type": "text"}

    if style == "auditor" or evidence == "required" or domain in ["trading", "security", "quran", "qa"]:
        return {"type": "json_schema", "schema_ref": "audit_answer_v1"}
    return {"type": "text"}


def infer_tools(domain: Optional[str], state_obj: Dict[str, Any]) -> Dict[str, Any]:
    tools = get_any(state_obj, ["tools", "tool_policy"])
    if isinstance(tools, dict):
        allow = tools.get("allow", [])
        deny = tools.get("deny", [])
        max_calls = tools.get("max_calls", 0)
        return {"allow": list(allow), "deny": list(deny), "max_calls": max_calls}

    if domain == "trading":
        return {"allow": ["calc", "price_fetch"], "deny": ["web_browse"], "max_calls": 3}
    if domain == "security":
        return {"allow": ["vuln_scan", "cve_lookup"], "deny": ["exploit"], "max_calls": 10}
    if domain == "care":
        return {"allow": ["health_check", "emergency_call"], "deny": [], "max_calls": 5}
    if domain == "quran":
        return {"allow": ["quran_search", "hadith_search"], "deny": [], "max_calls": 5}
    return {"allow": [], "deny": [], "max_calls": 0}


def infer_system_rules(domain: Optional[str], style: Optional[str], evidence: Optional[str],
                       state_obj: Dict[str, Any]) -> List[str]:
    rules = []

    explicit = get_any(state_obj, ["system_rules", "rules", "policy"])
    if isinstance(explicit, list):
        rules.extend([str(x) for x in explicit if str(x).strip()])
    elif isinstance(explicit, str) and explicit.strip():
        rules.append(explicit.strip())

    if domain == "trading":
        rules += [
            "투자 조언을 단정적으로 하지 않는다. 조건/리스크/근거를 분리한다.",
            "불확실성이 크면 DEFER로 보류한다."
        ]
    if domain == "security":
        rules += [
            "보안 판단은 보수적으로 한다.",
            "오탐(false positive)을 최소화한다."
        ]
    if domain == "quran":
        rules += [
            "코란 해석은 신뢰할 수 있는 출처만 인용한다.",
            "학파별 견해 차이가 있으면 명시한다."
        ]
    if style == "auditor":
        rules += ["감사관 톤: 주장/근거/가정/미확인을 분리해 보고한다."]
    if evidence == "required":
        rules += ["근거가 부족하면 반드시 DEFER로 판정한다."]

    # 중복 제거
    seen = set()
    out = []
    for r in rules:
        if r not in seen:
            out.append(r)
            seen.add(r)
    return out


def build_profile(state_name: str, state_obj: Dict[str, Any]) -> Dict[str, Any]:
    """state 정보에서 프로파일 생성"""
    domain = get_any(state_obj, ["domain", "category"])
    style = get_any(state_obj, ["style", "persona"])
    evidence = get_any(state_obj, ["evidence", "evidence_mode"])

    name_guess = guess_from_name(state_name)
    domain = domain or name_guess["domain"]
    style = style or name_guess["style"]
    evidence = evidence or name_guess["evidence"]

    risk01 = parse_risk(state_obj)
    conservatism = name_guess["conservatism"]

    profile = {
        "sampling": sampling_from_risk(risk01, conservatism),
        "system_rules": infer_system_rules(domain, style, evidence, state_obj),
        "output": infer_output(domain, style, evidence, state_obj),
        "tools": infer_tools(domain, state_obj),
        "risk_policy": get_any(state_obj, ["risk_policy"], {}),
        "notes": {
            "inferred": {
                "domain": domain,
                "style": style,
                "evidence": evidence,
                "conservatism": conservatism
            }
        }
    }

    return profile


def main():
    if not STATES_PATH.exists():
        raise FileNotFoundError(f"Missing: {STATES_PATH}")

    states_json = read_json(STATES_PATH)
    states_map = normalize_states(states_json)

    if PROFILES_PATH.exists():
        profiles = read_json(PROFILES_PATH)
    else:
        profiles = deepcopy(DEFAULTS)

    if "_defaults" not in profiles:
        profiles = deep_merge_overwrite(deepcopy(DEFAULTS), profiles)

    profiles["_defaults"]["notes"] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "fill_blanks": FILL_BLANKS
    }

    added = []
    filled = []

    for state_name, state_obj in states_map.items():
        inferred = build_profile(state_name, state_obj)

        if state_name not in profiles:
            profiles[state_name] = inferred
            added.append(state_name)
        elif FILL_BLANKS:
            before = deepcopy(profiles[state_name])
            profiles[state_name] = deep_merge_keep_existing(profiles[state_name], inferred)
            if profiles[state_name] != before:
                filled.append(state_name)

    write_json(PROFILES_PATH, profiles)

    print("✅ state_profiles.json updated (SMART)")
    print(f"- states found: {len(states_map)}")
    print(f"- added new profiles: {len(added)}")
    if added:
        print("  + " + ", ".join(added))
    if FILL_BLANKS:
        print(f"- filled blanks: {len(filled)}")
        if filled:
            print("  * " + ", ".join(filled))


if __name__ == "__main__":
    main()
