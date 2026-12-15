"""
Config Router - 활성 states 경로 결정

active_states.json을 읽어서 현재 운영 중인 states 파일 경로를 반환.
"""
import json
from pathlib import Path
from typing import Dict, Any

ROOT = Path(__file__).parent.parent


def load_router(router_path: str = None) -> Dict[str, Any]:
    """라우터 설정 전체 로드"""
    if router_path is None:
        router_path = ROOT / "config" / "active_states.json"
    else:
        router_path = Path(router_path)
    
    if not router_path.exists():
        # fallback defaults
        return {
            "active": "base",
            "shadow": "tuned",
            "base_path": str(ROOT / "config" / "states.standard.json"),
            "tuned_path": str(ROOT / "config" / "states.standard.tuned.json"),
            "shadow_mode": False,
        }
    
    router = json.loads(router_path.read_text(encoding="utf-8"))
    # Preserve existing working-directory paths, then fall back to bundled
    # configuration when the package is imported from another directory.
    for key in ("base_path", "tuned_path"):
        if key in router:
            path = Path(router[key])
            if not path.is_absolute():
                path = path.resolve() if path.exists() else ROOT / path
            router[key] = str(path)
    return router


def load_active_states_path(router_path: str = None) -> str:
    """현재 활성 states 파일 경로 반환"""
    router = load_router(router_path)
    active = router.get("active", "base")
    
    if active == "tuned":
        return router.get("tuned_path", str(ROOT / "config" / "states.standard.tuned.json"))
    return router.get("base_path", str(ROOT / "config" / "states.standard.json"))


def is_shadow_mode(router_path: str = None) -> bool:
    """섀도우 모드 활성화 여부"""
    router = load_router(router_path)
    return bool(router.get("shadow_mode", False))


def get_shadow_path(router_path: str = None) -> str:
    """섀도우 states 파일 경로 반환"""
    router = load_router(router_path)
    shadow = router.get("shadow", "tuned")
    
    if shadow == "base":
        return router.get("base_path", str(ROOT / "config" / "states.standard.json"))
    return router.get("tuned_path", str(ROOT / "config" / "states.standard.tuned.json"))
