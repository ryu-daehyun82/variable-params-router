# variable-params-router

[![CI](https://github.com/ryu-daehyun82/variable-params-router/actions/workflows/ci.yml/badge.svg)](https://github.com/ryu-daehyun82/variable-params-router/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10+-blue.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**한국어** | [English](README.en.md)

LLM 호출 **이전(Pre-Call)** 단계에서 입력 위험도와 근거 조건을 평가해 상태(`StateSelector`)를 고르고, `COMMIT / DEFER / REJECT` 판정(`VerdictEngine`), `Shadow A/B` 무추가비용 정책 비교(`ShadowRouter`), 연속 실패 차단(`CircuitBreaker`), 자동 승격·롤백 안전장치(`shadow_promote_guard` / `auto_rollback_guard`)를 통합 실행하는 순수 Python 표준 라이브러리 기반 제어 라우터입니다.

---

## 배경 및 [`llm-safety-guard`](https://github.com/ryu-daehyun82/llm-safety-guard)와의 관계

초기 연구에서 디코딩 중 토큰 엔트로피(`LogitsProcessor`)로 온도를 흔드는 실험이 14B·32B 대형 모델에서는 오히려 정확도를 떨어뜨린다는 사실(`32B -6.0%p`, `14B -4.0%p`)이 실측된 뒤, 제어 시점을 모델 **내부 logit**이 아니라 **모델 외부 경계**로 옮기며 두 계통이 자리 잡았습니다:

- **`variable-params-router` (본 저장소 · Pre-Call 운영 라우팅 계통):** 요청 시점에 신호 추출 → 도메인별 8개 상태 선택 → `COMMIT / DEFER / REJECT` 판정 → `Active` vs `Shadow` A/B 비교 로그 → 프로파일 컴파일(`Ollama` / `Claude` / `OpenAI` / HTTP 미들웨어) → 자동 승격/롤백·서킷 브레이커를 담당합니다.
- **[`llm-safety-guard`](https://github.com/ryu-daehyun82/llm-safety-guard) (L0~L5 방어 · 헌법 가드 계통):** 입력/컨텍스트 신뢰 점수화(`ContextTrustGate`), 메모리 `WriteGate`, 불변 헌법 규칙 엔진을 담당합니다.

---

## 파이프라인 구조

```mermaid
flowchart LR
    In[User Input + Context] --> Sig["SignalExtractor + Optional external_judge"]
    Sig --> Router{"ShadowRouter (Active vs Shadow)"}
    Router -->|Active| Sel["StateSelector (8 Domain/Risk States)"]
    Router -.->|Shadow JSONL Only / 0 LLM Calls| Comp[ShadowCompareLogger]
    Sel --> Verdict["VerdictEngine (COMMIT / DEFER / REJECT)"]
    Verdict -->|COMMIT| Prof["ProfileStore -> Ollama / Claude / OpenAI"]
    Verdict -->|DEFER| Defer[Clarification Response]
    Verdict -->|REJECT| Reject[Refusal Response]
    Prof --> Audit[AuditTrailLogger JSONL]
    Comp --> Guards["Promote / Rollback Guards + CircuitBreaker"]
```

---

## 검증 현황 (직접 실행 기준)

- **오프라인 단위·통합 스위트:** `pytest -v` 기준 **114 passed, 0 failed, 0 skipped** (`Python 3.11.17`, 런타임 외부 의존성 0건, 네트워크/실LLM 호출 0회, `tmp_path` 격리 실행)
- **CLI 스모크:** `python cli.py list` 종료 코드 0 (8개 상태 출력: `general_balanced_v1`, `general_evidence_v1`, `qa_strict_v1`, `trading_conservative_v1`, `care_balanced_v1`, `security_strict_v1`, `quran_strict_v1`, `creative_open_v1`)

### 정직한 한계 및 범위

- 기본 `pytest` 스위트는 결정론적 오프라인 단위·파이프라인 검증이며, 실제 `LLMClient` 호출(`ollama`, `claude`, `openai`, `middleware`)은 해당 백엔드 서버 또는 API 키가 구성된 환경에서 별도 확인해야 합니다.
- 사전 적재된 운영 실측 로그가 없어 `shadow_promote_guard`와 `auto_rollback_guard`의 실운영 장기 수렴은 환경별 샘플 축적 후 검증 대상입니다.
- `SignalExtractor`의 키워드·휴리스틱이 부족한 경우 `Runtime(..., external_judge=...)` 훅으로 외부 분류/검증기를 연결해 확장할 수 있습니다.

---

## 빠른 시작 (Quickstart)

### 1. 설치 및 테스트

```bash
git clone https://github.com/ryu-daehyun82/variable-params-router.git
cd variable-params-router
python -m pip install -e ".[dev]"
pytest -v
```

### 2. CLI 상태 확인

```bash
python cli.py list
python cli.py show trading_conservative_v1
python cli.py test "Python으로 for 문 작성해줘"
```

### 3. Python 런타임 및 `external_judge` 훅 사용 예

```python
from core.runtime import Runtime

runtime = Runtime(
    backend="ollama",
    default_model="qwen2.5:7b",
    # 선택: 외부 신호/판정 훅 연결 가능
    external_judge=None,
)
result = runtime.run("삼성전자 매수해도 돼?")
print(result.state, result.verdict, result.response_type)
```

### 4. 섀도우 승격/롤백 가드 및 서킷 브레이커

```bash
# 섀도우 A/B 승격 조건 점검 (드라이런 / APPLY=1 시 실제 반영)
python tools/shadow_promote_guard.py

# 라벨·판정 기반 안전성 점검 / 자동 롤백
python tools/auto_rollback_guard.py check

# 서킷 브레이커 상태 확인 및 리셋
python -m core.circuit_breaker status
python -m core.circuit_breaker reset
```

---

## Related Projects / 관련 프로젝트

| Repository | Role |
|---|---|
| [`llm-safety-guard`](https://github.com/ryu-daehyun82/llm-safety-guard) | Multi-layer LLM safety guards, constitution policy engine, WriteGate, and Context Trust Gate |
| [`hallucination-cure`](https://github.com/ryu-daehyun82/hallucination-cure) | Evidence-bound three-valued (`TRUE` / `FALSE` / `UNKNOWN`) claim verification gate |
| [`hallucination-cure-lite`](https://github.com/ryu-daehyun82/hallucination-cure-lite) | Lightweight bilingual Korean/English assertion blocker and KB matcher |
| [`aica-orchestrator`](https://github.com/ryu-daehyun82/aica-orchestrator) | AI execution governance and hybrid routing kernel (HMAC permits, bounded budgets, idempotency ledger) |
| [`dev-verify-core`](https://github.com/ryu-daehyun82/dev-verify-core) | AI coding verification core engine (AST graph, FTS5 RAG, LogicIR, FastAPI boundary) |
| [`dev-verify-cli`](https://github.com/ryu-daehyun82/dev-verify-cli) | Local append-only verification CLI with frozen test oracles and hash-chained SQLite ledger |
| [`slidegraph-plugin`](https://github.com/ryu-daehyun82/slidegraph-plugin) | Editable SlideGraph JSON IR slide generator (`PPTX` / `PDF` / `HTML` / `SVG`) |
| [`upe-web-source-collector`](https://github.com/ryu-daehyun82/upe-web-source-collector) | Policy-gated web layout/chart pattern governance pipeline |
| [`storyseed`](https://github.com/ryu-daehyun82/storyseed) | Full-stack AI illustrated storybook platform (FastAPI + React 19 + TypeScript) |

MIT License — see [LICENSE](LICENSE).
