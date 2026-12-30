# 19단계 단일 Agent 작업 관리 설계

2026-12-30 · 초기 설계 기준은 18단계와 SQLite 014다. 현재 구현은 ra_free/agent/manager.py에서 시작하며 PostgreSQL public과 SQLite 015를 지원한다. 아래 설계와 구현 범위는 README의 실행 안내를 함께 참고한다.

**결정** 19단계는 기존 채팅 엔진 위에서 한 작업의 다음 단계를 선택하고 기록하는 Python 모듈로 만든다. 모델은 계획과 수정안을 제안한다. 승인 유효성, 실행 가능 여부, 검증 결과와 종료는 Python이 판정한다. 첫 범위는 로컬 Ollama, 등록한 프로젝트 하나, 기존 파일 한 개의 한 구간, 검증 명령 한 종류다. 일반 채팅과 기존 명령은 유지한다.

## 1. 문서에서 확인한 것과 현재 코드

로컬 `claude-code-docs-main`의 Markdown 49개를 대상으로 관련 항목을 검색하고 해당 장을 대조했다. 한·영 가이드와 WIKIDOCS 분석서가 포함돼 있고 TypeScript 원본은 없다. 아래는 이 자료의 설명과 현재 작업 트리의 비교다. 실제 제품의 최신 구현이나 내부 DB 구조를 검증한 자료로 사용할 수 없다. 참고 폴더는 Git 추적 대상이 아니므로 다른 PC에서는 같은 경로에 폴더를 두어야 원문 링크가 열린다.

| 주제와 로컬 근거 | RA-Free에서 확인한 동작 | 19단계 결정 |
|---|---|---|
| [04 작동 원리](../claude-code-docs-main/04_작동원리.md#L7) · 결과를 관찰한 뒤 도구를 다시 선택 | [stream_chat](../ra_free/engine.py#L128) 안의 generate가 모델 호출과 도구 결과 전달을 반복한다. 한 답변은 최대 4라운드이며 마지막에는 도구를 제공하지 않는다. [Runner](../ra_free/tools/runner.py#L19)는 최대 6회와 개별 10초를 제한한다. | 기존 반복은 유지한다. 작업 전체의 단계와 누적 한도를 밖에서 관리한다. |
| [06 권한](../claude-code-docs-main/06_권한시스템.md#L15) · [18 계획 모드](../claude-code-docs-main/18_슬래시커맨드.md#L98) | 읽기 권한과 편집·명령 승인이 분리되어 있다. 계획만 수립하고 대기하는 모드는 없다. | 계획 단계에는 조회 도구만 제공한다. 계획 수락, 실제 저장, 명령 실행을 각각 구분한다. |
| [07 작업 목록](../claude-code-docs-main/07_도구목록.md#L57) · [04 대화 재개](../claude-code-docs-main/04_작동원리.md#L61) | [GenerationRun](../ra_free/database/models.py#L201)은 모델 요청 단위다. [recover](../ra_free/database/repositories/runs.py#L38)는 종료한 프로세스의 요청을 INTERRUPTED로 표시한다. | 작업 하나에 여러 요청과 승인 기록을 연결한다. 대화 복원만으로 실행을 재개하지 않는다. |
| [05 메모리](../claude-code-docs-main/05_메모리와컨텍스트.md#L7) · [08 프로젝트 지침](../claude-code-docs-main/08_CLAUDE.md설정.md) | [compose](../ra_free/core/prompt_manager.py)에서 로컬 DB 지침과 프로젝트 루트 RA.md를 읽는다. [build](../ra_free/core/context_manager.py#L46)는 검색, 기억, 이력, 요약을 조합한다. task 인수는 문자열 지침이다. | 승인된 범위와 단계는 DB에서 재구성한다. 요약문이나 RA.md가 권한을 부여할 수 없다. |
| [18 대화 압축](../claude-code-docs-main/18_슬래시커맨드.md#L107) | [compressor.py](../ra_free/core/compressor.py)와 토큰 예산이 있다. 공간 부족 시 엔진이 도구 없이 응답할 수 있다. | 도구 호출 증거가 없으면 수정 완료로 처리하지 않는다. 필요한 범위만 다시 읽는다. |
| [20 SDK의 rewind_files](../claude-code-docs-main/20_SDK개요.md#L166) | [restore_data](../ra_free/tools/edits.py#L153)는 변경안 번호로 파일 한 개를 검증·복원한다. 대화 전체를 되감는 기능은 없다. | 작업 기록에 preview_id를 연결하고 복원은 별도 승인한다. 테스트가 만든 파일과 외부 효과는 자동 복구하지 않는다. |
| [07 셸 도구](../claude-code-docs-main/07_도구목록.md#L19) | [suggest](../ra_free/tools/commands.py#L82)는 명령을 제안한다. 실행은 [confirm](../ra_free/tools/commands.py#L210)에서 EXE의 별도 승인을 받아야 한다. | 고정 명령 5종을 재사용한다. 모델이 작성한 자유 형식 셸 문자열은 받지 않는다. |
| [12 훅](../claude-code-docs-main/12_훅.md) · [13 MCP](../claude-code-docs-main/13_MCP서버.md#L108) · [15 스킬](../claude-code-docs-main/15_스킬.md) | 등록된 Python 도구와 내부 이벤트가 있다. 사용자 훅, MCP 서버 연결, 스킬 발견은 별도 기능이다. | 21단계로 유지한다. 19단계에서는 상태 이벤트와 권한 검사 지점만 정한다. |
| [14 멀티에이전트](../claude-code-docs-main/14_멀티에이전트.md#L7) | 역할별 독립 실행과 컨텍스트 격리는 없다. | 22단계로 유지한다. 먼저 단일 작업의 성공률과 소요시간을 측정한다. |

## 2. 한 요청의 실행 예

사용자가 “sample.txt의 2번째 줄만 count = 732로 바꾸고 unittest로 검증해줘”라고 입력한 경우다. 다음 명령과 상태명은 구현 제안이다.

```text
/agent 요청 → 작업 생성 → 읽기 전용 조사 → 계획 확인
    → 변경안 생성 → Diff 승인 대기 → 다시 읽고 저장 → 재색인
    → 테스트 승인 대기 → 실행 → 실제 결과 판정
        통과 → 변경 파일, 검증 범위, 복원 번호 보고
        실패 → 원인 분석 → 같은 범위의 새 변경안 → 다시 승인
        중지·충돌·한도 도달 → 현재 상태와 남은 일 보고
```

1. 원래 질문에서 상대 경로와 허용 구간 2~2를 한 번 확정한다. 모델이 다시 쓴 문장으로 범위를 넓히지 않는다. 경로가 모호하면 후보를 보여주고 기다린다.
2. 조사 단계에서는 find_files, read_file, search_files 중 켜진 항목만 허용한다. [Runner.refuse](../ra_free/tools/runner.py#L93)에서도 같은 제한을 검사한다. 작업 설정으로 꺼진 도구를 다시 켤 수 없다.
3. 계획은 목표, 대상 파일, 수정 범위, 완료 조건, 검증 명령으로 구성한다. 예시에서는 지정한 줄의 결과와 테스트 통과를 모두 확인한다. 계획만 요청했다면 계획을 전달하고 종료한다.
4. [preview_edit](../ra_free/tools/files.py#L166)가 2~3줄을 요청하면 거절한다. 2~2줄만 비교하고 사용자가 실제로 본 변경안을 [edit_request](../ra_free/tools/edits.py#L207)로 승인한다. 모델의 텍스트 답변은 승인 신호가 될 수 없다.
5. 저장한 파일, 적용 후 해시, 백업 번호와 색인 결과를 기록한다. 저장 후 테스트 승인이 거절되면 **저장 완료 · 검증 미실행**으로 보고한다. 저장을 반복하거나 임의로 복원하지 않는다.
6. [execute](../ra_free/tools/commands.py#L136)의 state가 passed이고 종료 코드가 0이며 검증 전후 대상 해시가 같을 때만 해당 검증을 통과로 기록한다. COMPLETED는 통신 종료 이벤트다. 문법 검사 성공으로 테스트 통과를 대신할 수 없다.
7. 첫 실행 실패 시 [diagnose](../desktop_bridge.py#L345)의 로컬 분석을 활용한다. 자동 재시도는 새 제안까지만 진행하고 변경·명령은 매번 승인받는다. 저장 후 줄 수가 달라졌거나 다른 파일이 필요하면 새 범위를 확인한다.

## 3. 구현 경계와 읽는 순서

| 순서 | 기존 진입점 | 추가할 역할 |
|---|---|---|
| 1 | [Chat.Submit과 VerifyProject](../desktop/Chat.cs#L677) | /agent, /plan, /tasks, /resume 번호를 분기하고 현재 단계, 승인 대상과 중지 버튼을 표시한다. |
| 2 | [desktop_bridge.serve_stream](../desktop_bridge.py#L376) | 작업 이벤트를 전달한다. 기존 listen과 승인 코드가 표준 입력을 동시에 읽지 않도록 입력을 한 번만 읽어 취소와 승인을 분배한다. |
| 3 | 신설 ra_free/agent/manager.py | advance(task_id, event)가 DB 상태와 이벤트를 검증해 한 단계만 진행한다. 승인 대기 중에는 트랜잭션이나 모델 연결을 열어 두지 않는다. |
| 4 | 신설 ra_free/agent/policy.py | 계획 스키마, 허용 도구, 대상 범위, 시간·횟수·비용, 상태 전이를 검증한다. |
| 5 | [engine.py](../ra_free/engine.py#L128)와 [context_manager.py](../ra_free/core/context_manager.py#L46) | 단계별로 허용된 도구와 짧은 작업 요약을 전달한다. 내부 분석 요청은 일반 대화의 기억과 이력에 중복 저장하지 않도록 분리한다. |
| 6 | 신설 ra_free/database/repositories/tasks.py | 작업 생성, 조건부 상태 변경, 시도 기록, 중단 복구를 담당한다. 파일 변경과 명령 실행은 기존 모듈에 위임한다. |

EXE가 단건 요청마다 별도 Python 프로세스를 띄우므로 메모리의 객체나 PID만으로 작업 수명을 판단할 수 없다. 현재 변경안 본문은 EXE 메모리에 있고 DB에는 해시만 남는다. 앱 재시작 후 미승인 변경안은 원본을 다시 읽어 생성하고 새 Diff를 보여준다.

## 4. SQLite와 중단 복구 설계

다음 Alembic 후보는 015다. 현재 014 DB에는 적용하지 않았다. generation_runs와 tool_calls는 그대로 유지한다.

| 테이블 제안 | 주요 열과 제약 |
|---|---|
| agent_tasks | id, project_id, session, goal, mode, provider, model, state, version, target_path, start_line, end_line, base_hash, plan_json, limits_json, active_ms, created_at, updated_at. 프로젝트별 동시 변경 작업은 1개로 제한한다. |
| agent_steps | id, task_id, sequence, attempt, kind, state, request_id, preview_id, operation_id, before_hash, after_hash, command_kind, exit_code, verification_state, error_code, started_at, finished_at. operation_id는 고유하고 task_id와 sequence 쌍도 고유하다. |

- 상태 변경은 작업 ID, 예상 상태와 version이 모두 일치할 때만 수행한다. 작업 변경과 단계 기록을 한 트랜잭션으로 묶는다. 장시간 실행은 커밋 후 시작한다.
- 각 시도는 실행 전에 고유 operation_id와 실행 의도를 기록한다. 같은 승인이나 중복 UI 이벤트가 들어와도 하나의 실행만 시작한다. 승인 토큰 원문, 교체 코드, 테스트 출력 전문은 작업 테이블에 저장하지 않는다.
- 결과 기록이 없는 편집은 [write_file](../ra_free/tools/edits.py#L85)의 교체와 SQLite 커밋 사이에서 끊겼을 수 있다. 실행 전 기록한 예상 결과 해시, 현재 파일, 백업, ToolCall을 대조한다. 결과와 기록이 모두 맞으면 검증 대기까지 복구한다. 모순되면 수동 확인을 요구한다.
- 명령 도중 중단되면 결과 미확인으로 표시하고 자동 재실행하지 않는다. 중지 시 이미 저장한 변경은 유지한다. 재시작 시 승인 토큰을 폐기하고 프로젝트 루트, 권한, 현재 모델, 파일 해시를 재확인한다.

| 상태 | 가능한 다음 상태와 조건 |
|---|---|
| PLANNING | 계획만 전달하면 DONE, 실행 요청이면 WAIT_PLAN |
| WAIT_PLAN | 계획 수락 시 PROPOSING, 거절 시 CANCELLED |
| PROPOSING | 유효한 비교 결과를 얻으면 WAIT_EDIT, 범위 불명확 시 BLOCKED |
| WAIT_EDIT | 새 승인과 원본 검증 후 APPLYING, 거절 시 중단 |
| APPLYING | 저장 후 WAIT_COMMAND, 검증 없는 요청은 결과 확인 후 DONE, 충돌 시 BLOCKED |
| WAIT_COMMAND | 승인 시 VERIFYING, 거절 시 PARTIAL |
| VERIFYING | 통과 시 DONE, 실패 시 ANALYZING, 미실행·시간 초과·출력 초과 시 PARTIAL |
| ANALYZING | 범위 내 새 제안이 가능하면 PROPOSING, 반복 실패 또는 한도 도달 시 PARTIAL |
| INTERRUPTED / BLOCKED | /resume에서 상태를 다시 대조하고 안전한 대기 단계부터 재개 |
| DONE / PARTIAL / CANCELLED / FAILED | 결과 보고로 종료한다. 저장 여부와 검증 여부를 별도 표시한다. |

## 5. Qwen3 4B용 초기 설정 제안

- 기존 모델별 Budget을 우선한다. 예를 들어 컨텍스트 4,096에 출력 1,024를 예약하면 입력은 최대 3,072토큰이다. 시스템 지침, 도구 정의, 대화 템플릿도 이 안에 들어간다. 목표와 확정 범위, 직전 결과를 우선하고 오래된 탐색 결과부터 덜어낸다.
- 한 호출에서 계획, 수정, 진단 중 한 일만 요청한다. 계획은 경로, 시작·끝 줄, 작업 설명, 검증 종류를 구조화해 Python에서 검사한다. 형식 복구는 한 번만 허용한다.
- 작업당 모델 요청 최대 8회, 실제 추론 호출 최대 16회, 도구 실행 최대 18회, 저장 최대 2회, 검증 최대 2회, 활성 시간 10분을 초기값으로 제안한다. 승인 대기 시간은 제외하되 승인 유효시간은 기존 저장 10분, 명령 5분을 지킨다. 기존 요청별 4라운드·6회 및 명령별 120초·64 KiB 한도도 유지한다.
- 같은 원본과 같은 변경안을 다시 만들거나 같은 검증 오류가 두 번 발생하면 멈춘다. 한도는 재개해도 초기화하지 않는다. 19단계 첫 버전은 로컬 전용으로 외부 지출 한도는 0이다. 외부 모델은 별도 전송 승인과 비용 예약을 작업 단위로 연결한 후 확장한다.

## 6. 구현 순서와 통과 조건

| 단계 | 구현 | 확인할 동작 |
|---|---|---|
| 19-1 | 작업 DB, 저장소, 상태 전이, 조회 | 014에서 업그레이드 후 기존 대화 보존, 중복 이벤트와 두 창의 동시 시작 차단, 다른 프로젝트의 작업 조회 차단 |
| 19-2 | 읽기 전용 계획과 범위 확정 | 파일 검색 가능, 위조된 편집·실행 요청 거절, 잘못된 계획과 애매한 경로 처리 |
| 19-3 | 작업 진행 화면과 승인 연결 | 계획 수락만으로 파일이 바뀌지 않음, 거절·취소·만료 처리, 기존 수동 명령 회귀 검사 |
| 19-4 | 실제 저장과 검증 결과 연결 | 임시 파일 한 줄 변경, 재색인, 테스트 통과, 실패·0건·시간 초과를 구분해 보고 |
| 19-5 | 실패 분석과 제한된 재시도 | 새 Diff와 새 명령 승인, 반복 실패 중지, 누적 실행 시간과 호출 상한 검증 |
| 19-6 | 중단 복구와 통합 검증 | 승인 전·파일 교체 직후·명령 도중 강제 종료 후 재개, 중복 저장·중복 명령 0건 확인 |

첫 구현은 19-1부터 시작한다. 20단계 통합 화면·독립 배포, 21단계 확장, 22단계 멀티에이전트, 23단계 안정화 순서는 [기존 개발 순서](Claude-14-4-이후-개발순서.md)와 동일하다.
