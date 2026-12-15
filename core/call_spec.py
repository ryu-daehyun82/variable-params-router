"""
LLM 호출 스펙 표준 모델
- adapter가 만들어야 하는 최종 호출 스펙
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolPolicy:
    """도구 정책"""
    allow: List[str] = field(default_factory=list)   # 허용 도구 이름
    deny: List[str] = field(default_factory=list)    # 금지 도구 이름
    max_calls: Optional[int] = None                  # 총 도구 호출 제한


@dataclass
class SamplingParams:
    """샘플링 파라미터"""
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    frequency_penalty: Optional[float] = None
    presence_penalty: Optional[float] = None
    seed: Optional[int] = None


@dataclass
class OutputContract:
    """출력 계약"""
    type: str = "text"  # "text" | "json" | "json_schema"
    schema: Optional[Dict[str, Any]] = None          # json_schema일 때
    json_mode: bool = False                          # OpenAI json_object 같은 것


@dataclass
class CallSpec:
    """LLM 호출 스펙"""
    model: str
    system: str
    messages: List[Dict[str, str]]                   # [{"role":"user","content":"..."}]
    sampling: SamplingParams = field(default_factory=SamplingParams)
    tool_policy: ToolPolicy = field(default_factory=ToolPolicy)
    output: OutputContract = field(default_factory=OutputContract)
    metadata: Dict[str, Any] = field(default_factory=dict)  # tracing/debug
    
    def to_dict(self) -> Dict[str, Any]:
        """딕셔너리로 변환"""
        return {
            "model": self.model,
            "system": self.system,
            "messages": self.messages,
            "sampling": {
                "temperature": self.sampling.temperature,
                "top_p": self.sampling.top_p,
                "max_tokens": self.sampling.max_tokens,
                "frequency_penalty": self.sampling.frequency_penalty,
                "presence_penalty": self.sampling.presence_penalty,
                "seed": self.sampling.seed,
            },
            "tool_policy": {
                "allow": self.tool_policy.allow,
                "deny": self.tool_policy.deny,
                "max_calls": self.tool_policy.max_calls,
            },
            "output": {
                "type": self.output.type,
                "schema": self.output.schema,
                "json_mode": self.output.json_mode,
            },
            "metadata": self.metadata,
        }
