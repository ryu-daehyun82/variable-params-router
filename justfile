# Variable Params - Guard Commands (justfile)
#
# 설치: brew install just (macOS) / cargo install just (Linux)
#
# Usage:
#   just              # 명령 목록
#   just health       # 헬스 체크
#   just guard-dry    # 전체 가드 드라이런
#   just guard-apply  # 전체 가드 승격 포함

set shell := ["bash", "-cu"]

PY := "python3"

# 섀도우 파라미터
WINDOW := "500"
MIN_SAMPLES := "200"

# 롤백 파라미터
ROLL_WINDOW := "200"
MIN_LABELLED := "50"

# 파일 경로
LOG := "logs/audit_trail.labeled.jsonl"
BASE := "config/states.standard.json"
TUNED := "config/states.standard.tuned.json"
SHADOW_LOG := "logs/shadow_compare.jsonl"

# 기본: 명령 목록
default:
    @just --list

# 헬스 체크
health:
    {{PY}} tools/health_ping.py

# 승격 드라이런
promote-dry:
    WINDOW={{WINDOW}} MIN_SAMPLES={{MIN_SAMPLES}} APPLY=0 {{PY}} tools/shadow_promote_guard.py

# 승격 실행
promote-apply:
    WINDOW={{WINDOW}} MIN_SAMPLES={{MIN_SAMPLES}} APPLY=1 {{PY}} tools/shadow_promote_guard.py

# 롤백 체크
rollback:
    WINDOW={{ROLL_WINDOW}} MIN_LABELLED={{MIN_LABELLED}} {{PY}} tools/auto_rollback_guard.py auto

# 상태 점검
check:
    {{PY}} tools/auto_rollback_guard.py check

# 섀도우 리포트
shadow-report:
    LOG={{SHADOW_LOG}} WINDOW={{WINDOW}} {{PY}} tools/shadow_compare_report.py

# 리플레이 리포트
replay-report:
    LOG={{LOG}} BASE={{BASE}} TUNED={{TUNED}} {{PY}} tools/replay_compare_report.py

# State 전이 매트릭스
state-matrix:
    LOG={{LOG}} BASE={{BASE}} TUNED={{TUNED}} {{PY}} tools/replay_state_transition_matrix.py

# 자동 튜닝
tune:
    {{PY}} tools/tune_state_weights.py

# 인터랙티브 레이블링
label:
    {{PY}} tools/label_outcomes_cli.py

# 전체 가드 (드라이런)
guard-dry: health
    APPLY=0 {{PY}} tools/guard_all.py

# 전체 가드 (승격 포함)
guard-apply: health
    APPLY=1 {{PY}} tools/guard_all.py

# Circuit Breaker 상태
breaker-status:
    {{PY}} -m core.circuit_breaker status

# Circuit Breaker 리셋
breaker-reset:
    {{PY}} -m core.circuit_breaker reset

# 웹훅 테스트 (Discord/Slack)
webhook-test:
    {{PY}} -c "from core.notify_webhook import notify_success; notify_success('테스트', '웹훅 테스트 메시지')"
