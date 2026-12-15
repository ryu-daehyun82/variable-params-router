# Variable Params - Guard Commands
# 
# Usage:
#   make health           # 헬스 체크
#   make promote-dry      # 승격 드라이런
#   make promote-apply    # 승격 실행
#   make rollback         # 롤백 체크
#   make shadow-report    # 섀도우 리포트
#   make replay-report    # 리플레이 리포트
#   make state-matrix     # State 전이 매트릭스
#   make tune             # 자동 튜닝
#   make label            # 인터랙티브 레이블링
#   make guard-dry        # 전체 가드 (드라이런)
#   make guard-apply      # 전체 가드 (승격 포함)
#   make breaker-status   # Circuit Breaker 상태
#   make breaker-reset    # Circuit Breaker 리셋

PY ?= python3

# 섀도우 파라미터
WINDOW ?= 500
MIN_SAMPLES ?= 200

# 롤백 파라미터
ROLL_WINDOW ?= 200
MIN_LABELLED ?= 50

# 파일 경로
LOG ?= logs/audit_trail.labeled.jsonl
BASE ?= config/states.standard.json
TUNED ?= config/states.standard.tuned.json
SHADOW_LOG ?= logs/shadow_compare.jsonl

.PHONY: help health promote-dry promote-apply rollback shadow-report \
        replay-report state-matrix tune label guard-dry guard-apply \
        breaker-status breaker-reset check

help:
	@echo "Variable Params Guard Commands"
	@echo ""
	@echo "Single Commands:"
	@echo "  make health         - 헬스 체크"
	@echo "  make promote-dry    - 승격 드라이런"
	@echo "  make promote-apply  - 승격 실행"
	@echo "  make rollback       - 롤백 체크"
	@echo "  make shadow-report  - 섀도우 리포트"
	@echo "  make tune           - 자동 튜닝"
	@echo "  make label          - 레이블링"
	@echo ""
	@echo "Combined:"
	@echo "  make guard-dry      - 전체 가드 (드라이런)"
	@echo "  make guard-apply    - 전체 가드 (승격 포함)"
	@echo ""
	@echo "Circuit Breaker:"
	@echo "  make breaker-status - 상태 확인"
	@echo "  make breaker-reset  - 리셋"

health:
	@$(PY) tools/health_ping.py

promote-dry:
	@WINDOW=$(WINDOW) MIN_SAMPLES=$(MIN_SAMPLES) APPLY=0 $(PY) tools/shadow_promote_guard.py

promote-apply:
	@WINDOW=$(WINDOW) MIN_SAMPLES=$(MIN_SAMPLES) APPLY=1 $(PY) tools/shadow_promote_guard.py

rollback:
	@WINDOW=$(ROLL_WINDOW) MIN_LABELLED=$(MIN_LABELLED) $(PY) tools/auto_rollback_guard.py auto

check:
	@$(PY) tools/auto_rollback_guard.py check

shadow-report:
	@LOG=$(SHADOW_LOG) WINDOW=$(WINDOW) $(PY) tools/shadow_compare_report.py

replay-report:
	@LOG=$(LOG) BASE=$(BASE) TUNED=$(TUNED) $(PY) tools/replay_compare_report.py

state-matrix:
	@LOG=$(LOG) BASE=$(BASE) TUNED=$(TUNED) $(PY) tools/replay_state_transition_matrix.py

tune:
	@$(PY) tools/tune_state_weights.py

label:
	@$(PY) tools/label_outcomes_cli.py

guard-dry:
	@APPLY=0 $(PY) tools/guard_all.py

guard-apply:
	@APPLY=1 $(PY) tools/guard_all.py

breaker-status:
	@$(PY) -m core.circuit_breaker status

breaker-reset:
	@$(PY) -m core.circuit_breaker reset
