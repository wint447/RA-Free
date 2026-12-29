# RA-Free 상세 설명서

[← README로 돌아가기](../README.md)

실행 옵션, HTTP API, 저장 구조와 제한 사항을 정리한 문서입니다. 명령은 모두 프로젝트 루트의 PowerShell에서 실행합니다.

## 스트리밍과 성능 관리

Ollama를 실행한 뒤 프로젝트 루트에서 아래 명령으로 실시간 출력을 확인합니다.

```powershell
.\.venv\Scripts\python.exe main.py --stream --provider ollama --session demo "파이썬 리스트를 예시와 함께 설명해 줘."
```

생성 중 Ctrl+C로 중지합니다. EXE와 POST /api/chat/stream도 같은 엔진으로 실시간 출력합니다.
Python에서는 ra_free.engine.stream_chat()의 이벤트를 순서대로 소비합니다.
START → CONTEXT_READY → FIRST_TOKEN → DELTA 반복 → USAGE → COMPLETED 순서입니다.
FIRST_TOKEN은 첫 본문 조각이 도착한 시점이며, 화면에는 DELTA의 content만 출력합니다.
USAGE는 모델이 마지막 행에 제공한 실제 토큰 및 시간 통계입니다. 로딩 중임을 추측해 MODEL_LOADING을 보내지 않습니다.
COMPLETED까지 소비해야 저장됩니다. finish_reason이 length이면 출력 길이 제한에 도달한 응답입니다.
요청별 Cancellation 객체를 cancel 인자로 넘기고 다른 스레드에서 cancel()을 호출할 수 있습니다.
저장 시작 전 취소하면 CANCELLED, 실패하면 ERROR로 끝납니다. 부분 답변은 정상 대화나 다음 AI 입력에 포함되지 않습니다.
반복을 중간에 끝내는 소비자는 contextlib.closing으로 생성기를 닫아 연결을 해제하세요.

### HTTP 스트리밍 (SSE)

서버를 `main.py --serve`로 실행한 뒤 별도 터미널에서 요청합니다. 아래 예시는 실제 대화로 저장됩니다.

```powershell
'{"provider":"ollama","session":"sse-smoke","prompt":"List the numbers from 1 to 30."}' | curl.exe -N -i -H "Content-Type: application/json" --data-binary '@-' http://127.0.0.1:8000/api/chat/stream
curl.exe -X POST http://127.0.0.1:8000/api/chat/stream/요청ID/cancel
```

- 본문은 POST /api/chat과 같습니다. 프레임은 `data: <한 줄 JSON>` 뒤에 빈 행이 붙으며 연결은 종료 이벤트 후 닫힙니다.
- 요청 ID는 X-Request-ID 헤더와 모든 이벤트의 request_id에 있습니다. DB와 로그에서도 같은 번호를 사용합니다.
- 시작 전 거절은 HTTP 코드로 반환합니다. 400 Ollama 외 제공자, 409 같은 방에서 생성 중, 422 입력 형식, 503 모델 미설정.
  헤더 전송 후의 오류(없는 프로젝트, 입력 한도, 모델 오류)는 HTTP 200 안의 ERROR 이벤트로 전달합니다.
- 취소 응답은 202 접수, 404 진행 중이 아닌 요청, 409 이미 저장·종료 처리 중입니다. 최종 결과는 스트림의 종료 이벤트로 확인합니다.
- 클라이언트가 연결을 끊으면 생성을 중단합니다. 브라우저는 EventSource 대신 fetch 스트림을 사용하세요.

### 사전 로딩과 유지 시간

```powershell
.\.venv\Scripts\python.exe main.py --preload
.\.venv\Scripts\python.exe main.py --serve --preload
.\.venv\Scripts\python.exe benchmark.py
```

첫 명령은 실행 중인 Ollama에 빈 대화로 모델 로딩만 요청합니다. 둘째는 로딩 후 API 서버를 엽니다.
마지막 명령은 임시 DB에서 준비 요청을 제외하고 같은 질문을 일반과 스트리밍 각각 4번씩 실행합니다.
실제 운영 대화에는 남지 않으며, 같은 모델을 사용 중인 다른 프로그램의 부하에 따라 수치가 달라집니다.

.env의 RA_KEEP_ALIVE 기본값은 10m입니다. 예를 들어 30m는 30분, 0은 요청 후 즉시 해제,
-1은 무기한 유지 요청입니다. 0과 사전 로딩은 함께 사용할 수 없습니다.
사전 로딩은 선택 사항이며 모델 유지 중에는 RAM과 GPU 메모리를 사용합니다.

### 요청 기록

- GET /api/engine/runs?mode=stream 또는 mode=normal 으로 상태와 성능을 확인합니다.
  mode를 생략하면 양쪽 모두 표시합니다. limit 기본값은 20입니다.
- GET /api/engine/runs/{request_id}/partial 은 취소, 실패, 비정상 종료 시 남은 답변만 반환합니다.
- POST /api/engine/preload 로 API 서버에서 직접 로딩할 수도 있습니다.

generation_runs는 컨텍스트 구성이 끝난 요청부터 기록합니다. PENDING → GENERATING 이후
COMPLETED, CANCELLED, FAILED 중 하나로 종료합니다. 정상 완료는 메시지와 한 트랜잭션으로 저장됩니다.
첫 조각과 이후 추가 조각 수신 시 약 2초 간격으로 중간 저장합니다. 비정상 종료 후 DB 초기화 때
소유 프로세스 종료가 확인되면 INTERRUPTED로 표시합니다. 자동 재생성은 하지 않으며 마지막 저장 이후 조각은 유실될 수 있습니다.
DB와 백업에는 부분 답변이 평문으로 남습니다. 로그 보관 기한은 DB에는 적용되지 않습니다.

first_token_ms는 스트리밍 첫 본문까지 걸린 시간이며 일반 요청은 null입니다.
total_duration_ms는 엔진 진입부터 최종 상태 기록 시점까지이며 최종 커밋과 화면 표시 시간은 제외됩니다.
load_ms, prompt_eval_ms, generation_ms, prompt_tokens_per_second, tokens_per_second는 Ollama 보고값을 사용합니다.
제공되지 않은 값은 null입니다. 벤치마크 전체 시간은 호출 전부터 반환까지 별도로 측정합니다.

## 프로젝트 파일 참고 (키워드 RAG)

채팅 창의 프로젝트 목록에서 프로젝트를 고르거나 폴더 추가로 새 폴더를 등록합니다. 선택하면 파일을 색인하고,
이후 질문마다 바뀐 파일을 자동으로 다시 읽어 관련 부분을 AI에 전달합니다. 답변 아래에 참고한 파일과 줄 번호가 표시됩니다.
프로젝트별 대화방은 일반 대화와 분리됩니다. 일반 대화에서는 파일을 참고하지 않습니다.

```powershell
.\.venv\Scripts\python.exe main.py --index "R:\project\내프로젝트"
.\.venv\Scripts\python.exe main.py --stream --project-id 1 --session demo "로그인 처리는 어디에 있어?"
```

- 대상은 소스 코드와 텍스트 문서(.py .cs .js .ts .java .html .css .sql .json .yaml .md .txt 등)입니다. 추가로 텍스트 PDF, DOCX, HWPX, Windows HWP 5.x 본문을 지원합니다.
- 숨김 파일과 폴더(.env, .git, .venv), node_modules, 빌드 폴더, 이름에 secret·password·credential이 있는 파일, 512 KiB 초과 일반 파일 및 10 MiB 초과 PDF·DOCX·HWPX·HWP 파일은 제외합니다.
  파일 안에 적힌 비밀번호까지 찾아내지는 않습니다. 추가 제외 규칙은 프로젝트 루트의 .gitignore와 .raignore에 적습니다(! 예외 규칙은 미지원).
- 프로젝트당 최대 3,000개, 20MB까지 색인합니다. 초과분은 제외하고 화면에 알립니다.
- 색인한 파일 내용은 data/ra_free.db와 백업에 평문으로 저장됩니다. 외부 AI 제공자에는 전달하지 않습니다.
- 같은 낱말을 찾는 방식입니다. "로그인"으로 login만 있는 코드를 찾지 못할 수 있으니 함수명이나 파일명을 함께 적으세요.
- 한 번에 최대 5개 조각만 전달하므로 프로젝트 전체 분석에는 적합하지 않습니다. 중요한 답변은 표시된 파일에서 확인하세요.
- 참고한 파일 표시는 답변 직후에만 보이며 대화를 다시 열면 표시되지 않습니다.

| 경로 | 사용법 |
|---|---|
| GET /api/projects | 프로젝트 ID, 색인된 파일과 조각 수 |
| POST /api/projects | `{"path":"R:\\project\\demo"}` 등록과 색인 |
| POST /api/projects/{id}/index | 변경된 파일 다시 색인 |
| GET /api/projects/{id}/search?q= | AI 호출 없이 선택될 조각 확인 |
| DELETE /api/projects/{id}/index | 저장된 파일 내용 삭제. 대화는 유지 |

채팅 요청의 project_id로 사용합니다. 출처는 POST /api/chat의 sources, 스트리밍은 CONTEXT_READY 이벤트의 sources에 있습니다.

## 실행 기록

프로젝트의 logs 폴더에 로컬 날짜별 UTF-8 JSON 한 줄 형식으로 저장합니다.
app-YYYY-MM-DD.log는 요청 시작과 정상 처리 단계, error-YYYY-MM-DD.log는 오류 발생 시 생성됩니다.
실패한 요청의 시작과 성공한 중간 단계는 일반 로그에 남습니다. 같은 request_id로 함께 조회하세요.
EXE 대화 화면(또는 오류 창)과 HTTP 응답의 X-Request-ID 헤더에서 번호를 확인할 수 있습니다.
한 요청에 모델 오류와 HTTP 오류 등 여러 줄이 기록될 수 있습니다.

| 분류 | 확인할 내용 |
|---|---|
| PYTHON_START, DESKTOP_BRIDGE | 가상환경 실행 파일, Python 모듈 및 창 통신 |
| MODEL_CONNECTION, OLLAMA_START, MODEL_TIMEOUT | Ollama 실행 상태, 연결, 응답 지연 |
| MODEL_AUTH, MODEL_RATE_LIMIT, MODEL_NOT_FOUND | 인증, 요청 한도, 모델 이름 |
| STREAM_CONNECTION, STREAM_TIMEOUT, STREAM_INTERRUPTED | 스트리밍 연결, 응답 지연, 중간 끊김 |
| STREAM_MODEL, STREAM_INVALID_RESPONSE, PRELOAD_FAILED | 모델 생성 오류, 응답 형식, 사전 로딩 |
| MODEL_HTTP, MODEL_RESPONSE | 모델 서버 상태 코드 또는 응답 형식 |
| DATABASE | DB 연결과 저장 단계 |
| CONTEXT_LIMIT, CONFIG_OR_INPUT, LOOKUP | 입력 분량, 환경 설정, 조회 대상 |
| HTTP_숫자 | API 요청 결과 코드 |

질문, 답변, 대화방 이름, 키, 요청 본문, 예외 메시지 원문은 진단 파일에서 제외합니다.
기존 SQLite 대화 이력과 백업은 별도로 유지됩니다. Python 기록 시 오늘 포함 최근 30일분만 유지합니다.
로그 기록 권한이 없으면 실행을 계속하지만 파일이 남지 않을 수 있습니다.

## Windows 채팅 창

프로젝트 루트의 **RA-Free.exe**를 더블클릭합니다. 서버 실행 없이 로컬 Ollama와 일반 대화방을 사용합니다.
대화방 이름을 입력하고 열기를 누르거나 새 대화를 선택하세요. Enter로 보내고 Shift+Enter로 줄을 바꿉니다.
창이 먼저 열리고 상단에 Ollama 준비 중 → 모델 로딩 중 → 준비 완료가 표시됩니다. 준비 중에도 질문을 보낼 수 있습니다.
RA_KEEP_ALIVE=0이면 사전 로딩을 생략합니다. 준비에 실패하면 다시 준비 버튼을 누르세요.
답변은 생성되는 즉시 이어서 표시됩니다. 생성 중에는 보내기가 중지 버튼으로 바뀌며 첫 답변 전에도 중지할 수 있습니다.
중단하거나 실패한 질문은 입력창으로 돌아오고 다음 대화에 포함되지 않습니다. 저장이 시작된 뒤 누른 중지는 적용되지 않습니다.
위로 스크롤해 읽는 동안에는 위치를 유지하고, 맨 아래에 있을 때만 새 내용을 따라갑니다.
완료 후 토큰 수, tok/s, 로딩 시간, 첫 응답 시간을 표시합니다. 첫 응답의 앞 수치는 엔진 기준이고
괄호 안은 보내기부터 화면 수신까지이며 Python 시작 시간을 포함합니다. 모델이 제공하지 않은 값은 —입니다.
입력창 위의 불투명도 막대로 창을 50~100%로 조절합니다. 기본값은 95%이며 data/desktop-opacity.txt에 저장되어 다음 실행에도 유지됩니다.
답변 복사는 마지막 답변을 복사하고 로그 폴더는 logs를 엽니다. 오류 코드와 추적 번호는 대화 화면에 표시됩니다.
생성 중 창을 닫으면 해당 요청만 취소합니다. Ollama와 다른 창은 계속 실행됩니다.
목록은 최근 200개 대화방 중 현재 모델의 일반 대화방을 표시하며 대화 이력은 최근 100쌍까지 표시합니다.
실행 파일은 이 폴더의 .venv, .env, Python 소스와 SQLite DB를 사용합니다. 바탕화면에는 바로 가기를 만드세요.
Windows 화면 소스는 desktop/Chat.cs에 있습니다. 재빌드 시 앱을 종료한 뒤 프로젝트 루트에서 다음 명령을 실행합니다.

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /out:RA-Free.exe desktop\Chat.cs desktop\ProjectManager.cs
```

## 명령줄 사용

프로젝트 루트에서 실행합니다. 처음 설치하는 방법은 [README](../README.md#빠른-시작)를 참고하세요.

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

.env에 한 줄에 하나씩 KEY=value 형식으로 입력합니다. 프로세스 환경 변수가 우선합니다.
로컬은 127.0.0.1 포트 11434의 Ollama에서 실행 가능한 모델 이름을 OLLAMA_MODEL에 입력합니다.
외부 서비스는 .env.example에서 해당 제공자의 모델 ID와 키를 설정합니다.
OpenAI는 Chat Completions 호환 모델을 사용합니다. Gemini 모델 ID는 models/ 접두사를 제외합니다.

```powershell
.\.venv\Scripts\python.exe main.py --provider ollama --session demo "파이썬 예제 작성해줘"
.\.venv\Scripts\python.exe main.py --provider openai --session demo "테스트 코드 예제를 보여줘"
```

기본값은 ollama입니다. 외부 제공자를 선택하면 질문과 같은 제공자·모델·세션의 최근 10회 대화가 전송되며 비용이 발생할 수 있습니다.
자동 전환은 없습니다. 성공한 대화는 data/ra_free.db에 평문으로 저장합니다.

## SQLite 관리

프로젝트 루트에서 실행합니다. 초기화는 Alembic 변경 사항을 반영하고 기본 데이터를 등록합니다.
기존 sessions.db가 있는 다른 설치본에서는 자동 이관되지 않습니다.

```powershell
.\.venv\Scripts\python.exe -m ra_free.database init
.\.venv\Scripts\python.exe -m ra_free.database backup
.\.venv\Scripts\python.exe -m ra_free.database restore data/backups/백업파일명.db data/restored.db
```

백업도 평문입니다. 복원은 새 파일로만 가능합니다. 운영 파일을 교체하려면 서버와 CLI를 종료하고
기존 파일을 보존한 상태에서 검증한 복원본을 data/ra_free.db로 배치합니다.
모델 선택은 환경 설정을 따릅니다. 설정 테이블의 history_turns가 최근 대화 수를 결정합니다.

## 로컬 FastAPI 서버

새 환경에서는 `.\.venv\Scripts\python.exe -m pip install ".[web,test]"`로 웹 및 테스트 의존성을 설치합니다.
프로젝트 루트에서 아래 명령으로 시작하고 Ctrl+C로 종료합니다.

```powershell
.\.venv\Scripts\python.exe main.py --serve
```

http://127.0.0.1:8000/docs 에서 요청을 시험할 수 있습니다. 인증이 없는 개인용 서버이므로 외부에 공개하지 마세요.
GET /api/health는 서버 상태, GET /api/models는 설정 유무를 반환합니다. 모델 연결 여부는 별도입니다.
POST /api/chat은 제공자를 명시해야 하며 응답 생성이 끝나면 결과를 반환합니다.

```json
{"provider":"ollama","session":"demo","prompt":"안녕하세요"}
```

GET /api/sessions 결과의 provider, model, session을 GET /api/history 쿼리 인자로 사용합니다.
두 조회 모두 limit과 offset을 지원하며 기록은 최신 페이지부터 페이지 안에서 시간순으로 표시합니다.

## 로컬 기억 관리

서버를 시작한 후 /docs에서 GET /api/memories/targets로 프로젝트와 로컬 대화방 ID를 확인합니다.
다음 예시 중 하나를 POST /api/memories 본문에 넣습니다. ID는 실제 조회값으로 바꾸세요.

```json
{"scope":"user","content":"답변은 한국어로 작성","importance":9}
```
```json
{"scope":"project","project_id":1,"content":"함수와 클래스에 한국어 주석 작성","importance":8}
```
```json
{"scope":"session","session_id":1,"content":"이번 대화의 검토 대상은 백엔드","importance":6}
```

- GET /api/memories?scope=user 로 조회합니다. project와 session은 해당 ID도 전달합니다. q로 본문 검색이 가능합니다.
- PATCH /api/memories/{id}로 content 또는 importance(1~10)를 수정하고 DELETE /api/memories/{id}로 지웁니다.
- POST /api/chat의 project_id, GET /api/history와 /api/sessions의 project_id, CLI의 --project-id로 프로젝트를 지정합니다. 생략하면 일반 대화입니다.
- 개인 범위는 이 DB의 모든 로컬 대화에 적용됩니다. 단일 사용자용이며 계정별 인증은 없습니다. 비밀번호나 API 키를 저장하지 마세요.
- Ollama에는 관련 기억 최대 5개(표시 문구 포함 900바이트), 최근 대화 기본 10쌍과 압축 기록을 예산에 맞춰 전달합니다.
- 장기 기억은 명시적으로 등록합니다. 기억을 삭제해도 기존 채팅과 백업의 내용은 유지됩니다.

## 대화 엔진과 토큰 한도

로컬 서버에서 /docs를 열고 다음 경로로 설정합니다. 변경은 다음 요청부터 적용됩니다.

| 경로 | 사용법 |
|---|---|
| GET /api/engine/limits | 모델 ID와 전체·출력 토큰 한도 확인 |
| PUT /api/engine/limits/{model_id} | `{"context_tokens":4096,"output_tokens":1024}` |
| GET /api/engine/prompts | 저장된 로컬 지침 조회 |
| PUT /api/engine/prompts | `{"scope":"user","content":"예제는 Python으로 작성하세요."}` |
| GET /api/engine/stats | 최근 요청별 예산, 포함 기록 수, 실제 토큰 수, 응답 시간 확인 |

기본 역할 뒤에 로컬 system, user, project, 프로젝트 루트의 RA.md, session 지침을 순서대로 붙입니다.
project와 session은 /api/memories/targets에서 조회한 target_id를 함께 지정합니다. 빈 content로 저장한 지침을 지웁니다.
신뢰하는 프로젝트에서만 RA.md를 사용하세요. 외부 제공자에는 위 로컬 지침, 기억, 압축 기록을 전달하지 않습니다.
모든 제공자에 기본 역할과 현재 질문, 같은 범위의 최근 대화를 전달합니다.
POST /api/chat의 선택 필드 task는 해당 요청에만 덧붙이는 사용자 지시이며 외부 제공자를 선택하면 외부로 전달됩니다.

로컬 입력량은 Qwen3 실측값을 바탕으로 문자 종류별로 추정하며 일반 문서와 코드에서 실제의 약 1.2~1.5배입니다. 외부 제공자는 UTF-8 바이트 수로 계산합니다. 한도는 모델이 실제 지원하는 범위로 지정하세요.
필수 지침과 질문만으로 예산을 넘으면 HTTP 413을 반환합니다. 모델의 실제 사용량 미제공 시 통계는 null입니다.
로컬에서 제외된 과거 대화의 요청·결정·문제·후속 작업을 규칙으로 발췌해 최근 8개까지 유지합니다.
요약은 별도 모델 호출 없이 성공한 대화와 함께 저장되며 원문은 그대로 남습니다.
context_logs의 compressed는 실제 포함된 발췌 수입니다. 사용량과 요약은 일반 대화와 같은 평문 DB에 저장됩니다.

## 의미 검색용 벡터 생성 (준비 중)

`qwen3-embedding:0.6b`로 파일 조각의 벡터를 만들어 저장할 수 있습니다. 아직 채팅 검색에는 연결되지 않았습니다.

```powershell
.\.venv\Scripts\python.exe -m ra_free.rag.embeddings --project-id 1
```

자세한 내용과 이후 계획은 [개발방향.md](../개발방향.md)를 참고하세요.
