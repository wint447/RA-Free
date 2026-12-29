<div align="center">

# RA-Free

**내 PC에서 동작하며, 내 프로젝트의 코드와 문서를 근거로 답하는 개인용 AI 개발 도우미**

<img src="https://img.shields.io/badge/Windows-10%20%2F%2011-5C6570?style=flat-square" alt="Windows">
<img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12">
<img src="https://img.shields.io/badge/Ollama-Qwen3%204B-222222?style=flat-square&logo=ollama&logoColor=white" alt="Ollama Qwen3 4B">
<img src="https://img.shields.io/badge/FastAPI-SSE-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI SSE">
<img src="https://img.shields.io/badge/SQLite-FTS5-003B57?style=flat-square&logo=sqlite&logoColor=white" alt="SQLite FTS5">

[주요 기능](#주요-기능) · [빠른 시작](#빠른-시작) · [사용 방법](#사용-방법) · [구조](#구조) · [로드맵](#로드맵) · [상세 설명서](docs/REFERENCE.md)

<br>

<img src="docs/images/chat.png" width="760" alt="프로젝트 파일을 근거로 답하고 참고한 파일과 줄 번호를 표시하는 RA-Free 채팅 창">

</div>

<br>

## 주요 기능

<table>
  <tr>
    <td width="50%" valign="top">
      <b>프로젝트를 아는 답변</b><br>
      질문과 관련된 파일을 찾아 AI에 전달하고, 참고한 파일과 줄 번호를 함께 보여줍니다.
    </td>
    <td width="50%" valign="top">
      <b>로컬 우선</b><br>
      기본 모델은 내 PC의 Ollama에서 실행됩니다. 프로젝트 파일 내용은 외부 AI로 보내지 않습니다.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>실시간 출력</b><br>
      답변이 생성되는 즉시 표시되며, 첫 답변이 나오기 전에도 중지할 수 있습니다.
    </td>
    <td valign="top">
      <b>기억과 지침</b><br>
      이전 대화, 등록한 기억, 프로젝트별 규칙(<code>RA.md</code>)을 답변에 반영합니다.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <b>Windows 채팅 창</b><br>
      별도 서버를 켜지 않고 EXE로 실행합니다. 답변 복사와 창 투명도 조절을 지원합니다.
    </td>
    <td valign="top">
      <b>CLI와 HTTP API</b><br>
      같은 엔진을 터미널과 FastAPI에서도 사용할 수 있으며, SSE 스트리밍을 제공합니다.
    </td>
  </tr>
</table>

## 빠른 시작

**준비물** &nbsp; Windows 10/11 · [Python 3.12](https://www.python.org/downloads/) · [Ollama](https://ollama.com/download)

```powershell
# 1. 모델과 소스 받기
ollama pull qwen3:4b-instruct
git clone https://github.com/wint447/RA-Free.git
cd RA-Free

# 2. 가상환경과 패키지 설치
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[web,test]"

# 3. 설정 파일 만들기
Copy-Item .env.example .env
notepad .env

# 4. 채팅 창 빌드와 실행
powershell -ExecutionPolicy Bypass -File .\desktop\build.ps1
.\RA-Free.exe
```

3번에서 메모장이 열리면 모델 이름을 입력하고 저장합니다.

```ini
OLLAMA_MODEL=qwen3:4b-instruct
```

> [!NOTE]
> `RA-Free.exe`는 같은 폴더의 `.venv`와 Python 소스를 사용합니다. EXE만 따로 옮기지 말고 바탕화면에는 바로 가기를 만드세요.

## 사용 방법

### 채팅 창

1. `RA-Free.exe`를 열고 상단에 **준비 완료**가 표시되는지 확인합니다.
2. **프로젝트** 목록에서 고르거나 **폴더 추가**로 새 폴더를 등록합니다.
3. 질문을 입력합니다. 파일을 수정하면 다음 질문부터 자동으로 반영됩니다.

| 조작 | 동작 |
|---|---|
| <kbd>Enter</kbd> | 질문 보내기 |
| <kbd>Shift</kbd> + <kbd>Enter</kbd> | 줄바꿈 |
| `/model` | 설치된 모델 목록 보기. `/model 번호` 또는 `/model 이름`으로 변경, `/model reset`으로 기본값 사용 |
| `/limit` | 현재 모델의 토큰 한도 보기. `/limit 8192 1024`로 전체·답변 한도 변경, `/limit reset`으로 기본값 사용 |
| `/model gemini` | `.env`에 설정한 외부 AI 사용. 질문마다 전송 내용과 예상 비용을 확인 |
| `/cost` | 외부 AI의 오늘·이번 달·모델별 사용량과 추정 비용 보기 |
| `/budget 5` | 외부 AI 월 예산을 5달러로 제한. `/budget off`로 해제 |
| `/tools` | 로컬 모델이 쓰는 계산·날짜·파일 읽기 도구 보기. `/tools off`로 끄고 `/tools on`으로 켬 |
| `/help` | 명령 목록 보기 |
| **중지** | 생성 중인 답변 중단. 중단한 답변은 다음 대화에 포함되지 않음 |
| **일반 대화** 선택 | 파일을 참고하지 않는 대화 |

### 명령줄과 API

```powershell
# 실시간 답변
.\.venv\Scripts\python.exe main.py --stream "파이썬 리스트를 설명해 줘."

# 프로젝트 등록 후 파일을 근거로 질문 (등록 시 출력된 project_id 사용)
.\.venv\Scripts\python.exe main.py --index "C:\project\demo"
.\.venv\Scripts\python.exe main.py --stream --project-id 1 "로그인 처리는 어디에 있어?"

# 설치된 모델 확인과 변경
.\.venv\Scripts\python.exe main.py --models
.\.venv\Scripts\python.exe main.py --use-model qwen3:4b-instruct

# API 서버 → http://127.0.0.1:8000/docs
.\.venv\Scripts\python.exe main.py --serve
```

<details>
<summary><b>주요 API 경로</b></summary>

<br>

| 경로 | 용도 |
|---|---|
| `POST /api/chat` | 답변을 한 번에 반환 |
| `POST /api/chat/stream` | SSE로 실시간 답변 |
| `POST /api/chat/stream/{request_id}/cancel` | 생성 취소 |
| `GET /api/sessions` · `GET /api/history` | 대화방과 대화 기록 |
| `/api/projects` | 프로젝트 등록, 색인, 검색 확인 |
| `/api/memories` | 기억 등록과 관리 |
| `/api/engine/*` | 토큰 한도, 지침, 실행 통계 |

인증이 없는 개인용 서버이므로 외부에 공개하지 마세요.

</details>

<details>
<summary><b>환경 설정 (.env)</b></summary>

<br>

| 이름 | 설명 | 예시 |
|---|---|---|
| `RA_PROVIDER` | CLI의 기본 제공자 | `ollama` |
| `OLLAMA_MODEL` | 기본 로컬 모델. 채팅 창이나 `--use-model`에서 저장한 선택이 있으면 그 모델을 먼저 사용 | `qwen3:4b-instruct` |
| `RA_KEEP_ALIVE` | 모델을 메모리에 유지할 시간. `0`은 즉시 해제 | `10m` |
| `OPENAI_*` · `ANTHROPIC_*` · `GEMINI_*` | 외부 AI를 직접 선택할 때만 필요 | 비워 둠 |

로컬 모델이 실패해도 외부 AI로 자동 전환하지 않습니다. 외부 AI를 직접 선택하면 질문과 최근 외부 대화가 해당 서비스로 전송되고 비용이 발생할 수 있습니다. 채팅 창, 명령줄, HTTP API 모두 전송 내용을 확인한 뒤에만 보냅니다.

</details>

## 구조

```text
Windows 채팅 창 ─ Python 브리지 ─┐
CLI ─────────────────────────────┼─ 엔진 ─ 컨텍스트 구성 ─ Ollama (Qwen3)
FastAPI / SSE ───────────────────┘   │      지침 · 기억 · 이전 대화 · 파일 검색
                                     └─ SQLite 저장 · 진단 로그
```

<details>
<summary><b>폴더 구성</b></summary>

<br>

```text
RA-Free
├─ desktop/          Windows 채팅 창 (C# WinForms)
├─ desktop_bridge.py 채팅 창과 엔진 연결
├─ main.py           명령줄 실행
├─ ra_free/
│  ├─ core/          컨텍스트, 토큰 계산, 취소 처리
│  ├─ database/      SQLite 모델과 저장
│  ├─ rag/           파일 색인과 검색
│  ├─ engine.py      일반·스트리밍 답변 생성
│  └─ api.py         FastAPI 서버
├─ migrations/       DB 변경 이력 (Alembic)
├─ tests/            자동 테스트
└─ docs/             상세 설명서
```

</details>

<details>
<summary><b>테스트 실행</b></summary>

<br>

```powershell
.\.venv\Scripts\python.exe -W error -m unittest discover -s tests
```

테스트는 임시 DB와 모의 모델을 사용하므로 실제 대화와 Ollama에 영향을 주지 않습니다.

</details>

## 문서로 질문하기

1. 프로젝트 폴더에 PDF, DOCX, HWPX, HWP 파일을 넣습니다. 검색에서 제외할 문서는 먼저 `.raignore`에 등록하세요. 추출한 본문은 로컬 SQLite와 백업에 저장됩니다.
2. **프로젝트 관리 → 변경 파일 재색인**을 누르고 **제외 및 오류**에서 처리하지 못한 파일을 확인합니다. 실패한 문서는 변경되거나 수동 재색인할 때 다시 시도합니다.
3. **벡터 갱신**을 누른 뒤 대화방에서 질문합니다. **대화 출처 → 선택한 원문 보기**는 빈 줄을 정리한 추출문 기준입니다. DOCX와 한글의 편집기 쪽·줄 번호와 다릅니다. PDF는 글자가 있는 쪽의 시작에 쪽 표시를 넣습니다.

문서 한 개는 최대 10 MiB, 프로젝트 전체는 기존 20 MiB, 문서당 추출문은 UTF-8 1 MiB 또는 30,000줄까지입니다. PDF는 최대 500쪽, 추출 시간은 파일당 15초입니다. 표는 셀의 텍스트가 이어질 수 있고 스캔 이미지만 있는 페이지는 빠집니다.

## 프로젝트 관리

프로젝트를 선택하고 **프로젝트 관리**를 엽니다. 일반 대화에서는 이 버튼이 비활성화됩니다.

- **색인 파일**에서 파일별 조각과 저장된 벡터 수를 확인합니다. 파일을 수정했다면 **변경 파일 재색인** 후 **벡터 갱신**을 누릅니다. 저장 개수는 모델 버전 일치 여부를 보장하지 않습니다.
- **제외 및 오류**에서 제외된 경로와 사유를 확인합니다. 읽기 오류는 재색인 직후 확인하세요. 제외된 폴더는 하위 파일을 나열하지 않습니다.
- **대화 출처**에서 현재 대화방의 최근 100개 질문 중 출처가 있는 항목을 확인합니다. 해당 행을 두 번 누르거나 **선택한 원문 보기**를 누르면 답변 당시와 일치하는 파일의 해당 줄이 표시됩니다.

## 대화방에서 참고한 파일 확인

008 적용 후 프로젝트 답변에 전달한 자료의 경로·줄 번호·검색 방식을 함께 저장합니다. 대화방을 다시 열면 당시 파일 전체와 현재 파일을 비교해 원문 일치, 원문 변경, 파일 없음, 확인 불가 중 하나를 표시합니다. 표시된 줄 번호는 답변 당시 기준입니다. 과거 파일 전체를 복구하는 기능은 없습니다.

## 데이터와 제한 사항

- 대화와 색인한 파일 내용은 `data/`의 SQLite DB와 백업에 **암호화 없이** 저장됩니다. `data/`, `logs/`, `.env`는 Git에서 제외됩니다.
- `.env`와 인증 정보로 보이는 파일은 색인에서 제외하지만 모든 비밀값을 찾아내지는 못합니다. 민감한 경로는 `.raignore`에 적으세요.
- 프로젝트 질문은 키워드와 의미 검색을 결합합니다. 로컬 모델 `qwen3-embedding:0.6b`를 설치하고 프로젝트를 선택한 뒤 **벡터 갱신**을 누르세요. 파일 변경 후에도 같은 버튼으로 갱신합니다. 벡터가 없거나 임베딩에 실패하면 키워드 검색을 사용합니다.
- 한 번에 최대 5개의 파일 조각만 참고하므로 프로젝트 전체 분석에는 적합하지 않습니다. 중요한 답변은 표시된 파일에서 확인하세요.
- 텍스트 PDF, Word DOCX, 한글 HWPX 및 Windows용 HWP 5.x 본문을 읽습니다. 구형 DOC, 이미지 OCR, 보호 문서, 레이아웃·그림 복원은 지원하지 않습니다.

## 로드맵

| 단계 | 내용 | 상태 |
|---|---|:---:|
| 로컬 챗봇 | Ollama 연결, 대화 저장, 기억과 지침 | ✅ |
| 실시간 데스크톱 | 스트리밍, 중지, Windows 채팅 창 | ✅ |
| 키워드 RAG | 프로젝트 파일 검색과 출처 표시 | ✅ |
| 하이브리드 RAG | 의미 검색(임베딩) 결합 | ✅ |
| 도구 사용 | 승인 후 파일 수정과 테스트 실행 | 예정 |
| 에이전트 | 계획, 실행, 확인을 반복하는 작업 처리 | 예정 |

## 문서

| 문서 | 내용 |
|---|---|
| [상세 설명서](docs/REFERENCE.md) | 실행 옵션, API, 저장 구조, 오류 분류 |
| [로그 확인 방법](RA-Free_로그_확인방법.txt) | 오류 코드와 추적 번호로 원인 찾기 |
| [개발 방향](개발방향.md) | 세부 계획과 완료 기준 |
