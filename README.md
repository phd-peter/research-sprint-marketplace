# Research Sprint Marketplace

연구자·개발자를 위한 **REE(Scientific Research Entrance Exam) 스타일 자율 연구 루프** Codex 플러그인 마켓플레이스입니다.

업무·팀 협업용 폴더 워크플로우인 [`project-workflow-marketplace`](https://github.com/phd-peter/project-workflow-marketplace)와 분리해 독립 운영하며, 원할 경우 업무 프로젝트의 `03_WORK/WNN_yyyy-mm-dd_topic/sprint/` 하위에서도 안전하게 결합해 사용할 수 있습니다.

## 제공 플러그인

- **`research-sprint` (`v0.1.0`)**:
  - Docker/Harbor 없이 macOS/Linux 로컬에서 표준 Python 라이브러리 + `openssl` + `claude` 또는 `codex` CLI만으로 동작
  - `init` · `seal`(AES-256-CBC 워크스페이스 외부 봉인 + Starter 사전 실측) · `run`(시간 제한 자율 실험 루프 + 중간 체크포인트 자동 스냅샷 + REE 장시간 재시도 설정) · `grade`(0–100 REE 정규화 점수 + `morning_report.md`) · `summarize`
  - 상세 사용법: [`plugins/research-sprint/README.md`](plugins/research-sprint/README.md)

## 설치 (Codex CLI)

로컬 경로에서 바로 테스트 설치:

```zsh
cd /Volumes/Memories1/Dev/research-sprint-marketplace
codex plugin marketplace add .
codex plugin add research-sprint@research-sprint-marketplace
```

GitHub에 공개 저장소(`phd-peter/research-sprint-marketplace`)를 올린 뒤 설치:

```zsh
codex plugin marketplace add phd-peter/research-sprint-marketplace
codex plugin add research-sprint@research-sprint-marketplace
```

설치 후 새 Codex 세션을 열면 스킬(`$init-research-sprint`, `$seal-and-run-sprint`, `$review-sprint-results`)이 로드됩니다.

## 저장소 구조

```text
.agents/plugins/marketplace.json
plugins/research-sprint/
  .codex-plugin/plugin.json
  README.md
  prompts/ree-loop.md
  skills/
    init-research-sprint/SKILL.md
    seal-and-run-sprint/SKILL.md
    review-sprint-results/SKILL.md
  scripts/
    ree_runner.py
    research-sprint.sh
tests/
  test_research_sprint.py
```

## 테스트

```zsh
python3 -m unittest discover -s tests -v
```
