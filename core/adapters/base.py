"""
Adapter 기본 클래스
- profile + runtime → CallSpec 변환
"""
from abc import ABC, abstractmethod
from typing import Any, Dict, List

from core.call_spec import CallSpec, SamplingParams, ToolPolicy, OutputContract


def render_system(profile_rules: List[str], runtime: Dict[str, Any]) -> str:
    """
    프로파일 규칙 + 런타임 컨텍스트 → 시스템 프롬프트 생성
    """
    style = runtime.get("style")
    evidence = runtime.get("evidence")

    extra = []
    
    # 스타일별 추가 규칙
    if style == "auditor":
        extra += [
            "너는 감사관(auditor)이다. 주장/근거/가정/미확인을 분리해 보고한다.",
            "출력은 가능한 한 구조화한다."
        ]
    elif style == "teacher":
        extra += [
            "친절하고 이해하기 쉽게 설명한다.",
            "필요시 예시를 든다."
        ]
    
    # 근거 필수 모드
    if evidence == "required":
        extra += [
            "근거가 부족하면 반드시 DEFER로 판정한다.",
            "근거 없는 일반론/추측을 사실처럼 말하지 않는다."
        ]

    # 리스크 정책 요약
    ctx = runtime.get("context", {})
    risk_policy = ctx.get("risk_policy_summary")
    if risk_policy:
        extra.append(f"리스크 정책(필수 준수): {risk_policy}")

    # 시스템 프롬프트 조립
    lines = ["[SYSTEM RULES]"] + profile_rules + extra
    return "\n".join(f"- {x}" for x in lines)


class BaseAdapter(ABC):
    """Adapter 기본 클래스"""
    
    def __init__(self, model: str):
        self.model = model

    @abstractmethod
    def compile(self, profile: Dict[str, Any], runtime: Dict[str, Any]) -> CallSpec:
        """프로파일 + 런타임 → CallSpec 변환"""
        ...

    def _common(self, profile: Dict[str, Any], runtime: Dict[str, Any]) -> Dict[str, Any]:
        """공통 변환 로직"""
        sampling = profile.get("sampling", {})
        tools = profile.get("tools", {})
        output = profile.get("output", {})

        system = render_system(profile.get("system_rules", []), runtime)

        return {
            "sampling": SamplingParams(**{k: v for k, v in sampling.items() if v is not None}),
            "tool_policy": ToolPolicy(**{k: v for k, v in tools.items() if v is not None}),
            "output": OutputContract(
                type=output.get("type", "text"),
                schema=output.get("schema"),
                json_mode=(output.get("type") == "json")
            ),
            "system": system
        }
