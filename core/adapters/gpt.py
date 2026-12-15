"""
OpenAI/GPT Adapter
- response_format 지원
"""
from typing import Any, Dict, List

from .base import BaseAdapter
from core.call_spec import CallSpec


class GPTAdapter(BaseAdapter):
    """OpenAI/GPT용 어댑터"""
    
    def compile(self, profile: Dict[str, Any], runtime: Dict[str, Any]) -> CallSpec:
        common = self._common(profile, runtime)

        user_input = runtime.get("user_input", "")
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
                "adapter": "gpt"
            }
        )
