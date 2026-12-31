# RA-Free | Claude Code 인수인계 — 스트리밍 3차

> **현재 시작점** — 20-9-7 장애 진단과 복구까지 1차 구현. 20-9-4는 점검을 마쳤고 Microsoft 런타임 배포 권한과 AIPet 사용 조건 결정이 남아 있다. 다음은 20-10 Windows 배포 종합 검증이다. 순서와 남은 확인은 [개발방향.md](개발방향.md)의 20-9를 기준으로 한다. 아래 1~8장은 스트리밍 3차 당시의 기록이며 AIPet은 31~49장, 외부 AI의 미확인 항목은 21~22장을 본다.

**작성 기준 2026-12-29 · 1차 엔진과 2차 성능 관리 완료 · 3차 사용자 실행 환경 완료 · 하이브리드 RAG 10-8 완료**

스트리밍 1~3차는 모두 구현됐다. 다시 구현하지 말고 아래 내용을 유지보수와 회귀 검증 기준으로 사용한다. 남은 확인 사항은 8장에 있다. 작업 전에는 현재 파일과 이 문서가 일치하는지 확인하고 완료된 부분을 보존한다.

## 1. 사용자가 원하는 결과

Windows에서 `RA-Free.exe`를 더블클릭하면 채팅 창이 곧바로 열리고, Ollama 준비 상태가 표시되며, 답변이 생성되는 즉시 한 줄씩 또는 조각별로 보인다. 첫 답변 전에도 중지할 수 있어야 한다. 별도 PowerShell, Swagger, FastAPI 서버 실행 없이 기존처럼 사용한다. API 사용자에게는 별도 SSE 경로를 제공한다.

- 사용자 설명은 한국어로 작성하고 새 클래스·함수·메서드 위에 용도를 한 줄 한국어 주석으로 적는다.
- 기존 로컬 우선 정책을 지킨다. Ollama 실패 시 외부 API 자동 전환 금지. 실제 검증은 로컬 Qwen3로 진행한다. Coder 3B는 제외한다.
- 작업 결과는 변경 파일, 실행 방법, 검증 결과, 성능 및 한계 순으로 간결하게 보고한다. 터미널 도식은 일반 텍스트를 쓴다.
- 이번 범위는 스트리밍 사용자 환경이다. 독립 설치 패키지, React 전환, 파일 편집 도구와 Agent Loop는 이후 작업이다.

### 사용자에게 설명하는 형식

사용자가 2026-12-31에 요청한 형식이다. 검토, 계획, 비교, 결과 보고처럼 내용이 여러 갈래인 답변에 적용한다. 한두 문장으로 끝나는 질문에는 짧게 답한다.

- 첫 문장에 결론을 쓰고, 이어서 번호를 붙인 제목(`## 1. 현재 진행 상태`)으로 나눈다.
- 단계별 상태, 파일별 역할, 비교, 검사 항목은 표로 정리한다. 상태는 ✅, 보류, 일부 구현처럼 한눈에 구분되게 쓰고 필요하면 중요도 열을 둔다.
- 처리 순서, 구성 요소 관계, 폴더 구조, 예상 화면은 코드 블록 안의 텍스트 도식으로 보여 준다.
- 할 일은 짧은 글머리표로 쓰고, 중요한 항목에는 이유를 한두 문장 덧붙인다.
- 문서나 코드를 검토할 때는 파일명과 줄 번호를 적고, 실제로 수정했는지 확인만 했는지 밝힌다.
- 마지막에 추천 순서를 표로 정리하고 가장 중요한 한 가지와 그 이유를 적는다.

## 2. 환경과 시작점

| 항목 | 확인한 내용 |
|---|---|
| 작업 루트 | `R:\project\RA\RA-Free`, Windows PowerShell |
| Python | `.\.venv\Scripts\python.exe`, Python 3.12.14. 시스템 PATH에 의존하지 않는다. |
| 데스크톱 | C# WinForms, .NET Framework 4.x csc.exe, Python 자식 프로세스. EXE 단독 복사 불가 |
| AI | `ollama` / `qwen3:4b-instruct`, `127.0.0.1:11434`, 모델 저장소 `R:\AI\Ollama\models` |
| PC | RTX 3050 Ti Laptop 4GB, RAM 16GB. 컨텍스트 4096, 출력 예약 1024가 초기값 |
| 서버 | FastAPI / Uvicorn, `127.0.0.1:8000`. 로컬 단일 사용자용이며 별도 인증 없음 |
| 저장소 | SQLite `data/ra_free.db`, SQLAlchemy, Alembic `014 (head)`. 005에서 파일 색인 테이블을 추가했다. |
| 기준 검증 | 테스트 164개 통과. 2차 동일 출력 4회씩 측정한 중앙값은 일반 422ms, 스트리밍 완료 421.5ms, 첫 본문 78ms. 짧은 입력의 참고치이며 성능 보장값은 아니다. |

`.env`는 평문 설정 파일이다. 내용을 출력하거나 키를 문서·로그에 복사하지 않는다. `.venv`, 모델 파일, 사용자 대화 DB와 백업을 보존한다. 이 작업 공간은 인수인계 당시 Git 저장소가 아니었다. 수정 전 복구 가능한 소스와 기존 EXE 사본을 확보한다. `claude-code-docs-main/`은 참고 문서로만 둔다.

```powershell
Set-Location 'R:\project\RA\RA-Free'
$py = '.\.venv\Scripts\python.exe'
& $py -m alembic current
& $py -W error -m unittest discover -s tests
& $py -m ra_free.database backup
curl.exe -sS --max-time 5 http://127.0.0.1:11434/api/tags
```

## 3. 기존 코드에서 먼저 읽을 곳

| 파일 | 현재 역할과 주의점 |
|---|---|
| [ra_free/engine.py](ra_free/engine.py) | `chat()` 일괄 처리와 `stream_chat()` 동기 생성기가 `prepare()`를 공유한다. 저장과 상태 전환도 엔진이 담당한다. |
| [ra_free/core/stream_events.py](ra_free/core/stream_events.py) | 공통 이벤트 타입. 화면과 서버가 같은 규격을 사용한다. |
| [ra_free/core/cancellation.py](ra_free/core/cancellation.py) | 요청마다 `Cancellation()`을 만들고 다른 스레드가 `cancel()` 호출. `finish()` 이후 취소는 거부된다. |
| [ra_free/ollama_stream.py](ra_free/ollama_stream.py) | NDJSON 검증, 수신 대기 중 0.1초마다 취소 확인, 나노초 통계 변환. |
| [ra_free/ollama_config.py](ra_free/ollama_config.py) | `preload(path)`와 `options()`. `RA_KEEP_ALIVE` 기본 10m, 0이면 사전 로딩 생략. |
| [ra_free/api.py](ra_free/api.py) | `create_app(db)`, `ChatRequest`, 요청 ID 미들웨어, 일반·스트리밍이 공유하는 중복 방지용 `active`와 `guard`, SSE 채팅 및 취소 경로. |
| [ra_free/stream_adapter.py](ra_free/stream_adapter.py) | `StreamHub`가 전용 스레드에서 생성기를 소유하고 취소 토큰을 관리한다. 세션 점유를 해제한 뒤 종료 이벤트를 보낸다. |
| [ra_free/engine_api.py](ra_free/engine_api.py) | 기존 `/api/engine/runs`, `/runs/{request_id}/partial`(동일 접두사), `/api/engine/preload`, 통계·지침·토큰 설정. |
| [desktop_bridge.py](desktop_bridge.py) | 단건 `load`·`send`는 EOF까지 읽는다. `--stream` 모드는 `serve_stream()`이 첫 행의 `stream`·`preload`를 처리하고 이후 행에서 `cancel`과 부모 종료를 감지한다. |
| [desktop/Chat.cs](desktop/Chat.cs) | `Worker`가 스트리밍 자식 프로세스의 통신·중지·정리를, `Transcript`가 스크롤 위치 유지를 맡는다. `InvokeEngine()`은 대화 불러오기(`load`)에만 쓴다. |
| [ra_free/database/repositories/runs.py](ra_free/database/repositories/runs.py) | 요청 상태, 중간 저장, 종료된 프로세스 복구. |
| [ra_free/rag/](ra_free/rag/) | `scanner`(파일 선별·조각), `terms`(한글·코드 색인어), `index`(등록·증분 색인), `search`(순위·출처). 로컬 제공자와 `project_id`가 있을 때만 사용한다. |
| [ra_free/project_api.py](ra_free/project_api.py) | `/api/projects` 등록, 색인, 검색 확인, 색인 삭제. |
| [ra_free/diagnostics.py](ra_free/diagnostics.py) | 요청 ID, 허용된 메타데이터만 기록. 일반과 에러 파일 분리, 30일 보관. |

현재 실행 경로

```text
기존 CLI --stream  ────────────────────────┐
FastAPI SSE        ← 스트림 어댑터 ────────┼─ stream_chat() → Ollama
WinForms EXE       ↔ Python 브리지 NDJSON ─┘       └→ SQLite / 로그
```

## 4. 변경하지 말아야 할 엔진 계약

```python
stream_chat(provider, session, prompt, db=DB, *, project_id=None, task=None, cancel=None, check=None, approve=None)
```

| 이벤트 | 소비자 처리 |
|---|---|
| START | `request_id` 확보. 이후 같은 요청에만 연결한다. |
| CONTEXT_READY | 지침·기억·이전 대화 구성 완료. 참고한 파일이 있을 때만 `sources`(path, start, end)를 포함한다. |
| TOOL | 도구 하나의 처리 결과. `label`, `status`(ok, error, refused), `detail`, 새 파일을 읽었으면 전체 출처 목록 `sources`. 답변당 0회 이상이며 첫 본문 전후 모두 올 수 있다. |
| FIRST_TOKEN | `elapsed_ms`로 첫 본문 도착 시간 표시. 본문은 포함하지 않는다. |
| DELTA | `content`만 순서대로 누적한다. 공백·줄바꿈 보존. 조각 수와 토큰 수는 다르다. |
| USAGE | 최종 생성 통계. `input_tokens`, `output_tokens`, `load_ms`, `prompt_eval_ms`, `generation_ms`, `tokens_per_second`, `prompt_tokens_per_second`, `finish_reason`. 아직 DB 저장 완료 전이다. |
| COMPLETED | 정상 저장 완료. `duration_ms` 표시. `finish_reason=length`이면 출력 한도 안내. |
| CANCELLED | 사용자 중단. 화면의 부분 답변을 중단으로 표시한다. |
| ERROR | `code`와 `request_id`로 오류 안내. 원문 예외와 답변을 로그에 넣지 않는다. |

- `MODEL_LOADING`은 타입에만 선언돼 있다. 실제 사전 로딩 작업이 시작된 경우만 준비 상태를 표시한다.
- 생성기를 끝까지 소비한다. 첫 본문이나 USAGE에서 중단하면 저장 완료를 보장할 수 없다. 정상적인 연결에서는 종료 이벤트가 정확히 한 번 도달해야 한다.
- `stream_chat()`은 Ollama와 Gemini를 지원한다. 외부 제공자는 `check=external.verify(...)`가 없으면 APPROVAL 오류로 거절한다. 기존 일반 응답 `chat()`, `POST /api/chat`, CLI, 브리지 단건 요청을 유지한다.
- 저장 시작 전 취소만 수락한다. 늦은 취소를 성공으로 표시하지 않는다. 사용자 중단은 정상 동작이며 오류로 기록하지 않는다.
- 완료된 대화만 다음 컨텍스트에 들어간다. `generation_runs`는 컨텍스트 준비 후 생성된다. 첫 조각 및 이후 약 2초 간격으로 중간 저장하고 중단·실패 시 부분 답변을 보관한다. 화면·브리지·API에서 메시지를 다시 저장하지 않는다.
- 스트림 처리 스레드가 생성기를 소유하고 `finally` 또는 `contextlib.closing`으로 닫는다. 다른 스레드에서 실행 중인 생성기의 `close()`를 직접 호출하지 않는다.

## 5. 3차 구현 체크리스트 (완료)

아래 HTTP 경로와 브리지 명령은 **구현된 계약**이다. 변경 시 기존 EXE·API 호환성을 확인한다. START 수신 전에는 `cancel`의 `request_id`를 생략할 수 있다.

### A. FastAPI SSE

- [x] `POST /api/chat/stream`을 추가한다. 기존 `ChatRequest`의 provider, session, prompt, project_id, task 및 검증 조건을 재사용한다. Ollama 외 요청은 스트리밍 시작 전에 명확히 거절한다.
- [x] `StreamingResponse`와 `text/event-stream`을 사용한다. 한 프레임은 `data: <한 줄 JSON>\n\n`이다. UTF-8, 캐시 금지, 프록시 버퍼링 방지를 적용한다. POST 본문은 브라우저 `fetch` 스트림이나 `curl.exe -N`으로 테스트한다.
- [x] 기존 `active`와 `guard`를 일반·스트리밍 요청이 공유한다. 키는 `(provider, project_id, session)`이다. 동일 세션 중복은 409로 처리하고 스트림 종료 시까지 점유한다.
- [x] 요청 ID별 취소 토큰을 보관하고 `POST /api/chat/stream/{request_id}/cancel`을 구현한다. 현재 프로세스의 해당 요청만 취소하고 알 수 없는 ID와 이미 저장 중인 요청을 구분한다.
- [x] 블로킹 생성기는 전용 워커나 스레드에서 실행한다. 이벤트 루프를 막지 않는다. 큐는 연결 종료 시 생산자가 영구 대기하지 않도록 구성한다. 클라이언트 연결 종료, 오류, 정상 완료 모두 취소 토큰과 세션 잠금을 정리한다.
- [x] 기존 미들웨어의 `X-Request-ID`와 엔진 이벤트·DB·로그 ID를 일치시킨다. 새 스레드에 `request_scope(rid)`를 전달한다. 헤더 전송 뒤에는 HTTP 상태를 바꿀 수 없으므로 ERROR 이벤트를 쓴다. HTTP 헤더까지의 시간과 전체 생성 시간을 구분한다.

### B. Desktop Bridge

- [x] 기존 load/send용 단일 JSON 계약을 보존한다. 신규 `--stream` 브리지 모드를 별도 분기하면 기존 EXE 호환이 쉽다.
- [x] **양쪽의 EOF 대기를 함께 제거한다.** Python은 첫 요청을 `readline()`으로 읽고 stdout은 이벤트 하나당 한 줄 JSON으로 즉시 flush한다. C#은 UTF-8로 줄바꿈까지 전송하고 `ReadLineAsync()`로 수신한다. stdout에는 프로토콜 외 텍스트를 출력하지 않는다.
- [x] 스트리밍 요청마다 Python 자식 프로세스 한 개를 두는 구성을 권장한다. stdin은 생성 중 열어 두고 별도 제어 리더가 중지 행 또는 부모 종료를 감지해 동일한 취소 토큰을 호출한다. stderr는 병렬로 비우고 원문을 진단 파일로 복사하지 않는다.
- [x] 정상 종료 시 stdin·stdout·stderr와 프로세스를 정리한다. 중지 버튼은 먼저 취소 요청을 보낸 뒤 종료 이벤트를 기다린다. 강제 종료는 정상 취소가 실패한 해당 자식에 한정한다. Ollama 전체나 다른 창의 Python 프로세스를 종료하지 않는다.

```json
{"action":"stream","session":"개발","prompt":"한국어로 예제를 설명해줘."}
{"action":"cancel","request_id":"서버가_START에서_보낸_ID"}
```

### C. WinForms 화면

- [x] 창을 먼저 표시한다. 백그라운드에서 `ensure_ollama()` 후 `preload(DB)`를 호출하는 브리지 명령을 추가한다. `RA_KEEP_ALIVE=0`이면 생략한다. 준비 중·준비 완료·실패와 재시도를 구분하고 모델 로딩에 UI가 멈추지 않게 한다.
- [x] 전송 즉시 질문과 답변 제목을 한 번만 추가한다. DELTA를 UI 스레드에서 누적하고 사용자가 이전 메시지를 읽는 중이면 스크롤 위치를 유지한다.
- [x] 생성 중 보내기를 중지 버튼으로 전환한다. 기존 `busy`와 컨트롤 비활성화 코드가 중지 버튼까지 막지 않게 한다. Enter 전송, Shift+Enter 줄바꿈, 새 대화, 대화 복원 기능을 유지한다.
- [x] 진행 중에는 경과 시간과 수신 상태를 표시한다. 최종 USAGE로 실제 토큰 수·tok/s·로딩 시간·첫 응답 시간을 표시한다. 통계 미제공은 “—”로 표시한다. 실시간 추정치는 반드시 추정이라고 표기한다.
- [x] 답변 복사, `logs` 폴더 열기, 오류 코드 및 추적 번호 표시를 추가한다. 사용자가 창을 닫으면 해당 작업을 정리하고 폐기된 컨트롤에 접근하지 않도록 한다.
- [x] 기존 `--check`는 창 구성과 DB 조회만 검사한다. 진단 실행에서 실제 모델을 시작하지 않는다. 현재 컴파일러에 맞는 C# 문법을 쓴다.

## 6. 검증 및 재빌드

기존 [테스트](tests/)를 유지하고 임시 SQLite 파일, 모의 응답, 격리된 로그로 다음 회귀 테스트를 추가한다.

- [x] 한글, 따옴표, 여러 줄 코드, 한 글자 조각, 빈 행, 잘린 NDJSON, 모델 오류, 토큰 한도 종료를 확인한다.
- [x] 첫 응답 전 중지, DELTA 수신 후 중지, 저장 시작 후 늦은 취소, 연결 끊김, 창 종료를 구분한다. 직후 같은 방에서 재요청이 가능해야 한다.
- [x] 완료 시 질문·답변이 한 쌍만 저장되고 취소 시 부분 답변이 다음 대화에 섞이지 않는지 검사한다. 같은 방 409와 다른 방 독립 실행을 확인한다.
- [x] 실제 소켓에서 첫 DELTA가 종료 전에 도착하는지 확인한다. 인메모리 HTTP 테스트는 전체 응답을 버퍼링할 수 있다. 실제 EXE에서도 시작·전송·중지·복사·재시작·오류 복구를 별도로 확인한다.

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -W error -m unittest discover -s tests
& $py -m alembic current
# 기존 EXE는 사용자 작업을 보존하고 종료된 상태에서 교체한다.
& .\desktop\build.ps1
```

PowerShell 실행 정책 때문에 스크립트가 실행되지 않으면 정책을 바꾸지 않고 프로젝트 루트에서 같은 컴파일러를 직접 실행한다.

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /out:RA-Free.exe desktop\Chat.cs desktop\ProjectManager.cs desktop\ExternalConfirm.cs
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
$r = Start-Process -FilePath (Resolve-Path .\RA-Free.exe) -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
if ($r.ExitCode -ne 0) { throw "EXE check failed $($r.ExitCode)" }
```

별도 터미널에서 `.\.venv\Scripts\python.exe main.py --serve`로 로컬 서버를 띄운 뒤 신규 SSE를 확인한다. 아래 예시는 실제 테스트 대화를 저장하므로 가능하면 `create_app(db=임시경로)`로 구동한 테스트 서버에서 실행한다.

```powershell
'{"provider":"ollama","session":"sse-smoke","prompt":"List the numbers from 1 to 30."}' | curl.exe -N -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:8000/api/chat/stream
```

## 7. 인도 기준

- [x] 루트의 `RA-Free.exe`가 새 빌드이며 기존 CLI와 일반 API도 정상 동작한다.
- [x] [README.md](README.md)와 [로그 안내서](RA-Free_로그_확인방법.txt)에 새 실행법, 중지 방법, 상태 표시 및 오류 대처를 반영한다.
- [x] [benchmark.py](benchmark.py)는 엔진 측정용이다. EXE의 실제 화면 표시 시간과 구분한다. 성능 수치에는 측정 조건과 단위를 붙인다.
- [x] 실제 검증한 범위와 미검증 항목을 명시한다. `--check` 성공만으로 화면 상호작용이나 실시간 출력을 검증했다고 보고하지 않는다.

## 8. 3차 결과와 남은 확인 사항

2026-12-29에 실제 Qwen3와 실제 EXE로 실시간 출력, 중지, 재요청, 복사, 로그 폴더 열기, 새 대화, 이력 복원, 오류 후 재시도, 생성 중 창 닫기와 강제 종료를 확인했다. SSE는 실제 소켓에서 `curl.exe`로 확인했다.

참고 측정값(각 1회, 보장값 아님): 창 표시 0.36초, 짧은 질문의 첫 응답은 엔진 기준 266ms, 화면 기준 1.1초. 화면 기준에는 요청마다 새로 시작하는 Python의 준비 시간이 포함된다.

아직 실제로 확인하지 못한 항목

- [ ] Ollama가 꺼진 상태에서 EXE가 자동으로 시작하는지 확인한다.
- [ ] 자식 프로세스가 10초 안에 중지되지 않을 때의 강제 종료 경로를 확인한다.
- [ ] 실제 키보드로 Shift+Enter 줄바꿈을 확인한다. 관련 코드는 3차에서 바꾸지 않았다.

알려진 한계: 일부 이모지가 채팅 창에서 네모로 표시된다. 3차 작업 전 소스와 EXE는 `data/backups/source-before-stream3`에 있다.

## 9. 키워드 RAG 1단계 결과와 다음 단계

- 토큰 추정은 `core/token_manager.py`의 `count_tokens()`를 쓴다. Qwen3 실측 기준이며 모델별 차이는 19장의 보정값으로 처리한다. 외부 제공자는 바이트 계산을 유지한다.
- 파일 조각은 질문 메시지 앞에 붙이고 DB에는 원래 질문만 저장한다. 남은 입력 공간의 60%까지, 최대 5개다.
- 파일 내용은 외부 제공자에 전달하지 않는다. 비밀 파일 제외 규칙은 `scanner.py`의 `SECRETS`와 숨김 파일 제외다.
- 이 저장소에서는 `.raignore`로 `claude-code-docs-main/`, `data/`, `logs/`를 색인에서 제외한다.

다음 단계 후보

- [ ] 임베딩을 추가한 하이브리드 검색. 낱말이 다른 질문(로그인 ↔ login)을 보완한다.
- [ ] 참고한 파일을 DB에 저장해 대화를 다시 열 때도 표시한다.
- [x] PDF·DOCX·HWP 5.x·HWPX 본문 추출.


## 10. RAG 안정성 보강 (006)

- 005 다음에 파일 SHA-256 열을 추가했다. 갱신 시 내용 해시가 같은 파일은 재분할하지 않는다.
- 탐색이 불완전하면 삭제를 보류한다. 수동 색인의 failures에는 실패·제외 경로와 사유가 들어간다.
- 기본 제외 폴더와 인증 설정 검사를 추가했다. 정션과 루트 외부 경로를 거른다.
- 다음 단계는 개발방향.md의 RAG 2차다. 키워드 검색을 기준으로 임베딩의 효과와 비용을 비교한다.

## 11. 10-6 벡터 저장 (007)

전체 테스트 66개 통과. 실행 방법은 개발방향.md 참고. 다음은 10-7 검색 통합이며 프로젝트와 모델 버전이 일치하는 캐시만 사용한다.

## 12. 10-7 하이브리드 검색

검색 API는 ra_free/rag/hybrid.py의 search를 사용한다. 전체 테스트 72개 통과. 다음 작업은 10-8에서 기존 search.find의 자동 갱신과 후속 질문 처리를 유지하며 대화 엔진에 연결하는 것이다. 평가 시 benchmark_rag.py --project-id 1 --cached를 사용한다.

## 13. 10-8 채팅 연결

- 로컬 프로젝트 질문은 search.find에서 자동 재색인 후 hybrid.search를 호출한다. 외부 제공자와 일반 대화는 검색을 건너뛴다.
- desktop_bridge.py --stream의 vectors 작업은 START, INDEX_PROGRESS, COMPLETED 또는 중지·오류를 전달한다. 선택 프로젝트의 벡터 갱신은 수동이다.
- 75개 테스트, EXE --check, 임시 프로젝트에서 실제 Ollama 스트리밍 검증 완료. 다음은 11번 답변별 근거 저장 및 복원이다.

## 14. 11단계 답변 출처 저장과 복원

008 answer_sources는 완료 답변의 messages.id에 연결한다. 색인 초기화 후에도 남는다. 출처 원문은 복제하지 않는다. API와 EXE는 이력을 열 때 원문 상태를 검사한다. 81개 테스트 통과. 코드 탐색 순서는 개발방향.md 상단을 참고한다. 다음은 12단계 프로젝트 관리 화면이다.

## 15. 12단계 프로젝트 관리 화면

desktop/ProjectManager.cs와 Chat.cs를 desktop/build.ps1로 함께 빌드한다. 관리 화면 진단은 RA-Free.exe --check로 실행한다. overview와 preview는 단건 조회, reindex와 vectors는 Worker의 진행률·중지 프로토콜을 사용한다. DB 008 유지. 86개 테스트 통과. 구조도 07 탭에 경로를 정리했다.

## 16. 13단계 문서 검색

009 document_skips와 pypdf 추가. 암호 문서, 스캔 이미지 OCR, 구형 DOC는 지원하지 않는다. Windows HWP는 한글 앱을 실행하지 않고 본문 스트림을 읽는다. 사용법과 한도는 README.md에 있다. 다음은 14 모델 관리 및 라우팅이다.

## 17. 14-1 로컬 모델 조회와 선택 저장

- ra_free/model_registry.py가 설치 목록 조회(`overview`), 저장(`select`), 해제(`reset`)를 맡는다. 선택은 settings 테이블의 `ollama_model`에 저장하며 DB는 009를 유지한다.
- 적용 순서는 저장한 선택 → .env의 OLLAMA_MODEL이다. 모델 이름이 필요하면 `settings(provider, db)`처럼 DB 경로를 넘긴다. 경로를 생략하면 .env만 본다.
- 임베딩 모델과 remote_host가 있는 Ollama 클라우드 모델은 선택을 거절한다. 외부 전송 차단 규칙이므로 유지한다.

## 18. 14-2 채팅 창 모델 변경과 대화 유지 (010)

- 로컬 대화방은 제목과 프로젝트로만 구분한다. 규칙은 repositories/memories.py의 `room_id` 한 곳에 있다. 외부 제공자는 모델까지 일치해야 하며 로컬 대화를 읽지 않는다.
- 010에서 messages.model_id를 추가했다. 답변마다 사용한 모델을 기록한다. sessions.model_id는 대화방을 만든 모델이다. 이름이 겹치는 이전 로컬 대화방은 합치지 않고 이름만 바꾼다.
- 브리지의 `models` 단건 요청이 조회(인자 없음), 변경(`model`), 초기화(`reset`)를 처리한다. CONTEXT_READY에는 실제로 답하는 `model`이 들어간다.
- Chat.cs의 `Submit`이 /model, /models, /help만 명령으로 처리한다. 화면은 실제 EXE와 임시 별칭 모델로 전환, 대화 유지, 잘못된 이름, 목록 선택을 확인했다.

## 19. 14-3 모델별 토큰 한도와 보정 (011)

- ra_free/model_limits.py가 최대 길이 동기화(`sync`), 측정(`calibrate`), 조회(`overview`), 변경(`change`)을 맡는다. API와 브리지 `limits` 요청은 같은 검증을 쓴다.
- 토큰 추정은 `count_tokens() × token_scale`이다. 사전 로딩 때 digest가 처음이거나 바뀐 모델만 Ollama의 prompt_eval_count로 측정한다. 여유분은 1.2배다. 실제 입력이 추정을 넘으면 저장 시 `raise_scale`이 값을 올린다.
- 색인 조각 크기는 보정 전 `count_tokens()`를 유지한다. 모델을 바꿔도 다시 색인하지 않기 위해서다.
- 측정 실패는 대화를 막지 않으며 다음 준비에서 다시 시도한다.
- 토크나이저가 다른 실제 모델은 아직 확인하지 못했다. 두 배로 세는 모의 모델로만 검증했다.

## 20. 14-5 작업별 모델 추천

- ra_free/model_router.py의 `recommend`가 규칙으로 설치된 로컬 모델만 추천한다. 자동 전환하지 않으며 외부 AI를 권하지 않는다.
- 브리지는 추천이 있을 때만 SUGGESTION 이벤트를 답변 전에 보내고, EXE는 답변 뒤에 같은 추천을 한 번만 표시한다. 조회 실패는 무시한다.
- 규칙은 단어와 모델 이름·크기 기준이다. 모델별 답변 품질은 비교하지 않았다.
- 14-5 작업 당시 보류했던 14-4는 Gemini 환경 설정 후 재개 대상으로 변경됐다. 상세 검증 기준과 15 이후 순번은 상단 인수인계를 따른다.

## 21. 14-4 외부 AI 전송 확인과 비용 표시

- ra_free/external.py의 `preview`가 전송 내용과 승인값을 만들고 `verify`가 전송 직전에 검사한다. 승인은 대화방·프로젝트·모델·내용·출력 한도에 묶이며 10분간 유효하다. EXE, CLI, API가 모두 이 검사를 거친다. 새 호출 경로를 만들 때도 `chat(..., check=verify(...))`를 쓴다.
- API는 /api/chat/preview에서 받은 승인을 한 번만 받는다. CLI는 터미널에서 y를 입력해야 보낸다.
- ra_free/pricing.py가 공개 요금으로 비용을 추정한다. 2027-01-01 요금 변경이 반영돼 있다. DB는 011을 유지한다.
- 외부 호출의 중지는 `providers.interruptible`이 처리한다. Windows에서는 소켓 shutdown만으로 수신 대기가 풀리지 않는다.
- 에러 로그에 `reason`(허용 목록의 사유 이름)과 `detail`(고정 설명)을 남긴다. 응답 원문은 기록하지 않는다. 사용자 중단은 오류로 기록하지 않는다.
- 실제 EXE와 모의 서버로 확인 창, 취소, 전송, 중지, /cost, 로컬 복귀를 확인했다.
- 2026-12-29 실제 Gemini에서 키와 모델 조회는 성공(200)했다. 생성 요청은 503 두 번, 60초 무응답 한 번으로 **정상 답변을 아직 받지 못했다**. 실제 사용량 응답 형식도 미확인이다.

## 22. 14-6 외부 AI 스트리밍

- ra_free/gemini_stream.py가 `streamGenerateContent?alt=sse` 응답을 기존 DELTA·USAGE 조각으로 바꾼다. 이벤트 순서와 저장 규칙은 로컬과 같고 외부 USAGE에만 `cost`가 추가된다.
- 지원 제공자는 engine.py의 `STREAMING`이다. OpenAI와 Anthropic은 EXE에서 완성된 답변을 한 번에 표시하는 기존 경로를 쓴다.
- 사용량은 더하지 않고 마지막 값을 쓴다. 종료 이유 없이 끊기거나 중지하면 부분 답변만 generation_runs에 남기고 비용은 미확인으로 둔다. 차단·빈 답변은 사용량을 남기고 실패로 처리한다.
- 오류 코드 MODEL_INTERRUPTED(중간 끊김), APPROVAL(확인 없음·만료·변경)을 추가했다.
- 실제 소켓의 모의 서버와 실제 EXE로 조각 출력, 중지, 비용 표시를 확인했다. 2026-12-29 실제 Gemini 스트리밍은 60초 동안 첫 응답이 없어 **미검증**이다.

## 23. 14-7 사용량·비용 관리 (012)

- 012는 generation_runs에 `reserved_cost`(전송 전 최대 비용)를 추가했다. 집계는 generation_runs만 사용하며 요청 번호당 한 번 센다. 날짜는 PC 시각 기준이다.
- pricing.py의 `charge`가 요청을 확정·진행 중·거절·미확인으로 나눈다. 서버가 답변 전에 거절한 오류(`REJECTED`)는 0으로, 진행 중과 미확인은 예약 금액으로 예산에 잡는다. 거절 요청의 무과금은 가정이며 공식 문서에서 확인하지 못했다.
- 예산은 settings의 `external_budget_usd`(월, 달러)다. `Run` 생성 때 BEGIN IMMEDIATE 안에서 확인과 예약을 함께 처리한다. 넘으면 BUDGET 오류로 보내지 않는다. 요금을 모르는 모델은 예산이 있으면 막는다. 로컬은 제한하지 않는다.
- 429는 하루·무료 한도 소진(MODEL_QUOTA)과 분당 제한(MODEL_RATE_LIMIT)으로 나눈다. 응답의 PerDay, insufficient_quota로 판별하며 실제 429 응답으로는 확인하지 못했다.
- EXE는 `/cost`, `/budget 금액|off`, API는 GET /api/engine/costs와 PUT /api/engine/budget을 쓴다. 무료 등급이어도 금액은 유료 요금 기준으로 표시하고 예산에도 잡는다.

## 24. 15단계 Tool Calling과 권한 관리 (013)

- ra_free/tools/ 구성은 `schema`(입출력 검사), `registry`(도구 정의와 사용 여부), `builtin`(계산, 날짜·시각), `runner`(요청 변환, 권한, 실행, 기록)다. 새 도구는 `Tool(...)`로 만들어 builtin.py의 `TOOLS`에 추가한다.
- 권한은 `access`로 정한다. none은 자동 허용, read는 프로젝트를 선택한 대화에서만 자동 허용한다. write, execute는 `stream_chat(approve=...)`가 정확히 True를 반환할 때만 실행한다. 승인 콜백이 없으면 거절한다. 17-3의 파일 저장은 등록 도구와 독립된 EXE 승인 경로만 사용한다.
- 엔진은 답변당 최대 4번 생성, 도구 6회, 도구마다 10초로 제한한다. 마지막 차례에는 도구를 주지 않는다. 도구가 제한 시간을 넘기거나 중지되어도 그 스레드는 끝날 때까지 남으므로 부작용이 있는 도구는 스스로 취소를 확인해야 한다.
- 로컬 스트리밍(EXE, SSE, CLI --stream)에만 적용한다. `chat()`과 외부 AI에는 도구를 주지 않는다. 모델이 tools를 지원하지 않거나 설치 정보를 읽지 못하면 일반 채팅으로 진행한다.
- 도구 설명과 결과 자리를 `tool_space`로 미리 비운다. 질문이 들어가지 않으면 도구를 빼고 답한다.
- 013 tool_calls에 거절을 포함한 모든 요청을 남긴다. 인자는 DB에만 있고 로그와 API에는 나오지 않는다. 도구 결과는 다음 대화의 이력에 포함되지 않는다.
- 실제 EXE와 Qwen3로 곱셈, 요일, 3일 뒤 날짜를 확인했다. 도구가 필요 없는 질문에는 쓰지 않았다.
- EXE는 질문마다 작업 폴더의 Python 파일을 읽는다. 사용자가 창을 쓰는 동안 여러 파일을 고치면 중간 상태가 실행되므로 사본에서 완성한 뒤 한 번에 반영한다.

## 25. 16단계 읽기 전용 파일 도구 (014)

- ra_free/tools/files.py의 `find_files`(폴더 보기, 이름 찾기), `read_file`(줄 범위 읽기), `search_files`(기존 하이브리드 검색)다. 프로젝트를 선택한 로컬 스트리밍 대화에만 제공한다.
- 읽을 수 있는 파일은 호출할 때마다 `scanner.scan`으로 다시 정한다. 색인과 같은 제외 규칙을 쓰며 인증 정보 검사는 `scanner.blocked`를 공유한다. 경로는 상대 경로만 받고 `read_verified`로 링크와 정션을 거른다. 새 파일 도구도 `load`를 거쳐 읽는다.
- 결과 크기는 `Scope.room`(그 시점에 남은 토큰)에 맞춰 자르고 `more`로 알린다. 파일 도구가 있으면 입력 공간의 4분의 1을 결과 자리로 비우므로 검색 조각과 이전 대화에 쓸 공간은 줄어든다.
- 읽은 범위는 `Scope.cite`로 context.evidence에 더해 답변 출처로 저장한다. 014에서 answer_sources.method에 `file`을 추가했다.
- 검색 자료의 안내문은 도구 유무에 따라 다르다. "자료에 없으면 확인할 수 없다고 말하라"는 문장이 있으면 Qwen3가 도구를 쓰지 않고 포기했다. 도구 안내는 질문 바로 뒤에 두어야 따른다. 도구 설명의 예시 경로도 그대로 베끼므로 넣지 않는다.
- "main.py 1~15줄"처럼 파일과 줄을 지정한 질문은 `files.named`가 그 줄을 먼저 읽어 검색 조각 대신 전달한다. 모델에 맡겼을 때 다른 조각을 근거로 틀린 답을 했기 때문이다.
- 파일 속 지시를 따르지 말라는 안내는 보조 수단이다. 실제 차단은 등록된 도구와 권한 검사가 맡는다.

## 26. 16-1 권한과 17-1 변경 미리보기 (014 유지)

- context_manager.build에서 줄 지정 조회는 read_file, 일반 자동 검색은 search_files 설정을 따른다. 전체 도구를 끄면 두 경로 모두 꺼진다.
- Runner는 같은 답변에서 성공한 읽기 도구와 인자가 반복되면 DUPLICATE로 거절한다. 인자 키 순서는 무시한다.
- preview_edit는 read_file이 켜진 로컬 프로젝트에서만 노출한다. 일반 텍스트 한 구간을 비교하며 원본에 쓰지 않는다. 교체 문자열은 최대 12,000자이며 빈 문자열은 삭제다.
- diff는 TOOL 이벤트로만 표시하고 모델에는 변경 줄 수와 미저장 안내를 보낸다. 17-3에서 tool_calls.arguments에는 프로젝트 ID, 상대 경로, 원본과 변경안의 해시, 검토 상태를 기록한다. 사용자 질문과 모델 답변은 기존과 같이 대화 이력에 남는다.

## 27. 17-2 원본 충돌 검사 (014 유지)

- TOOL 이벤트의 preview_id는 성공한 preview_edit의 ToolCall.id다. EXE의 /check 번호와 GET /api/engine/previews/{preview_id}/check?project_id=번호가 tools/conflicts.py의 check_preview를 호출한다.
- unchanged만 검사 시점의 일치다. changed, missing, unavailable, disabled, invalid는 모두 검증 실패다. 인덱스 갱신 없이 파일 바이트를 다시 읽으며 경로와 권한도 재검사한다.
- 교체 내용은 승인할 변경안과 연결하고 저장 직전에 재검사한다. 이전 검사 결과를 승인으로 사용하거나 화면용 diff를 그대로 적용하지 않는다.

## 28. 17-3 EXE 승인과 저장 (014 유지)

- engine.stream_chat이 files.RANGE로 인식한 단일 파일과 줄 범위를 Scope.edit_range에 넣는다. files.preview_edit에서 모델의 start_line, end_line과 대조한 후 compare_lines를 호출한다. 범위 인식에 실패하면 승인 화면에서 확인해야 한다.
- TOOL.proposal은 실행 중인 EXE가 보관한다. Chat.ApplyPreview → desktop_bridge.handle → tools.edits.edit_request(review_edit) → EditConfirm → edit_request(apply_edit) 순이다. 실제 저장은 모델 도구나 HTTP API로 노출하지 않는다.
- 10분짜리 검토 번호를 DB에서 한 번만 소비한다. write_file은 원본 백업과 임시 파일 검증 후 os.replace를 호출한다. 최종 검사와 교체 사이 외부 프로그램의 동시 쓰기를 잠그지는 않는다.
- 17-4에서 백업과 저장 결과를 연결했다. EXE 빌드에 desktop/EditConfirm.cs를 포함한다.

## 29. 17-4 복원과 재색인 (014 유지)

- Chat.ApplyPreview(value, true) → desktop_bridge.handle → tools.edits.recent_edits 또는 edit_request. review_restore와 apply_restore는 저장과 별도의 승인을 요구한다.
- tools.edits.write_file에서 ToolCall.arguments에 프로젝트 루트, 수정 전후 해시, 백업명과 줄 범위를 기록한다. 파일 교체 실패 시 DB 기록을 롤백한다. 파일 교체와 SQLite 커밋 사이의 강제 종료는 자동 복구되지 않는다.
- restore_data가 백업과 현재 파일을 검증한다. 복원 시점의 파일도 data/backups/edits에 보관한다. 17-4 이전 백업은 자동 연결하지 않는다.
- reindex → index.refresh(only=상대경로) → 기존 벡터가 있으면 embeddings.build(only=상대경로). 파일 교체와 색인 결과를 구분한다. 재색인 실패 시 파일을 다시 교체하지 않는다.

## 30. 18단계 명령 실행과 자동 검증 (014 유지)

- EXE의 /run test, pytest, check, build, desktop은 Chat.VerifyProject → Worker.Run → desktop_bridge.serve_stream으로 연결된다. AI에 등록된 suggest_check는 명령만 제안한다. 저장·복원 직후 테스트를 선택해도 별도 승인이 필요하다.
- tools/commands.py의 plan이 프로젝트와 실행 파일을 결정한다. confirm은 같은 스트림으로 보낸 COMMAND_REVIEW의 일회용 번호와 사용자 승인을 확인하고 계획을 재검사한다. execute는 셸 없이 실행하며 Windows Job Object로 자식까지 정리한다.
- 사용자 권한으로 실행하므로 샌드박스가 아니다. 120초와 출력 합계 64 KiB가 상한이다. COMPLETED는 처리 종료를 뜻한다. state가 passed이고 종료 코드가 0인 경우만 성공이다.
- 출력은 진단 로그와 DB에 넣지 않는다. /diagnose는 마지막 실패의 일부만 Ollama로 보내고 도구 호출과 이력 저장을 하지 않는다. 테스트는 tests/test_commands.py와 tests/test_bridge.py에 있다.

## 31. 20-3 AIPet 말풍선 1차 (DB 변경 없음)

- RA-Free.exe와 별개다. desktop/build-aipet.ps1이 AIPet.cs(캐릭터), Bubble.cs와 Bubble.xaml(말풍선), PetEngine.cs(브리지 통신)를 빌드한다. PetEngine은 Chat.cs의 Worker와 같은 규격을 따로 구현한 것이므로 브리지 규격을 바꾸면 양쪽을 고친다.
- 로컬 대화만 지원하며 AIPet 대화방을 쓴다. 처음 펼칠 때 load와 preload를 보낸다. 접기는 Hide라서 답변을 계속 받고, 종료하면 stdin을 닫아 중지한다.
- 중복 실행 검사는 데스크톱과 폴더별이다. Codex 등이 숨은 데스크톱에 띄운 캐릭터 때문에 실행되지 않던 문제를 막는다. 테스트로 띄운 EXE는 끝나면 종료한다.
- 숨은 데스크톱에서는 창 메시지로 보낸 마우스 클릭이 WPF에 전달되지 않는다.

## 32. 20-2 AIPet 위치 저장 (DB 변경 없음)

- AIPet.cs의 Settle이 끌어 놓은 자리를 화면 안으로 맞추고 data/aipet-position.txt에 `모니터|가로 비율|세로 비율`로 저장한다. Restore는 시작할 때와 화면 구성이 바뀔 때 호출한다. 저장한 모니터가 없으면 Home을 쓰되 저장값은 지우지 않아 다시 연결하면 돌아간다.
- 종료 방식은 OnMainWindowClose다. 기본값이면 열지 않은 말풍선 창이 남아 프로세스가 끝나지 않는다.

## 33. 20-3 보완 (DB 변경 없음)

- 수신 중에는 일반 글상자에 이어 쓰고 끝난 뒤 Bubble.Finish가 PetMarkdown.Render로 바꾼다. 굵게, 짧은 코드, 코드 블록, 제목, 목록만 지원하며 표와 링크는 원문대로 둔다. 복사는 서식 적용 전 원문을 쓴다.
- 초기화(35장)는 방 이름만 바꾸고 data/aipet-room.txt에 기억한다. 방은 첫 질문을 보낼 때 DB에 생긴다. 이전 방으로 돌아가는 기능은 AIPet에 없다.
- 접힌 동안의 완료는 Bubble.Finished → AIPet.Notify로 표시하고 말풍선을 열면 지운다.

## 34. 20-4 상태별 동작 1차 (DB 변경 없음)

- Bubble.Feel → Changed → PetActor.React로 think, talk, done, error, idle을 전달한다. drag는 AIPet이, wave·smile·tilt·sit은 PetActor.Fidget이 대기 중에 고른다. 90초 쉬면 앉는다.
- 포즈는 Pet.xaml의 이름 붙은 부위(ArmL, ArmR, Head, Eyes, Smile, Sad, Stand, Sit, Upper)를 PetActor.Pose가 바꾼다. 개인 스킨은 이미지 한 장이므로 전체 회전·이동·늘이기만 적용한다.
- 선택한 캐릭터는 data/aipet-character.txt에 저장한다. 애니메이션은 초당 30장으로 제한한다.

## 35. AIPet 프로젝트 선택과 초기화 (DB 변경 없음)

- Bubble의 Projects 목록은 브리지 projects 요청으로 채우고 선택 번호를 data/aipet-project.txt에 저장한다. load와 stream에 project_id를 넣으므로 대화는 프로젝트별로 나뉜다. 없어진 프로젝트면 일반 대화로 돌아간다.
- 프로젝트가 없으면 엔진이 파일 도구를 주지 않는다. 파일 질문으로 보이면 선택 안내를 한 번 표시한다.
- 참고한 파일은 CONTEXT_READY와 TOOL의 sources, 이력의 sources로 표시한다. 변경안이 와도 말풍선에서는 저장하지 않는다.
- Reset은 답변 중이면 중지를 기다린 뒤 화면과 입력을 비우고 새 방으로 바꾼다. DB의 이전 대화는 지우지 않는다.

## 36. 20-5 산책, 고정, 전체 화면 대응 1차 (DB 변경 없음)

- PetLife.cs의 PetOptions가 data/aipet-options.txt에 walk, lock, top, fullscreen을 저장한다. 산책과 고정은 함께 켜지지 않는다.
- PetWalker는 캐릭터가 있는 모니터의 좌우 끝까지 걷고, 높이는 놓은 자리의 위아래 80 안에서만 바꾼다. 켜면 1초 뒤 출발하고 도착하면 3~7초 쉰다. 마우스를 올리거나 말풍선을 열거나 대화 상태가 바뀌면 멈춘다. 걸은 위치는 저장하지 않는다.
- FullScreen.Covers는 앞쪽 창의 크기와 종류만 1.5초마다 확인하고 제목이나 내용은 읽지 않는다. 숨길 때는 AIPet.Present가 산책과 애니메이션을 멈춘다.
- 개인 스킨은 전체를 뒤뚱거리며 걷는다. 내장 캐릭터는 Pet.xaml의 Side(옆모습)로 바꿔 팔다리를 젓는다.

## 37. 20-7 설정 창과 연결 진단 1차 (DB 변경 없음)

- 브리지 health 단건 요청이 ra_free/health.py의 inspect를 호출한다. Ollama를 시작하거나 모델을 올리지 않고 상태만 읽는다. DB나 Ollama 한쪽이 실패해도 나머지를 검사한다.
- 결과에는 고정 안내와 오류 코드만 넣는다. 예외 원문, DB 접속 정보, API 키는 넣지 않는다. 외부 AI는 설정 여부만 보며 키를 시험하지 않는다.
- PetSettings.cs는 바꾼 값을 바로 적용한다. 모델 선택은 기존 models 요청을 쓰므로 RA-Free.exe와 함께 바뀐다. 크기는 PetOptions.Size(75, 100, 125, 150)이며 AIPet의 좌표 계산은 Wide, High를 쓴다.
- .env와 DB 설정 편집은 화면에 넣지 않았다. 테스트는 tests/test_health.py에 있다.

## 38. 20-8-1~2 배포용 SQLite와 데이터 경로 (DB 변경 없음)

- 경로는 Python의 ra_free/paths.py와 AIPet의 desktop/PetPaths.cs에서만 정한다. 새 코드에서 data, logs, .env 위치를 직접 조합하지 않는다. RA-Free.exe(Chat.cs)는 개발 환경 전용이라 기존 경로를 유지한다.
- AIPet.mode 파일이 없으면 개발 환경이다. installed와 portable이면 PetPaths.Prepare가 쓰기 가능 여부를 확인하고 RA_DATA_DIR로 엔진에 데이터 폴더를 알린다. RA_DATA_DIR가 있으면 backend()는 .env와 무관하게 sqlite다.
- 배포판은 runtime/python.exe로 app/desktop_bridge.py를 실행한다. 프로그램 폴더는 프로젝트로 등록하지 않는다. 배포 폴더를 만드는 스크립트는 아직 없다.
- 테스트는 tests/test_paths.py에 있다. 동시 첫 실행과 백업 위치를 포함한다.

## 39. AIPet 프로젝트 폴더 추가 (DB 변경 없음)

- desktop/PetProjects.cs의 Register가 브리지 reindex에 path를 보낸다. 엔진은 rag.register로 등록한 뒤 START에 project_id를 담고 INDEX_PROGRESS와 report를 전달한다.
- 중지하면 등록은 남고 색인은 저장되지 않는다. 다음 질문 때 자동 색인한다. 색인 중에는 loading을 함께 켜서 초기화와 대화 전환을 막는다.

## 40. AIPet 첫 실행 모델 안내 (DB 변경 없음)

- 브리지 preload에 guide=true를 넣으면 모델을 쓸 수 없을 때 SETUP 이벤트(state는 missing, stopped, download, choose, selected)를 보내고 PRELOAD_SKIPPED로 끝난다. RA-Free.exe는 guide를 보내지 않으므로 기존 이벤트만 받는다.
- 판단과 내려받기는 ra_free/model_setup.py에 있다. 선택한 적이 없고 대화 모델이 하나뿐일 때만 자동 선택한다. 저장값이나 .env의 모델이 없으면 다른 모델로 바꾸지 않고 묻는다.
- pull은 CATALOG에 있는 모델만 허용하며 사용자가 받기를 눌렀을 때만 실행한다. 새 모델은 실제로 검증한 뒤 추가한다. 무결성 검사와 이어받기는 Ollama가 처리한다.
- desktop/PetSetup.cs를 말풍선과 설정 창이 함께 쓴다. 모델이 바뀌면 PetSetup.Announce로 다른 화면에 알린다.

## 41. 20-8-4 배포 패키징 (DB 변경 없음)

- packaging/build.py가 AIPet.exe, runtime(휴대용 Python), lib(패키지), app(엔진)을 dist에 모은다. 화면 소스가 EXE보다 새로우면 중단하므로 build-aipet.ps1을 먼저 실행한다.
- 패키지를 추가하거나 버전을 올리면 packaging/requirements.txt에 버전과 해시를 함께 적는다. 엔진에 .py, .sql, .ini, .mako가 아닌 파일을 두면 빌드가 중단되므로 ALLOWED를 검토한다.
- runtime/python312._pth가 찾을 위치를 고정한다. 이 때문에 배포판 Python은 작업 폴더의 모듈을 읽지 못하며, commands.plan은 .venv가 없는 프로젝트의 테스트를 거절한다.
- 개발용 .venv의 기반 Python을 시스템 Python으로 바꾸지 않는다. Codex 샌드박스 계정이 읽지 못한다.

## 42. 20-8-3 기억 관리 (DB 변경 없음)

- 브리지 records 단건 요청이 ra_free/records.py를 호출한다. op가 없으면 조회, add는 기억 추가, erase는 kind(memory, chat, project)와 id로 한 항목을 지운다. 모든 삭제는 한 트랜잭션이며 SQLite에서는 secure_delete로 빈 공간까지 덮어쓴다.
- sessions, projects, messages를 참조하는 테이블을 추가하면 erase_room과 erase_project에도 반영한다. tests/test_records.py가 누락을 알린다.
- 외부 AI의 generation_runs는 비용과 예산 집계에 쓰므로 지우지 않고 제목, 부분 답변, 메시지 연결만 지운다. 대화를 지울 때는 preview_edit의 tool_calls도 남겨 파일을 되돌릴 수 있게 한다.
- 개발 환경에서 RA-Free 프로젝트는 시작할 때 다시 등록되므로 제거를 거절한다.
- desktop/PetRecords.cs가 화면이다. 지운 뒤 Bubble.Reload, 이전 대화 열기는 Bubble.Continue를 쓴다. 대화방 이름은 AIPet으로 시작하지 않아도 된다.

## 43. 20-9-1 설치 프로그램과 DB 자동 백업 (DB 변경 없음)

- packaging/build.py --mode installed가 packaging/Setup.cs를 두 번 컴파일한다. 프로그램 파일을 담은 AIPet-Setup-버전.exe와, 담지 않은 AIPet-Uninstall.exe다. 버전은 pyproject.toml에서 읽으므로 배포할 때마다 올린다.
- 교체 전에 해시 확인, --check, DB 사본 시험 변환, DB와 설정 보관을 끝낸다. 그 뒤 폴더 이름을 바꿔 교체하고 이전 버전은 설치폴더.previous에 한 개만 남긴다. 교체 뒤 실패하면 프로그램과 DB를 함께 되돌린다.
- DB 작업은 ra_free/maintenance.py(check, trial, snapshot, upgrade, restore, take)가 맡고 배포판에서만 동작한다. 설치 프로그램은 종료 코드(3은 DB가 더 새 버전)와 JSON만 본다.
- SQLite 구조가 바뀌면 migrations/env.py가 변환 직전에 backups/before-이전-to-새버전-시각.db를 만든다. 백업에 실패하면 변환하지 않는다.
- AIPet은 강제 종료하지 않는다. PetPaths.QuitName 신호를 보내면 AIPet.Quit이 진행 중인 일이 없을 때만 닫는다. 이름 규칙은 Setup.cs와 같아야 한다.
- 제거는 AIPet.files에 적힌 파일만 지운다. 데이터 폴더에 새 항목을 만들면 Setup.cs의 Personal에도 추가한다. 추가하지 않으면 모두 삭제를 골라도 남는다.
- 시험은 tests/check_setup.py다. /root 옵션으로 모든 위치와 레지스트리 키를 임시 위치로 바꾼다.

## 44. 20-9-2 내장 Ollama와 연결 관리 (DB 변경 없음)

- 주소는 ra_free/ollama_endpoint.py에서만 정한다. 새 코드에 11434나 주소를 직접 적지 않는다. 호스트는 127.0.0.1로 고정하고 RA_OLLAMA_PORT로 포트만 바꾼다. tests/test_endpoint.py가 누락을 알린다.
- 배포판에서는 desktop/PetOllama.cs가 엔진을 정한다. 응답하는 Ollama → 설치된 Ollama 시작 → 내장 엔진 순서다. 내장 엔진으로 받은 모델이 있으면 내장 엔진을 먼저 쓴다. 개발 환경과 RA-Free.exe는 bridge의 ensure_ollama가 설치된 Ollama를 시작한다.
- 내장 엔진은 기본 포트 다음의 빈 포트를 쓰고 모델은 데이터 폴더의 models, 키 파일은 ollama에 둔다. Job Object로 묶어 AIPet이 비정상 종료돼도 함께 끝난다. 5분 안에 세 번 멈추면 다시 시작하지 않는다. 설치된 Ollama는 끝내지 않는다.
- AI가 필요한 브리지 요청을 추가하면 PetOllama.Needs에도 넣는다. 넣지 않으면 엔진이 준비되기 전에 요청이 나갈 수 있다.
- packaging/ollama.files는 담을 파일과 SHA-256이다. NVIDIA 전용 CUDA는 빼고 Vulkan을 쓴다. 버전을 올릴 때는 ENGINE과 이 목록을 함께 바꾸고 서명된 공식 설치본과 대조한 뒤 속도, 도구 호출, 임베딩을 다시 비교한다.
- 시험은 tests/check_engine.py다. AIPET_OLLAMA_PORT로 기본 포트를 바꿔 사용 중인 Ollama와 분리한다.

## 45. 20-9-3 첫 실행과 환경 진단 (DB 변경 없음)

- ra_free/environment.py가 Windows, 메모리, 그래픽카드, 저장 공간을 읽는다. machine은 연결 진단에, plan은 첫 실행 화면에 쓴다. 조회가 실패하면 주의로만 표시하고 대화를 막지 않는다. 시작을 막는 것은 공간 부족과 모델 폴더 쓰기 실패뿐이다.
- 인터넷 연결은 받을 모델이 있을 때만 plan에서 확인한다. registry.ollama.ai에서 파일별 크기를 읽으며 PC 정보는 보내지 않는다. 테스트에서는 environment.remote_files를 바꿔 실제로 연결하지 않게 한다.
- 받다 만 파일은 처음부터 전체 크기로 보인다. 받은 양은 파일 크기가 아니라 -partial-번호 파일의 Completed를 더해 구한다.
- model_setup.guide는 선택한 적이 없을 때 CATALOG의 기본 모델이 설치돼 있으면 묻지 않고 쓴다. 기본 모델 없이 여러 개가 있으면 고르게 한다.
- 화면은 desktop/PetSetup.cs의 Plan이다. 나중에를 눌러도 안내는 남아 있어 언제든 이어서 준비한다.

## 46. 20-9-4~5 배포물 점검과 모델 저장 공간 (DB 변경 없음)

- packaging/build.py의 inventory가 구성품 목록(COMPONENTS.txt)을, audit가 압축 파일의 개인 파일과 고지문 누락 검사를 맡는다. 출력 폴더는 AIPET_DIST로 바꾼다. 다른 Windows 계정(Codex 샌드박스 등)에서 만든 폴더는 읽지 못할 수 있으므로 권한을 바꾸지 말고 새 폴더에 다시 빌드한다.
- desktop/PetStorage.cs가 엔진 정지, 경로 전환, 벡터 갱신 화면을, ra_free/model_storage.py가 모델 복사와 검증을 맡는다. 새 위치에서 모델을 불러온 뒤에만 data의 aipet-model-location.txt를 바꾸고 이전 모델은 지우지 않는다.
- 설치된 Ollama의 모델은 옮기거나 지우지 않는다. 모델 작업 중에는 PetSettings.Managing이 종료와 다른 작업을 막는다.

## 47. 20-9-6 업데이트 (DB 변경 없음)

- desktop/PetUpdate.cs가 확인, 다운로드, 검증을 맡고 교체는 packaging/Setup.cs가 한다. 설치판에서만 동작한다. 로컬 폴더는 서명 없이, HTTPS는 빌드에 넣은 주소와 공개키로만 받는다. 배포 방법은 docs/AIPet-업데이트.md에 있다.
- 교체 전에 AIPet.pending과 백업의 versions.json에 같은 내용을 적고 실행 검사까지 끝난 뒤 지운다. 남아 있으면 앱 실행과 되돌리기를 막고, 설치 파일을 다시 실행할 때 Recover가 프로그램, DB, 설정을 복구한다. 이 파일을 보관본으로 옮기는 코드를 만들지 않는다. 나중에 옛 백업이 새 대화를 덮어쓴다.
- 교체 뒤 실패하면 스키마가 같아도 백업에서 복원한다. DB 파일의 바이트는 달라질 수 있으므로 시험에서는 maintenance.fingerprint로 내용을 비교한다.
- 같은 버전 번호로 내용이 다른 파일을 배포하지 않는다. 시험은 tests/check_updates.ps1과 tests/check_update_install.py다.

## 48. 20-9-7 장애 진단과 복구 (DB 변경 없음)

- ra_free/recovery.py가 DB 이상 구분(`problem`, `cause`), 백업 목록, 직접 백업, 복원을 맡는다. 브리지 backups 단건 요청의 op는 save와 restore다. SQLite에서만 동작하며 개발용 PostgreSQL에서는 화면을 숨긴다.
- 복원은 목록에 있는 백업만 받는다. 임시 폴더에서 검사와 변환을 끝내고 지금 DB를 before-restore 폴더에 보관한 뒤 교체한다. 손상된 DB는 파일 그대로 보관한다. 화면 설정과 .env는 바꾸지 않는다. maintenance.restore는 설치 프로그램의 되돌리기용이며 설정까지 바꾸므로 섞어 쓰지 않는다.
- 진단은 DB를 변환하기 전에 `problem`을 먼저 호출한다. DB가 손상돼도 backups 요청과 health는 동작해야 하므로 두 경로에서 먼저 DB를 열지 않는다.
- Python 시작 실패는 PetEngine.Fault, AI 서버 문제는 health.engine_problem, 모델 로드 실패는 ollama_config.load_error가 구분한다. 서버 응답 원문은 기록하지 않는다. 코드 목록은 개발방향.md의 20-9-7에 있다.
- 화면은 desktop/PetBackups.cs다. 화면 설정 초기화는 AIPet.ResetLook이며 새 표시 설정을 추가하면 PetOptions.Reset의 기본값도 확인한다. 시험은 tests/test_recovery.py와 PetFlow.cs의 Backups다.

## 49. 20-9-4 라이선스와 배포물 점검 (DB 변경 없음)

- packaging/build.py의 `BINARIES`가 엔진 파일별 고지문을, `LICENSES`가 확인한 패키지 사용권을 정한다. 목록에 없으면 빌드가 멈춘다. 조건을 읽고 고지문을 packaging/licenses에 넣은 뒤에만 추가한다.
- 엔진의 Microsoft 런타임은 ggml-vulkan.dll이 부르는 3개만 담는다. Ollama 버전을 올리면 DLL 연결 관계를 다시 확인한다.
- audit과 check_private가 .env의 비밀값, 사용자 폴더, 프로젝트 경로를 찾는다. 걸려도 값은 표시하지 않으므로 출력에 값을 추가하지 않는다.
- 배포판의 pypdf는 7.4.2다. 개발용 .venv는 바꾸지 않았으므로 사용자가 따로 올려야 한다.

HWP 형식 참고 자료 — 이 소프트웨어는 (주)한글과컴퓨터의 한글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.
