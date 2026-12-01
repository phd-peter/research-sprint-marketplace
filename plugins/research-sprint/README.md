# research-sprint

TokenWave [REE](https://github.com/TokenWave-AI/REE)의 자율 연구 프로토콜을 macOS/Linux 로컬 워크스페이스에 경량 이식한 플러그인입니다. Docker/Harbor 없이 표준 Python 라이브러리와 `openssl`, `claude` 또는 `codex` CLI만으로 실행됩니다.

## 핵심 기능

- **표준 스프린트 워크스페이스(`init`)**: `spec/TASK.md`, `spec/sprint.json`, `data/dev/`, `methods/starter/`, `methods/main/`, `methods/versions/`, `methods/experiment_log.md`, `runs/`, `sealed_staging/` 스캐폴딩.
- **암호화 봉인 채점(`seal`)**: `sealed_staging/`에서 Starter(및 선택 Expert) 기준선을 사전 실측한 뒤, 봉인 데이터와 `grade.py`를 워크스페이스 외부(`~/.local/share/research-sprint/sealed/<sprint_id>/`)에 AES-256-CBC(PBKDF2, `0600`)로 암호화 보관하고 `sealed_staging/`을 제거합니다.
- **자율 실험 루프 & 중간 체크포인트(`run`)**: `prompts/ree-loop.md` 템플릿과 REE 장시간 재시도 설정(`API_TIMEOUT_MS=900000`, `CLAUDE_CODE_MAX_RETRIES=60`, `CLAUDE_CODE_RETRY_WATCHDOG=1`), 웹검색 차단(`WebSearch`/`WebFetch` 비활성)으로 `claude` 또는 `codex` CLI를 실행합니다. 지정 분마다 `methods/main/`을 자동 스냅샷해 종료 후 최종본·체크포인트·버전 스냅샷을 일괄 봉인 채점합니다.
- **REE 0–100 정규화 리포트(`grade`, `summarize`)**: Starter(0)와 이론 상한(100) 사이 정규화 점수와 `morning_report.md`, `score_details.json`을 생성합니다.

## 빠른 시작

```zsh
# 1. 스프린트 초기화
plugins/research-sprint/scripts/research-sprint.sh init \
  --target /path/to/my-sprint --task-name my-task --time-minutes 30 --agent claude

# 2. spec/TASK.md, data/dev/, methods/starter/, sealed_staging/grade.py 채운 뒤 봉인
plugins/research-sprint/scripts/research-sprint.sh seal --sprint /path/to/my-sprint

# 3. 명령 미리보기 (dry-run)
plugins/research-sprint/scripts/research-sprint.sh run \
  --sprint /path/to/my-sprint --agent claude --minutes 30 --dry-run

# 4. 자율 실행 + 종료 후 자동 봉인 채점
plugins/research-sprint/scripts/research-sprint.sh run \
  --sprint /path/to/my-sprint --agent claude --minutes 30 --checkpoints 10,20,30

# 5. 실행 간 비교 요약
plugins/research-sprint/scripts/research-sprint.sh summarize --sprint /path/to/my-sprint
```

## `project-workflow-template` 프로젝트와의 결합

정식 업무 프로젝트 내부에서는 `SOT/`, `02_SOURCE/`, `04_OUTPUT/`을 건드리지 않고 반드시 `03_WORK/WNN_yyyy-mm-dd_topic/sprint/` 하위에 초기화합니다. 스프린트 종료 후 채택된 `methods/versions/vNNN` 스냅샷만 사람 승인 후 승격합니다.
