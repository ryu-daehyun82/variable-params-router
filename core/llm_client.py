"""
LLM Client - 실제 LLM API 호출

지원 백엔드:
  - ollama: 로컬 Ollama (http://localhost:11434)
  - claude: Anthropic Claude API
  - openai: OpenAI API
  - middleware: Custom HTTP middleware gateway (http://localhost:7500)

Usage:
    from core.llm_client import LLMClient, call_llm
    
    # 직접 사용
    client = LLMClient(backend="ollama")
    response = client.chat(model="qwen2.5:7b", messages=[...])
    
    # 편의 함수
    response = call_llm(
        backend="ollama",
        model="qwen2.5:7b", 
        messages=[{"role": "user", "content": "Hello"}]
    )

Env:
    OLLAMA_HOST=http://localhost:11434
    ANTHROPIC_API_KEY=...
    OPENAI_API_KEY=...
    MIDDLEWARE_URL=http://localhost:7500
"""

import json
import os
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from core.call_spec import CallSpec, SamplingParams


def now_kst_iso() -> str:
    dt = datetime.now(timezone(timedelta(hours=9)))
    return dt.isoformat(timespec="seconds")


@dataclass
class LLMResponse:
    """LLM 응답"""
    content: str
    model: str
    backend: str
    usage: Dict[str, int] = field(default_factory=dict)  # tokens
    latency_ms: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    
    @property
    def ok(self) -> bool:
        return self.error is None


class BaseLLMClient(ABC):
    """LLM 클라이언트 베이스"""
    
    @abstractmethod
    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        sampling: Optional[SamplingParams] = None,
        **kwargs
    ) -> LLMResponse:
        pass
    
    def call_spec(self, spec: CallSpec) -> LLMResponse:
        """CallSpec으로 호출"""
        messages = spec.messages.copy()
        if spec.system:
            messages.insert(0, {"role": "system", "content": spec.system})
        
        return self.chat(
            model=spec.model,
            messages=messages,
            sampling=spec.sampling,
        )


class OllamaClient(BaseLLMClient):
    """Ollama 클라이언트"""
    
    def __init__(self, host: Optional[str] = None):
        self.host = host or os.getenv("OLLAMA_HOST", "http://localhost:11434")
    
    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        sampling: Optional[SamplingParams] = None,
        **kwargs
    ) -> LLMResponse:
        url = f"{self.host}/api/chat"
        sampling = sampling or SamplingParams()
        
        payload = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {}
        }
        
        if system:
            payload["messages"].insert(0, {"role": "system", "content": system})
        
        if sampling.temperature is not None:
            payload["options"]["temperature"] = sampling.temperature
        if sampling.top_p is not None:
            payload["options"]["top_p"] = sampling.top_p
        if sampling.max_tokens is not None:
            payload["options"]["num_predict"] = sampling.max_tokens
        
        start = datetime.now()
        
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            
            latency = int((datetime.now() - start).total_seconds() * 1000)
            
            content = result.get("message", {}).get("content", "")
            usage = {
                "prompt_tokens": result.get("prompt_eval_count", 0),
                "completion_tokens": result.get("eval_count", 0),
            }
            
            return LLMResponse(
                content=content,
                model=model,
                backend="ollama",
                usage=usage,
                latency_ms=latency,
                raw=result,
            )
        
        except Exception as e:
            latency = int((datetime.now() - start).total_seconds() * 1000)
            return LLMResponse(
                content="",
                model=model,
                backend="ollama",
                latency_ms=latency,
                error=str(e),
            )


class ClaudeClient(BaseLLMClient):
    """Anthropic Claude 클라이언트"""
    
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        self.url = "https://api.anthropic.com/v1/messages"
    
    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        sampling: Optional[SamplingParams] = None,
        **kwargs
    ) -> LLMResponse:
        if not self.api_key:
            return LLMResponse(
                content="",
                model=model,
                backend="claude",
                error="ANTHROPIC_API_KEY not set"
            )
        
        sampling = sampling or SamplingParams()
        
        # system은 별도 필드
        filtered_messages = [m for m in messages if m.get("role") != "system"]
        if not system:
            for m in messages:
                if m.get("role") == "system":
                    system = m.get("content", "")
                    break
        
        payload = {
            "model": model,
            "messages": filtered_messages,
            "max_tokens": sampling.max_tokens or 4096,
        }
        
        if system:
            payload["system"] = system
        if sampling.temperature is not None:
            payload["temperature"] = sampling.temperature
        if sampling.top_p is not None:
            payload["top_p"] = sampling.top_p
        
        start = datetime.now()
        
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                self.url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                },
                method="POST"
            )
            
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            
            latency = int((datetime.now() - start).total_seconds() * 1000)
            
            content = ""
            for block in result.get("content", []):
                if block.get("type") == "text":
                    content += block.get("text", "")
            
            usage = result.get("usage", {})
            
            return LLMResponse(
                content=content,
                model=model,
                backend="claude",
                usage={
                    "prompt_tokens": usage.get("input_tokens", 0),
                    "completion_tokens": usage.get("output_tokens", 0),
                },
                latency_ms=latency,
                raw=result,
            )
        
        except Exception as e:
            latency = int((datetime.now() - start).total_seconds() * 1000)
            return LLMResponse(
                content="",
                model=model,
                backend="claude",
                latency_ms=latency,
                error=str(e),
            )


class OpenAIClient(BaseLLMClient):
    """OpenAI 클라이언트"""
    
    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.url = "https://api.openai.com/v1/chat/completions"
    
    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        sampling: Optional[SamplingParams] = None,
        **kwargs
    ) -> LLMResponse:
        if not self.api_key:
            return LLMResponse(
                content="",
                model=model,
                backend="openai",
                error="OPENAI_API_KEY not set"
            )
        
        sampling = sampling or SamplingParams()
        
        # system 메시지 추가
        all_messages = messages.copy()
        if system and not any(m.get("role") == "system" for m in all_messages):
            all_messages.insert(0, {"role": "system", "content": system})
        
        payload = {
            "model": model,
            "messages": all_messages,
        }
        
        if sampling.temperature is not None:
            payload["temperature"] = sampling.temperature
        if sampling.top_p is not None:
            payload["top_p"] = sampling.top_p
        if sampling.max_tokens is not None:
            payload["max_tokens"] = sampling.max_tokens
        if sampling.frequency_penalty is not None:
            payload["frequency_penalty"] = sampling.frequency_penalty
        if sampling.presence_penalty is not None:
            payload["presence_penalty"] = sampling.presence_penalty
        
        start = datetime.now()
        
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                self.url,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST"
            )
            
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            
            latency = int((datetime.now() - start).total_seconds() * 1000)
            
            content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
            usage = result.get("usage", {})
            
            return LLMResponse(
                content=content,
                model=model,
                backend="openai",
                usage={
                    "prompt_tokens": usage.get("prompt_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0),
                },
                latency_ms=latency,
                raw=result,
            )
        
        except Exception as e:
            latency = int((datetime.now() - start).total_seconds() * 1000)
            return LLMResponse(
                content="",
                model=model,
                backend="openai",
                latency_ms=latency,
                error=str(e),
            )


class MiddlewareClient(BaseLLMClient):
    """Custom HTTP middleware gateway"""
    
    def __init__(self, url: Optional[str] = None):
        self.url = url or os.getenv("MIDDLEWARE_URL", "http://localhost:7500")
    
    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        sampling: Optional[SamplingParams] = None,
        task_type: str = "chat",
        provider: str = "auto",
        **kwargs
    ) -> LLMResponse:
        # 메시지 합치기
        prompt_parts = []
        if system:
            prompt_parts.append(f"[SYSTEM]\n{system}")
        for m in messages:
            role = m.get("role", "user").upper()
            content = m.get("content", "")
            prompt_parts.append(f"[{role}]\n{content}")
        
        prompt = "\n\n".join(prompt_parts)
        
        payload = {
            "prompt": prompt,
            "task_type": task_type,
            "preferred_provider": provider,
        }
        
        start = datetime.now()
        
        try:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{self.url}/ai/route",
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            
            latency = int((datetime.now() - start).total_seconds() * 1000)
            
            content = result.get("content") or result.get("response") or result.get("text", "")
            
            return LLMResponse(
                content=content,
                model=result.get("model", model),
                backend="middleware",
                usage=result.get("usage", {}),
                latency_ms=latency,
                raw=result,
            )
        
        except Exception as e:
            latency = int((datetime.now() - start).total_seconds() * 1000)
            return LLMResponse(
                content="",
                model=model,
                backend="middleware",
                latency_ms=latency,
                error=str(e),
            )


class LLMClient:
    """통합 LLM 클라이언트"""
    
    BACKENDS = {
        "ollama": OllamaClient,
        "claude": ClaudeClient,
        "openai": OpenAIClient,
        "middleware": MiddlewareClient,
    }
    
    def __init__(self, backend: str = "ollama", **kwargs):
        self.backend = backend
        if backend not in self.BACKENDS:
            raise ValueError(f"Unknown backend: {backend}. Available: {list(self.BACKENDS.keys())}")
        self.client = self.BACKENDS[backend](**kwargs)
    
    def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        sampling: Optional[SamplingParams] = None,
        **kwargs
    ) -> LLMResponse:
        return self.client.chat(
            model=model,
            messages=messages,
            system=system,
            sampling=sampling,
            **kwargs
        )
    
    def call_spec(self, spec: CallSpec) -> LLMResponse:
        return self.client.call_spec(spec)


def call_llm(
    backend: str,
    model: str,
    messages: List[Dict[str, str]],
    system: Optional[str] = None,
    sampling: Optional[SamplingParams] = None,
    **kwargs
) -> LLMResponse:
    """편의 함수: 한 번 호출"""
    client = LLMClient(backend=backend)
    return client.chat(
        model=model,
        messages=messages,
        system=system,
        sampling=sampling,
        **kwargs
    )


def detect_backend(model: str) -> str:
    """모델 이름으로 백엔드 추론"""
    model_lower = model.lower()
    
    if any(x in model_lower for x in ["claude", "anthropic"]):
        return "claude"
    elif any(x in model_lower for x in ["gpt", "o1", "davinci", "text-"]):
        return "openai"
    else:
        # 기본은 Ollama (로컬)
        return "ollama"
