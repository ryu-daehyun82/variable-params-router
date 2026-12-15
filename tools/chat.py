#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Interactive LLM Chat with Variable Parameters

대화형 테스트 도구:
- 실시간 state/verdict 확인
- 섀도우 모드 비교
- force_commit 토글

Usage:
  python tools/chat.py
  python tools/chat.py --model qwen2.5-coder:7b
  python tools/chat.py --backend middleware

Commands:
  /quit, /exit       종료
  /force             force_commit 토글
  /state             현재 설정 표시
  /shadow            섀도우 모드 상태
  /history           최근 요청 히스토리
  /clear             히스토리 클리어
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.runtime import Runtime, RuntimeResult


def print_result(result: RuntimeResult, verbose: bool = True):
    """결과 출력"""
    print()
    print(f"[{result.request_id}] State: {result.state} (score={result.state_score:.3f})")
    print(f"         Verdict: {result.verdict} (score={result.verdict_score:.3f})")
    
    if result.shadow_state:
        same_state = "=" if result.shadow_state == result.state else "≠"
        same_verdict = "=" if result.shadow_verdict == result.verdict else "≠"
        print(f"         Shadow: {result.shadow_state} {same_state} → {result.shadow_verdict} {same_verdict}")
    
    if result.model:
        print(f"         Model: {result.model} ({result.backend}) {result.latency_ms}ms")
    
    print()
    print(f"[{result.response_type.upper()}]")
    print("-" * 60)
    print(result.response)
    print("-" * 60)
    
    if result.error:
        print(f"⚠️ Error: {result.error}")


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Interactive LLM Chat")
    parser.add_argument("--backend", default=os.getenv("LLM_BACKEND", "ollama"))
    parser.add_argument("--model", default=os.getenv("DEFAULT_MODEL", "llama3.2:1b"))
    parser.add_argument("--force", action="store_true", help="Start with force_commit=True")
    args = parser.parse_args()
    
    os.environ["LLM_BACKEND"] = args.backend
    os.environ["DEFAULT_MODEL"] = args.model
    
    runtime = Runtime(backend=args.backend)
    force_commit = args.force
    history = []
    
    print("=" * 60)
    print("🤖 Variable Parameters LLM Chat")
    print("=" * 60)
    print(f"Backend: {args.backend}")
    print(f"Model: {args.model}")
    print(f"Force COMMIT: {force_commit}")
    print()
    print("Commands: /quit /force /state /shadow /history /clear")
    print("=" * 60)
    print()
    
    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            break
        
        if not user_input:
            continue
        
        # Commands
        if user_input.lower() in ("/quit", "/exit", "/q"):
            print("Bye!")
            break
        
        elif user_input.lower() == "/force":
            force_commit = not force_commit
            print(f"Force COMMIT: {force_commit}")
            continue
        
        elif user_input.lower() == "/state":
            print(f"Backend: {args.backend}")
            print(f"Model: {args.model}")
            print(f"Force COMMIT: {force_commit}")
            print(f"History: {len(history)} requests")
            continue
        
        elif user_input.lower() == "/shadow":
            from core.config_router import is_shadow_mode
            shadow = is_shadow_mode()
            print(f"Shadow Mode: {shadow}")
            continue
        
        elif user_input.lower() == "/history":
            if not history:
                print("(empty)")
            else:
                for i, h in enumerate(history[-10:], 1):
                    print(f"{i}. [{h['id']}] {h['verdict']} → {h['response_type']}")
            continue
        
        elif user_input.lower() == "/clear":
            history.clear()
            print("History cleared.")
            continue
        
        elif user_input.startswith("/"):
            print(f"Unknown command: {user_input}")
            continue
        
        # Run pipeline
        result = runtime.run(user_input, force_commit=force_commit)
        
        history.append({
            "id": result.request_id,
            "input": user_input[:50],
            "state": result.state,
            "verdict": result.verdict,
            "response_type": result.response_type,
        })
        
        print_result(result)
        print()


if __name__ == "__main__":
    main()
