# variable-params-router

[![CI](https://github.com/ryu-daehyun82/variable-params-router/actions/workflows/ci.yml/badge.svg)](https://github.com/ryu-daehyun82/variable-params-router/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10+-blue.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[한국어](README.md) | **English**

A pure Python standard-library **pre-call LLM control router** that evaluates request risk and evidence requirements before calling a model: selecting from 8 domain/risk states (`StateSelector`), gating execution via `COMMIT / DEFER / REJECT` (`VerdictEngine`), comparing candidate policy configs with zero extra LLM calls (`ShadowRouter`), tripping on consecutive failures (`CircuitBreaker`), and guarding policy promotions/rollbacks (`shadow_promote_guard` / `auto_rollback_guard`).

---

## Background & Relation to [`llm-safety-guard`](https://github.com/ryu-daehyun82/llm-safety-guard)

Earlier decoding experiments showed that token-level entropy temperature scaling (`LogitsProcessor`) degraded accuracy on larger 14B/32B models (`32B: -6.0%p`, `14B: -4.0%p`). Moving control outside the token sampling loop led to two complementary tracks:

- **`variable-params-router` (this repo — Pre-Call Routing & Operations):** extracts signals before inference, selects among 8 configured states, decides `COMMIT / DEFER / REJECT`, logs shadow policy comparisons without extra model calls, compiles provider specs (`Ollama`, `Claude`, `OpenAI`, or custom HTTP middleware), and manages circuit breaking & rollback.
- **[`llm-safety-guard`](https://github.com/ryu-daehyun82/llm-safety-guard) (L0–L5 Guards & Constitution):** scores input/context trust (`ContextTrustGate`), enforces memory write gates (`WriteGate`), and runs immutable constitutional policy checks.

---

## Architecture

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

## Verification & Scope

- **Offline Unit & Integration Suite:** `pytest -v` passes **114 passed, 0 failed, 0 skipped** on `Python 3.11.17` with zero external runtime dependencies, zero network/LLM calls, and full `tmp_path` isolation.
- **CLI Smoke Test:** `python cli.py list` exits 0 and lists all 8 configured states (`general_balanced_v1`, `general_evidence_v1`, `qa_strict_v1`, `trading_conservative_v1`, `care_balanced_v1`, `security_strict_v1`, `quran_strict_v1`, `creative_open_v1`).

### Explicit Limitations

- The test suite verifies deterministic offline routing, verdicts, shadow logging, circuit breaking, guards, and CLI execution using injected mock clients rather than live `Ollama`, `Claude`, or `OpenAI` inference.
- Live backend calls require an active local Ollama server, custom HTTP middleware endpoint, or valid provider API keys.
- Production promotion/rollback convergence requires collecting live labeled outcome logs in your deployment environment.

---

## Quickstart

```bash
git clone https://github.com/ryu-daehyun82/variable-params-router.git
cd variable-params-router
python -m pip install -e ".[dev]"
pytest -v
```

### CLI Inspection

```bash
python cli.py list
python cli.py show trading_conservative_v1
python cli.py test "Write a Python for loop"
```

### Python Runtime & `external_judge` Hook

```python
from core.runtime import Runtime

runtime = Runtime(
    backend="ollama",
    default_model="qwen2.5:7b",
    external_judge=None,  # optional hook: (user_input, context) -> {"signals": ..., "verdict": ...}
)
result = runtime.run("Should I buy this stock right now?")
print(result.state, result.verdict, result.response_type)
```

---

## Related Projects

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
