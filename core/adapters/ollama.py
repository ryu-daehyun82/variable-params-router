"""
Ollama Adapter
- 로컬 LLM용 (system + user 합치기)
"""
from typing import Any, Dict, List

from .base import BaseAdapter
from core.call_spec import CallSpec


class OllamaAdapter(BaseAdapter):
    """Ollama용 어댑터"""
    
    def compile(self, profile: Dict[str, Any], runtime: Dict[str, Any]) -> CallSpec:
        common = self._common(profile, runtime)

        # 로컬은 system + user를 하나로 합치는 템플릿
        user_input = runtime.get("user_input", "")
        prompt = f"{common['system']}\n\n[USER]\n{user_input}\n\n[ASSISTANT]\n"

        return CallSpec(
            model=self.model,
            system="",  # 로컬은 system 분리 안 씀
            messages=[{"role": "user", "content": prompt}],
            sampling=common["sampling"],
            tool_policy=common["tool_policy"],
            output=common["output"],
            metadata={
                "state": runtime.get("state"),
                "style": runtime.get("style"),
                "evidence": runtime.get("evidence"),
                "adapter": "ollama"
            }
        )
