"""
State Selector - 점수 기반 상태 선택

Features:
- entry 가드로 후보 필터링
- domain 매칭 보너스 (specificity)
- signals.weights 기반 점수화
- risk 정합성 보정
- priority 반영
- Over-Deferral 방지 페널티
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# -------------------------
# Guard DSL evaluator
# -------------------------

def _exists(v: Any) -> bool:
    return v is not None and not (isinstance(v, str) and v.strip() == "")


def eval_leaf(signals: Dict[str, Any], leaf: Dict[str, Any]) -> Tuple[bool, str]:
    """
    leaf = { "signal": "...", "op": "...", "value": ... }
    returns (passed, rule_str)
    """
    sname = leaf.get("signal")
    op = leaf.get("op", "eq")
    value = leaf.get("value", None)

    sval = signals.get(sname)
    rule_str = f"{sname}{op}{value}"

    if op == "exists":
        return (_exists(sval), f"{sname}:exists")

    if op == "eq":
        return (sval == value, rule_str)
    if op == "ne":
        return (sval != value, rule_str)

    # numeric comparisons
    if op in ("gt", "gte", "lt", "lte"):
        try:
            a = float(sval)
            b = float(value)
        except Exception:
            return (False, rule_str)

        if op == "gt":  return (a > b, rule_str)
        if op == "gte": return (a >= b, rule_str)
        if op == "lt":  return (a < b, rule_str)
        if op == "lte": return (a <= b, rule_str)

    # list/string ops
    if op == "in":
        try:
            return (sval in value, rule_str)
        except Exception:
            return (False, rule_str)
    if op == "nin":
        try:
            return (sval not in value, rule_str)
        except Exception:
            return (False, rule_str)

    if op == "contains":
        if isinstance(sval, str) and isinstance(value, str):
            return (value in sval, rule_str)
        if isinstance(sval, list):
            return (value in sval, rule_str)
        return (False, rule_str)

    # unknown op => fail closed
    return (False, rule_str)


def eval_guard(signals: Dict[str, Any], guard: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """
    guard: { "all": [...], "any": [...], "not": ... }
    returns (passed, fired_rules)
    """
    fired: List[str] = []

    if not isinstance(guard, dict) or not guard:
        return True, fired

    if "not" in guard:
        ok, r = eval_guard(signals, guard["not"]) if isinstance(guard["not"], dict) else eval_leaf(signals, guard["not"])
        fired += [f"not({x})" for x in (r if isinstance(r, list) else [r])]
        return (not ok, fired)

    all_nodes = guard.get("all", [])
    any_nodes = guard.get("any", [])

    # evaluate ALL
    all_ok = True
    for node in all_nodes:
        if isinstance(node, dict) and ("all" in node or "any" in node or "not" in node):
            ok, r = eval_guard(signals, node)
            if not ok:
                all_ok = False
            fired += [f"all:{x}" for x in r]
        else:
            ok, r = eval_leaf(signals, node)
            if not ok:
                all_ok = False
            fired.append(f"all:{r}")

    # evaluate ANY
    if any_nodes:
        any_ok = False
        any_local_rules = []
        for node in any_nodes:
            if isinstance(node, dict) and ("all" in node or "any" in node or "not" in node):
                ok, r = eval_guard(signals, node)
                any_local_rules += [f"any:{x}" for x in r]
            else:
                ok, r = eval_leaf(signals, node)
                any_local_rules.append(f"any:{r}")
            if ok:
                any_ok = True
        fired += any_local_rules
    else:
        any_ok = True

    return (all_ok and any_ok, fired)


# -------------------------
# Scoring
# -------------------------

def clamp01(x: float) -> float:
    if x < 0: return 0.0
    if x > 1: return 1.0
    return x


def bool_to_score(v: Any) -> float:
    return 1.0 if v is True else 0.0


def signal_value_to_float(v: Any) -> float:
    if isinstance(v, bool):
        return bool_to_score(v)
    if isinstance(v, (int, float)):
        return clamp01(float(v)) if 0 <= float(v) <= 1 else clamp01(float(v) / 10.0)
    if isinstance(v, str):
        s = v.lower().strip()
        if s in ("high", "true", "yes", "y"): return 1.0
        if s in ("medium", "mid"): return 0.5
        if s in ("low", "false", "no", "n"): return 0.0
    return 0.0


def weighted_score(signals: Dict[str, Any], weights: Dict[str, float]) -> float:
    if not weights:
        return 0.0
    total_w = sum(abs(w) for w in weights.values()) or 1.0
    acc = 0.0
    for k, w in weights.items():
        acc += signal_value_to_float(signals.get(k)) * float(w)
    return clamp01(acc / total_w)


# -------------------------
# Selector
# -------------------------

@dataclass
class Candidate:
    state: str
    score: float
    passed_entry: bool
    fired_rules: List[str]
    priority: int = 0


class StateSelector:
    """점수 기반 상태 선택기"""
    
    def __init__(self, states_path: Optional[str] = None):
        if states_path:
            self.states_path = Path(states_path)
        else:
            self.states_path = Path(__file__).parent.parent / "config" / "states.standard.json"
        
        if self.states_path.exists():
            self.states_doc = json.loads(self.states_path.read_text(encoding="utf-8"))
        else:
            fallback = self.states_path.parent / "states.json"
            self.states_doc = json.loads(fallback.read_text(encoding="utf-8"))
        
        self.defaults = self.states_doc.get("defaults", {})
        self.states = self.states_doc.get("states", [])

    def _state_attr(self, st: Dict[str, Any], key: str, default=None):
        v = st.get(key, None)
        if v is None:
            v = self.defaults.get(key, default)
        return v

    def _risk_level_to_target(self, risk_level: Optional[int]) -> float:
        if not isinstance(risk_level, int):
            return 0.5
        return (max(1, min(5, risk_level)) - 1) / 4.0

    def score_state(self, st: Dict[str, Any], signals: Dict[str, Any]) -> Tuple[float, List[str]]:
        fired: List[str] = []
        s = 0.0

        # ========================================
        # 1. DOMAIN MATCHING (가장 중요!)
        # ========================================
        signal_domain = signals.get("domain")
        state_domain = self._state_attr(st, "domain", "general")
        
        if signal_domain and state_domain:
            if signal_domain == state_domain:
                # 도메인 정확히 일치: 큰 보너스
                s += 0.50
                fired.append(f"domain_match:{signal_domain}=+0.50")
            elif state_domain == "general":
                # general은 fallback으로 약간의 점수
                s += 0.10
                fired.append("domain_general_fallback=+0.10")
            # 다른 도메인이면 0점

        # ========================================
        # 2. SIGNAL WEIGHTS (보조)
        # ========================================
        weights = (st.get("signals") or {}).get("weights") or {}
        w_score = weighted_score(signals, weights)
        s += w_score * 0.25  # 가중치 점수는 25%만 반영
        fired.append(f"weighted={round(w_score,3)}*0.25")

        # ========================================
        # 3. RISK ALIGNMENT
        # ========================================
        risk_score = signals.get("risk_score")
        if risk_score is not None:
            try:
                r = float(risk_score)
            except Exception:
                r = None
            if r is not None:
                target = self._risk_level_to_target(self._state_attr(st, "risk_level", None))
                dist = abs(clamp01(r) - target)
                align = 1.0 - dist
                s += align * 0.15  # 15%만 반영
                fired.append(f"risk_align(t={round(target,2)})={round(align,3)}*0.15")

        # ========================================
        # 4. BOOSTS
        # ========================================
        evidence_need = signals.get("evidence_needed")
        st_evidence = self._state_attr(st, "evidence", None)
        if evidence_need is True and st_evidence == "required":
            s += 0.08
            fired.append("boost:evidence_required=+0.08")

        user_goal = signals.get("user_goal")
        if user_goal and isinstance(user_goal, str):
            name = st.get("name", "").lower()
            if user_goal.lower() in ("brainstorm", "explore") and "aggressive" in name:
                s += 0.05
                fired.append("boost:goal_aggressive")
            if user_goal.lower() in ("safety", "audit") and "conservative" in name:
                s += 0.05
                fired.append("boost:goal_conservative")

        # ========================================
        # 5. PENALTIES
        # ========================================
        if signals.get("missing_data") is True and signals.get("high_uncertainty") is not True:
            if "conservative" in st.get("name", "").lower():
                s -= 0.05
                fired.append("penalty:overdeferral=-0.05")

        return clamp01(s), fired

    def select(self, signals: Dict[str, Any], top_k: int = 5) -> Dict[str, Any]:
        candidates: List[Candidate] = []

        for st in self.states:
            name = st.get("name") or st.get("state_id")
            if not name:
                continue

            entry = st.get("entry", {}) or {}
            passed, fired_entry = eval_guard(signals, entry)

            if passed:
                score, fired_score = self.score_state(st, signals)
            else:
                score, fired_score = 0.0, []
            
            fired = []
            if fired_entry:
                fired += [f"entry.{x}" for x in fired_entry]
            fired += fired_score
            
            priority = st.get("priority", 0)

            candidates.append(Candidate(
                state=name, 
                score=score, 
                passed_entry=passed, 
                fired_rules=fired,
                priority=priority
            ))

        # filter passed candidates
        passed = [c for c in candidates if c.passed_entry]
        pool = passed if passed else candidates

        # 정렬: score DESC, priority DESC
        pool.sort(key=lambda c: (c.score, c.priority), reverse=True)
        chosen = pool[0].state if pool else None

        rules_fired = []
        if chosen:
            for c in pool:
                if c.state == chosen:
                    rules_fired = c.fired_rules
                    break

        return {
            "chosen_state": chosen,
            "candidates": [
                {"state": c.state, "score": round(c.score, 4), "passed_entry": c.passed_entry, "priority": c.priority}
                for c in pool[:max(1, top_k)]
            ],
            "signals": signals,
            "rules_fired": rules_fired,
            "meta": {
                "passed_entry_count": len(passed),
                "total_states": len(self.states),
                "fallback_used": (len(passed) == 0)
            }
        }


# 편의 함수
_selector: Optional[StateSelector] = None


def get_selector(states_path: Optional[str] = None) -> StateSelector:
    global _selector
    if _selector is None:
        _selector = StateSelector(states_path)
    return _selector


def select_state(signals: Dict[str, Any], top_k: int = 5) -> Dict[str, Any]:
    return get_selector().select(signals, top_k)
