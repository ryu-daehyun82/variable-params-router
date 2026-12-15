"""
Audit Trail - 왜 이 state? 무엇이 적용됐나?

로그 포맷: JSONL (한 요청당 1줄)
- state_selection: 왜 이 state가 선택됐나
- profile_applied: 어떤 파라미터가 적용됐나
- adapter: 어떤 어댑터/모델이 사용됐나
"""
import json
import hashlib
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


def _to_primitive(obj: Any) -> Any:
    """dataclass/dict/list를 primitive로 변환"""
    if is_dataclass(obj):
        return asdict(obj)
    if isinstance(obj, dict):
        return {k: _to_primitive(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_primitive(v) for v in obj]
    return obj


def sha256_of(obj: Any) -> str:
    """객체의 SHA256 해시"""
    s = json.dumps(_to_primitive(obj), ensure_ascii=False, sort_keys=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(s).hexdigest()[:16]  # 앞 16자리만


def now_iso() -> str:
    """현재 시간 ISO 형식"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


class AuditTrailLogger:
    """Audit Trail 로거"""
    
    def __init__(self, path: str = "logs/audit_trail.jsonl"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, record: Dict[str, Any]) -> None:
        """로그 기록"""
        record = dict(record)
        record.setdefault("ts", now_iso())
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def read_all(self) -> list:
        """모든 로그 읽기"""
        if not self.path.exists():
            return []
        records = []
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        return records

    def read_last(self, n: int = 10) -> list:
        """마지막 n개 로그"""
        all_records = self.read_all()
        return all_records[-n:]


def build_audit_record(
    request_id: str,
    user_input: str,
    state_selection: Dict[str, Any],
    profile: Dict[str, Any],
    adapter_name: str,
    model: str,
    call_spec: Any,
    verdict: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Audit 레코드 생성
    
    Args:
        request_id: 요청 ID
        user_input: 사용자 입력
        state_selection: 상태 선택 정보 (chosen_state, signals, rules_fired, candidates)
        profile: 적용된 프로파일
        adapter_name: 어댑터 이름
        model: 모델명
        call_spec: 최종 호출 스펙
        verdict: 판정 결과 (optional)
    """
    output = profile.get("output", {})
    schema_name = None
    if output.get("type") == "json_schema":
        schema_name = output.get("schema_ref") or (output.get("schema", {}) or {}).get("name")

    profile_applied = {
        "sampling": profile.get("sampling", {}),
        "tools": profile.get("tools", {}),
        "output": {"type": output.get("type", "text"), "schema": schema_name},
        "system_rules_count": len(profile.get("system_rules", [])),
        "system_rules_hash": sha256_of(profile.get("system_rules", [])),
        "profile_hash": sha256_of(profile),
    }

    record = {
        "request_id": request_id,
        "user_input_preview": user_input[:100] + "..." if len(user_input) > 100 else user_input,
        "state_selection": state_selection,
        "profile_applied": profile_applied,
        "adapter": {
            "name": adapter_name,
            "model": model,
            "call_spec_hash": sha256_of(call_spec)
        }
    }
    
    if verdict:
        record["verdict"] = verdict
    
    return record


# 싱글톤 로거
_logger: Optional[AuditTrailLogger] = None


def get_logger(path: str = "logs/audit_trail.jsonl") -> AuditTrailLogger:
    """기본 로거 인스턴스"""
    global _logger
    if _logger is None:
        _logger = AuditTrailLogger(path)
    return _logger


def log_audit(
    request_id: str,
    user_input: str,
    state_selection: Dict[str, Any],
    profile: Dict[str, Any],
    adapter_name: str,
    model: str,
    call_spec: Any,
    verdict: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """편의 함수: Audit 로그 기록"""
    record = build_audit_record(
        request_id=request_id,
        user_input=user_input,
        state_selection=state_selection,
        profile=profile,
        adapter_name=adapter_name,
        model=model,
        call_spec=call_spec,
        verdict=verdict
    )
    get_logger().log(record)
    return record
