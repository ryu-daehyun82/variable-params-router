"""
가변 파라미터 CLI v2
- 상태 조회/전이/테스트
- 프로파일 로드/CallSpec 생성
- StateSelector + VerdictEngine
- Audit Trail 로깅
"""
import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from core.policy.registry import get_state, get_all_states
from core.signals.extractors import extract_signals
from core.profile_store import load_profile
from core.adapters import OllamaAdapter, ClaudeAdapter, GPTAdapter
from core.audit_trail import log_audit, get_logger
from core.state_selector import select_state, StateSelector
from core.verdict_engine import decide_verdict, VerdictEngine


def cmd_list(args):
    """상태 목록 출력"""
    states = get_all_states()
    print(f"\n📋 가변 파라미터 상태 목록 ({len(states)}개)\n")
    print("-" * 60)
    for state_id, state in states.items():
        print(f"  {state_id}")
        print(f"    도메인: {state.get('domain')}")
        print(f"    위험도: {state.get('risk')}")
        print(f"    스타일: {state.get('style')}")
        print()


def cmd_show(args):
    """특정 상태 상세 출력"""
    state = get_state(args.state_id)
    if not state:
        print(f"❌ 상태 없음: {args.state_id}")
        return
    
    print(f"\n📄 상태: {args.state_id}\n")
    print(json.dumps(state, indent=2, ensure_ascii=False))


def cmd_profile(args):
    """프로파일 출력"""
    try:
        profile = load_profile(args.state_id)
        print(f"\n📄 프로파일: {args.state_id}\n")
        print(json.dumps(profile, indent=2, ensure_ascii=False))
    except Exception as e:
        print(f"❌ 에러: {e}")


def cmd_test(args):
    """전체 파이프라인 테스트 (v2: StateSelector + VerdictEngine)"""
    request_id = f"test_{uuid.uuid4().hex[:8]}"
    
    print(f"\n🧪 테스트 입력: {args.text}")
    print(f"📌 Request ID: {request_id}\n")
    
    # 1. 신호 추출
    signals = extract_signals(args.text)
    
    # 추가 신호 주입 (테스트용)
    if args.risk_score is not None:
        signals["risk_score"] = args.risk_score
    if args.evidence_count is not None:
        signals["evidence_count"] = args.evidence_count
    if args.evidence_quality is not None:
        signals["evidence_quality"] = args.evidence_quality
    
    print("📡 추출된 신호:")
    print(json.dumps(signals, indent=2, ensure_ascii=False))
    
    # 2. StateSelector로 상태 선택 (점수 기반)
    selection = select_state(signals, top_k=5)
    state_id = selection["chosen_state"]
    
    print(f"\n🔄 상태 선택 (점수 기반):")
    print(f"  → {state_id}")
    print(f"  후보:")
    for c in selection["candidates"][:3]:
        flag = "✓" if c["passed_entry"] else "✗"
        print(f"    [{flag}] {c['state']}: {c['score']:.4f}")
    
    if selection.get("rules_fired"):
        print(f"  규칙:")
        for r in selection["rules_fired"][:5]:
            print(f"    - {r}")
    
    # 3. VerdictEngine으로 판정
    top_score = selection["candidates"][0]["score"] if selection["candidates"] else 0.5
    verdict_result = decide_verdict(
        chosen_state=state_id,
        state_score=top_score,
        signals=signals,
        evidence_count=signals.get("evidence_count"),
        evidence_quality=signals.get("evidence_quality")
    )
    
    print(f"\n⚖️ Verdict Engine:")
    print(f"  verdict: {verdict_result.verdict}")
    print(f"  score: {verdict_result.score:.4f}")
    print(f"  thresholds: commit={verdict_result.thresholds['commit']}, defer={verdict_result.thresholds['defer']}")
    print(f"  reasons:")
    for r in verdict_result.reasons:
        print(f"    - {r}")
    
    # 4. 프로파일 로드
    profile = load_profile(state_id)
    print(f"\n📦 프로파일:")
    print(f"  temperature: {profile.get('sampling', {}).get('temperature')}")
    print(f"  output: {profile.get('output', {}).get('type')}")
    print(f"  tools: {profile.get('tools', {}).get('allow', [])}")
    
    # 5. CallSpec 생성
    runtime = {
        "state": state_id,
        "style": profile.get("notes", {}).get("inferred", {}).get("style"),
        "evidence": profile.get("notes", {}).get("inferred", {}).get("evidence"),
        "user_input": args.text,
    }
    
    adapter = OllamaAdapter(model="qwen2.5:7b")
    spec = adapter.compile(profile, runtime)
    
    print(f"\n📋 CallSpec:")
    print(f"  model: {spec.model}")
    print(f"  temperature: {spec.sampling.temperature}")
    print(f"  output_type: {spec.output.type}")
    
    # 6. Audit Trail 로깅
    if not args.no_log:
        log_audit(
            request_id=request_id,
            user_input=args.text,
            state_selection=selection,
            profile=profile,
            adapter_name="ollama",
            model=spec.model,
            call_spec=spec,
            verdict=verdict_result.to_dict()
        )
        print(f"\n📝 Audit Trail 기록됨")


def cmd_select(args):
    """StateSelector로 상태 선택만"""
    signals = extract_signals(args.text)
    
    if args.risk_score is not None:
        signals["risk_score"] = args.risk_score
    
    print(f"\n📡 신호: {json.dumps(signals, ensure_ascii=False)}")
    
    selection = select_state(signals, top_k=args.top_k)
    
    print(f"\n🔄 선택 결과:")
    print(f"  chosen: {selection['chosen_state']}")
    print(f"\n📊 후보:")
    for c in selection["candidates"]:
        flag = "✓" if c["passed_entry"] else "✗"
        print(f"  [{flag}] {c['state']}: {c['score']:.4f}")
    
    print(f"\n📝 규칙:")
    for r in selection.get("rules_fired", []):
        print(f"  - {r}")
    
    print(f"\n📈 메타:")
    print(f"  passed_entry: {selection['meta']['passed_entry_count']}/{selection['meta']['total_states']}")
    print(f"  fallback: {selection['meta']['fallback_used']}")


def cmd_verdict(args):
    """VerdictEngine으로 판정만"""
    signals = {
        "risk_score": args.risk_score or 0.5,
        "evidence_count": args.evidence_count,
        "evidence_quality": args.evidence_quality,
        "evidence_needed": args.evidence_needed
    }
    
    verdict = decide_verdict(
        chosen_state=args.state,
        state_score=args.score,
        signals=signals,
        evidence_count=args.evidence_count,
        evidence_quality=args.evidence_quality
    )
    
    print(f"\n⚖️ Verdict:")
    print(f"  state: {args.state}")
    print(f"  input_score: {args.score}")
    print(f"\n📊 결과:")
    print(f"  verdict: {verdict.verdict}")
    print(f"  final_score: {verdict.score:.4f}")
    print(f"  thresholds: {verdict.thresholds}")
    print(f"\n📝 reasons:")
    for r in verdict.reasons:
        print(f"  - {r}")


def cmd_compile(args):
    """CallSpec 생성"""
    state = get_state(args.state_id)
    if not state:
        print(f"❌ 상태 없음: {args.state_id}")
        return
    
    profile = load_profile(args.state_id)
    
    runtime = {
        "state": args.state_id,
        "style": state.get("style"),
        "evidence": state.get("evidence"),
        "user_input": args.text,
    }
    
    adapter_map = {
        "ollama": OllamaAdapter,
        "claude": ClaudeAdapter,
        "gpt": GPTAdapter,
    }
    AdapterClass = adapter_map.get(args.adapter, OllamaAdapter)
    adapter = AdapterClass(model=args.model)
    
    spec = adapter.compile(profile, runtime)
    
    print(f"\n📋 CallSpec ({args.adapter}):\n")
    print(json.dumps(spec.to_dict(), indent=2, ensure_ascii=False))


def cmd_audit(args):
    """Audit Trail 조회"""
    logger = get_logger()
    
    if args.last:
        records = logger.read_last(args.last)
        print(f"\n📜 최근 {len(records)}개 Audit 로그:\n")
    else:
        records = logger.read_all()
        print(f"\n📜 전체 {len(records)}개 Audit 로그:\n")
    
    for i, rec in enumerate(records, 1):
        print(f"[{i}] {rec.get('ts', 'N/A')}")
        print(f"    ID: {rec.get('request_id', 'N/A')}")
        print(f"    입력: {rec.get('user_input_preview', 'N/A')}")
        
        ss = rec.get('state_selection', {})
        print(f"    상태: {ss.get('chosen_state', 'N/A')}")
        
        if ss.get('candidates'):
            top = ss['candidates'][0]
            print(f"    점수: {top.get('score', 'N/A')}")
        
        verdict = rec.get('verdict', {})
        if verdict:
            print(f"    판정: {verdict.get('verdict', 'N/A')} (score={verdict.get('score', 'N/A')})")
        
        print()


def cmd_label(args):
    """Audit 로그에 레이블 추가 (튜닝용)"""
    logger = get_logger()
    records = logger.read_all()
    
    if not records:
        print("❌ 로그 없음")
        return
    
    # 마지막 레코드에 레이블 추가
    target = records[-1]
    if args.id:
        for r in records:
            if r.get("request_id") == args.id:
                target = r
                break
    
    target["outcome"] = {"label": args.label}
    
    # 전체 다시 쓰기
    log_path = logger.path
    with log_path.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    
    print(f"✅ 레이블 추가: {target.get('request_id')} → {args.label}")


def main():
    parser = argparse.ArgumentParser(
        description="가변 파라미터 CLI v2",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="command", help="명령")
    
    # list
    p = subparsers.add_parser("list", help="상태 목록")
    p.set_defaults(func=cmd_list)
    
    # show
    p = subparsers.add_parser("show", help="상태 상세")
    p.add_argument("state_id", help="상태 ID")
    p.set_defaults(func=cmd_show)
    
    # profile
    p = subparsers.add_parser("profile", help="프로파일 상세")
    p.add_argument("state_id", help="상태 ID")
    p.set_defaults(func=cmd_profile)
    
    # test (full pipeline)
    p = subparsers.add_parser("test", help="전체 파이프라인 테스트")
    p.add_argument("text", help="테스트할 텍스트")
    p.add_argument("--risk-score", type=float, help="위험 점수 (0.0~1.0)")
    p.add_argument("--evidence-count", type=int, help="근거 수")
    p.add_argument("--evidence-quality", type=float, help="근거 품질 (0.0~1.0)")
    p.add_argument("-v", "--verbose", action="store_true", help="상세 출력")
    p.add_argument("--no-log", action="store_true", help="Audit 로깅 안 함")
    p.set_defaults(func=cmd_test)
    
    # select (state selection only)
    p = subparsers.add_parser("select", help="상태 선택만 (StateSelector)")
    p.add_argument("text", help="입력 텍스트")
    p.add_argument("--risk-score", type=float, help="위험 점수")
    p.add_argument("--top-k", type=int, default=5, help="상위 K개 후보")
    p.set_defaults(func=cmd_select)
    
    # verdict (verdict engine only)
    p = subparsers.add_parser("verdict", help="판정만 (VerdictEngine)")
    p.add_argument("state", help="상태 ID")
    p.add_argument("score", type=float, help="상태 점수 (0.0~1.0)")
    p.add_argument("--risk-score", type=float, help="위험 점수")
    p.add_argument("--evidence-count", type=int, help="근거 수")
    p.add_argument("--evidence-quality", type=float, help="근거 품질")
    p.add_argument("--evidence-needed", action="store_true", help="근거 필요")
    p.set_defaults(func=cmd_verdict)
    
    # compile
    p = subparsers.add_parser("compile", help="CallSpec 생성")
    p.add_argument("state_id", help="상태 ID")
    p.add_argument("text", help="입력 텍스트")
    p.add_argument("--adapter", choices=["ollama", "claude", "gpt"], default="ollama")
    p.add_argument("--model", default="qwen2.5:7b")
    p.set_defaults(func=cmd_compile)
    
    # audit
    p = subparsers.add_parser("audit", help="Audit Trail 조회")
    p.add_argument("--last", type=int, help="최근 N개만")
    p.set_defaults(func=cmd_audit)
    
    # label (for tuning)
    p = subparsers.add_parser("label", help="Audit 로그에 레이블 추가")
    p.add_argument("label", choices=["good", "bad_overdefer", "bad_overcommit", "bad_reject"])
    p.add_argument("--id", help="대상 request_id (없으면 마지막)")
    p.set_defaults(func=cmd_label)
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return
    
    args.func(args)


if __name__ == "__main__":
    main()
