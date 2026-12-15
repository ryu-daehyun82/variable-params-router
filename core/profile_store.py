"""
ProfileStore - state 프로파일 로드/머지
- state_profiles.json에서 LLM 호출 스펙 로드
- defaults와 머지
- schema_ref 해석
"""
import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional


def deep_merge(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, Any]:
    """a 위에 b를 덮어씌우는 deep merge"""
    out = deepcopy(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = deepcopy(v)
    return out


class ProfileStore:
    """State 프로파일 저장소"""
    
    def __init__(
        self, 
        profiles_path: Optional[str] = None, 
        schemas_dir: Optional[str] = None
    ):
        base = Path(__file__).parent.parent
        self.profiles_path = Path(profiles_path) if profiles_path else base / "config" / "state_profiles.json"
        self.schemas_dir = Path(schemas_dir) if schemas_dir else base / "config" / "schemas"
        self._profiles: Optional[Dict[str, Any]] = None
        self._schema_cache: Dict[str, Dict[str, Any]] = {}

    def _load_profiles(self) -> Dict[str, Any]:
        """프로파일 로드 (캐시)"""
        if self._profiles is None:
            self._profiles = json.loads(
                self.profiles_path.read_text(encoding="utf-8")
            )
        return self._profiles

    def load(self, state: str) -> Dict[str, Any]:
        """
        state에 해당하는 프로파일 로드
        - _defaults와 머지
        - schema_ref 해석
        """
        data = self._load_profiles()
        defaults = data.get("_defaults", {})
        profile = data.get(state, {})
        
        # defaults와 머지
        merged = deep_merge(defaults, profile)

        # schema_ref 해석
        output = merged.get("output", {})
        if output.get("type") == "json_schema" and "schema_ref" in output:
            schema_name = output["schema_ref"]
            output["schema"] = self.load_schema(schema_name)
        
        return merged

    def load_schema(self, name: str) -> Dict[str, Any]:
        """스키마 파일 로드 (캐시)"""
        if name in self._schema_cache:
            return self._schema_cache[name]
        
        schema_path = self.schemas_dir / f"{name}.json"
        if not schema_path.exists():
            raise FileNotFoundError(f"Schema not found: {schema_path}")
        
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self._schema_cache[name] = schema
        return schema

    def list_states(self) -> list:
        """사용 가능한 state 목록"""
        data = self._load_profiles()
        return [k for k in data.keys() if not k.startswith("_")]

    def reload(self):
        """강제 리로드"""
        self._profiles = None
        self._schema_cache = {}


# 싱글톤 인스턴스
_store: Optional[ProfileStore] = None


def get_store() -> ProfileStore:
    """기본 ProfileStore 인스턴스 반환"""
    global _store
    if _store is None:
        _store = ProfileStore()
    return _store


def load_profile(state: str) -> Dict[str, Any]:
    """편의 함수: state 프로파일 로드"""
    return get_store().load(state)
