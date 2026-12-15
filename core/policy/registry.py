"""
가변 파라미터 상태 레지스트리
- states.json 로드/캐시
- state_id로 상태 조회
"""
import json
from pathlib import Path
from typing import Dict, Any, Optional

_STATE_CACHE: Dict[str, Any] = {}
_CONFIG_LOADED = False


def _load_states(config_path: Optional[str] = None) -> Dict[str, Any]:
    """states.json 로드"""
    global _STATE_CACHE, _CONFIG_LOADED
    
    if _CONFIG_LOADED and not config_path:
        return _STATE_CACHE
    
    if not config_path:
        config_path = Path(__file__).parent.parent.parent / "config" / "states.json"
    
    with open(config_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    # state_id를 키로 하는 캐시 생성
    for state in data.get("states", []):
        _STATE_CACHE[state["state_id"]] = state
    
    _CONFIG_LOADED = True
    return _STATE_CACHE


def get_state(state_id: str) -> Optional[Dict[str, Any]]:
    """state_id로 상태 조회"""
    _load_states()
    return _STATE_CACHE.get(state_id)


def get_all_states() -> Dict[str, Any]:
    """전체 상태 반환"""
    _load_states()
    return _STATE_CACHE.copy()


def get_default_state() -> Dict[str, Any]:
    """기본 상태 반환"""
    _load_states()
    return _STATE_CACHE.get("general_balanced_v1", {})


def list_state_ids() -> list:
    """모든 state_id 목록"""
    _load_states()
    return list(_STATE_CACHE.keys())


def reload_states(config_path: Optional[str] = None):
    """강제 리로드"""
    global _STATE_CACHE, _CONFIG_LOADED
    _STATE_CACHE = {}
    _CONFIG_LOADED = False
    _load_states(config_path)
