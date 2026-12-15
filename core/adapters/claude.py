"""
Claude Adapter
- 2-pass 검수용 critique 모드 지원
"""
from typing import Any, Dict, List

from .base import BaseAdapter
from core.call_spec import CallSpec


class ClaudeAdapter(BaseAdapter):
    """Claude용 어댑터"""
    
    def compile(self, profile: Dict[str, Any], runtime: Dict[str, Any]) -> CallSpec:
        common = self._common(profile, runtime)

        user_input = runtime.get("user_input", "")

        # Claude는 자기 검토/비판 패스를 system에 넣으면 잘 먹힘
        critique = runtime.get("critique", True)
        if critique:
            common["system"] += "\n- 답변 후 스스로 근거 누락/비약을 점검하고 수정한다."

        messages: List[Dict[str, str]] = [{"role": "user", "content": user_input}]

        return CallSpec(
            model=self.model,
            system=common["system"],
            messages=messages,
            sampling=common["sampling"],
            tool_policy=common["tool_policy"],
            output=common["output"],
            metadata={
                "state": runtime.get("state"),
                "style": runtime.get("style"),
                "evidence": runtime.get("evidence"),
                "critique": critique,
                "adapter": "claude"
            }
        )
