<div align="center">

<img src="docs/images/aipet.png" width="100%" alt="RA-Free AIPet · 바탕화면에서 만나는 나만의 AI 개발 도우미">

**캐릭터를 클릭해 질문하고, 프로젝트에서 찾은 코드를 확인하고, 원하는 변경만 저장하세요.**

[처음 설치](#처음-설치)　·　[AIPet 사용법](#aipet-사용법)　·　[기술 가이드](#기술-가이드)　·　[개발 방향](개발방향.md)

</div>

## AIPet 사용법

**캐릭터 우클릭 → 설정 → 프로젝트 의미 검색**에서 프로젝트를 고르고 **벡터 갱신**을 누르세요. 검색용 모델이 없으면 위의 로컬 AI 모델에서 먼저 받으세요. 프로젝트가 없다면 말풍선의 **+**로 등록하고 설정에서 **다시 검사**를 누릅니다. 갱신 대상을 바꿔도 대화방은 유지됩니다. 첫 갱신 뒤에는 외부에서 파일을 바꿨을 때 다시 실행하면 변경된 조각만 처리합니다. 검색용 모델이 없어도 낱말 검색은 가능합니다.

<details>
<summary><b>내장 모델 저장 위치 및 복구</b></summary>

- 설치판과 포터블판의 **설정 → 로컬 AI 모델**에서 엔진 종류와 모델별 용량을 봅니다. 기존 Ollama를 사용 중이면 경로는 추정값입니다.
- **내장 모델 폴더 선택**은 기존 Ollama를 그대로 두고 선택한 위치 아래에 빈 전용 저장소를 만듭니다. 대화·검색 모델을 별도로 받아야 합니다.
- **저장 위치 변경**은 내장 모델을 새 전용 하위 폴더로 복사하고 해시·크기와 실제 로드를 검증합니다. 전환 전후에 두 복사본이 있으므로 여유 공간을 확인하세요. 이전 폴더와 실패한 로드의 복사본은 자동 삭제하지 않습니다. **기본 위치로**는 경로 설정만 초기화합니다.
- **검사·복구**는 추천 모델의 손상 파일을 격리하고 누락된 조각을 다시 받습니다. 인터넷 연결과 여유 공간이 필요합니다. **삭제** 후에는 같은 설정에서 다시 받을 수 있습니다. **미완료 파일 정리**는 중단된 모든 내장 모델 다운로드의 이어받기 정보를 지웁니다.
- 다른 드라이브에 따로 저장한 모델은 앱 제거 후에도 남습니다. 포터블판을 다른 PC로 옮길 때 해당 드라이브가 없으면 **기본 위치로**를 선택하세요.

</details>

**설정 → 연결 진단 → 보고서**에서 앱 버전과 설치 형태, 항목별 상태를 미리 보고 텍스트 파일로 저장합니다. 대화 내용과 파일 경로는 포함하지 않습니다.

환경 구성이 끝났다면 프로젝트 폴더에서 **AIPet.exe**를 실행하세요. 캐릭터를 원하는 위치에 끌어 놓고 클릭하면 말풍선이 열립니다. 파일 작업을 시작하려면 **프로젝트 → +**로 작업 폴더를 추가하세요.

| 하고 싶은 일 | 말풍선에 입력할 예시 |
| --- | --- |
| 코드 위치 확인 | 로그인 실패 문구는 어디서 출력하나요? |
| 새 글 저장 | 겨울에 내리는 눈에 대한 글을 docs/winter.txt로 써줘 |
| 오류 수정 | 로그인 실패 문구가 두 번 나오는 문제를 고쳐줘 |
| 특정 줄 변경 | `src/hello.py 2줄을 인사말 출력으로 바꿔줘` |

**수정할 위치를 몰라도 됩니다.** 후보의 경로와 원문을 보고 한 구간을 선택하세요. 변경 전후를 비교하고 저장을 승인하면 파일에 반영됩니다. 검증 실행은 따로 승인합니다.

<details>
<summary><b>캐릭터 설정 · 파일 작업 · 확대 창 단축키</b></summary>

- **이동과 산책**　드래그한 위치는 다시 실행해도 유지됩니다. 우클릭 메뉴에서 산책, 자리 고정, 숨기기를 선택하세요. 숨긴 캐릭터는 알림 영역 아이콘을 더블클릭하면 돌아옵니다.
- **대화와 설정**　클릭하거나 Esc를 눌러 말풍선을 접습니다. 답변이 끝나면 캐릭터에 ✓가 표시됩니다. 대화는 `AIPet` 방에 저장되고 **초기화**하면 새 방이 열립니다. 말풍선에서 로컬 모델을 받거나 선택하고 설정에서 크기와 연결 상태를 확인하세요.
- **기억 관리**　우클릭 메뉴에서 이전 대화를 이어 열거나 지우고, 늘 참고할 기억을 추가합니다. 프로젝트를 목록에서 빼면 대화와 색인만 지워지고 실제 폴더는 그대로입니다. 전에 만든 DB 백업의 내용은 지워지지 않습니다.
- **파일 생성**　“눈에 대한 글을 txt 파일로 작성해줘”라고 하면 `눈.txt`를 제안합니다. 경로와 본문을 차례로 승인하며 기존 파일은 덮어쓰지 않습니다.
- **자동 탐색**　`/fix retry_count 값을 732로 변경`처럼 요청할 수 있습니다. 한 번에 한 파일에서 최대 30줄을 선택합니다. 원본이 바뀌면 다시 탐색하세요.
- **개인 스킨**　기본 캐릭터 대신 원하는 투명 PNG를 사용할 수 있습니다. 우클릭 메뉴의 **캐릭터 바꾸기**를 누르면 넣을 폴더가 열립니다. `data/skins/AIPet.png`로 저장하고 다시 누르세요.

말풍선 답변 아래 **크게 보기**를 누르면 상단 목록에서 답변 원문, 코드 블록별 내용, 출처 목록과 해당 줄을 선택할 수 있습니다. 코드 블록은 들여쓰기를 유지하고 마크다운 구분 기호는 제외합니다. 출처는 답변 당시와 같은 파일일 때만 원문을 표시합니다. 검증 출력은 **검증 결과 보기**로 엽니다.

- **Ctrl + F**로 현재 항목을 검색합니다. Enter는 다음 일치 항목, Shift + Enter는 이전 일치 항목으로 이동합니다.
- **전체 복사**는 현재 선택한 항목만 복사합니다. 원하는 영역을 드래그한 뒤 **선택 복사**를 눌러 일부만 복사할 수도 있습니다.
- **가− / 가+**로 글자 크기를 바꾸고 자동 줄바꿈을 켜거나 끕니다. Esc를 누르면 확대 창이 닫힙니다.

</details>

## 처음 설치

Windows 10·11에서 Python 3.12와 Ollama를 사용합니다. 대화와 기억은 SQLite 또는 PostgreSQL에 저장합니다. 두 앱은 같은 Python 엔진을 사용하며 각각 실행할 수 있습니다.

<details>
<summary><b>01　환경 설치부터 AIPet 실행까지</b></summary>

처음 한 번만 아래 순서대로 진행합니다. 명령은 모두 **PowerShell**에서 실행합니다.

### 1. 프로그램 설치

```powershell
winget install -e --id Git.Git
winget install -e --id Python.Python.3.12
winget install -e --id Ollama.Ollama
```

이미 설치한 항목은 건너뜁니다. 설치 후 PowerShell을 **새로 열어야** 명령을 인식합니다. 직접 받으려면 [Python](https://www.python.org/downloads/)과 [Ollama](https://ollama.com/download) 공식 페이지를 이용하세요.

### 2. Ollama 모델 받기

```powershell
ollama pull qwen3:4b-instruct      # 채팅용 (약 2.5GB)
ollama pull qwen3-embedding:0.6b   # 파일 의미 검색용 (약 0.6GB)
ollama list                        # 두 모델이 보이면 완료
```

연결 오류가 나오면 시작 메뉴에서 Ollama를 실행한 뒤 다시 시도하세요. 검색용 모델이 없으면 키워드 검색만 사용합니다.

### 3. 소스와 Python 패키지

```powershell
git clone https://github.com/wint447/RA-Free.git
cd RA-Free
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[web,test,postgres]"
Copy-Item .env.example .env
```

`.venv`는 만든 PC에서만 동작합니다. 다른 PC로 옮길 때는 복사하지 말고 새로 만드세요.

### 4. DB 구성

둘 중 하나를 고릅니다. 두 DB의 데이터는 서로 옮겨지거나 동기화되지 않습니다.

| | SQLite | PostgreSQL |
|---|---|---|
| 추가 설치 | 없음 | 15 또는 16 |
| 추천 | 간단히 혼자 사용 | DB를 직접 관리하고 조회할 때 |
| `.env` | `DB_BACKEND=sqlite` | `DB_BACKEND=postgresql` (`.env.example`의 기본값) |

**SQLite** — `.env`에서 `DB_BACKEND=sqlite`로 바꾸면 끝입니다. 처음 실행할 때 `data/ra_free.db`가 만들어집니다.

**PostgreSQL** — 설치 화면에서 정한 `postgres` 계정의 비밀번호를 기억해 두세요.

```powershell
winget install -e --id PostgreSQL.PostgreSQL.16 --interactive
```

`docs/sql/schema.sql`의 `INSERT INTO projects` 줄에 있는 경로를 내 RA-Free 폴더로 바꿉니다. 작은따옴표 안의 `\`는 `\\`로 두 번 씁니다. 그다음 RA-Free 폴더에서 DB와 테이블을 만듭니다. 비밀번호는 명령마다 입력합니다.

```powershell
$pg = 'C:\Program Files\PostgreSQL\16\bin'
$env:PGCLIENTENCODING = 'UTF8'
& "$pg\createdb.exe" -h localhost -p 5432 -U postgres -T template0 -E UTF8 "RA-Free"
& "$pg\psql.exe" -X -h localhost -p 5432 -U postgres -d "RA-Free" -v ON_ERROR_STOP=1 -f .\docs\sql\schema.sql
```

`RA-Free PostgreSQL checks passed`와 `22`가 나오면 완료입니다. **새 DB에 한 번만** 실행하세요. pgAdmin을 쓰는 방법은 [PostgreSQL 구축](docs/PostgreSQL-구축.md)에 있습니다.

### 5. 설정 파일

```powershell
notepad .env
```

```ini
OLLAMA_MODEL=qwen3:4b-instruct

# SQLite를 골랐으면 아래 한 줄만 sqlite로 바꿉니다.
DB_BACKEND=postgresql
DB_HOST=localhost
DB_PORT=5432
DB_NAME=RA-Free
DB_SCHEMA=public
DB_USER=postgres
DB_PASSWORD=설치할 때 정한 비밀번호
```

`.env`에는 비밀번호와 API 키가 평문으로 저장됩니다. Git에는 올라가지 않으니 다른 곳에 공유하지 마세요.

### 6. 확인하고 실행

```powershell
.\.venv\Scripts\python.exe -m ra_free.database init   # DB 연결과 초기화
.\.venv\Scripts\python.exe main.py --models           # Ollama 연결과 모델 확인
powershell -ExecutionPolicy Bypass -File .\desktop\build-aipet.ps1
.\AIPet.exe
```

캐릭터를 클릭하고 **프로젝트**에서 작업 폴더를 선택합니다.

<details>
<summary><b>설치가 안 될 때</b></summary>

<br>

| 증상 | 확인할 것 |
|---|---|
| `py`, `ollama` 명령을 찾을 수 없음 | PowerShell을 새로 열기 |
| `OLLAMA_MODEL 설정이 필요합니다` | `.env`에 모델 이름 입력 |
| Ollama에 연결할 수 없음 | Ollama 실행 후 `ollama list` 확인 |
| `.venv`가 있는데 Python 연결 실패 | `.venv`를 만든 Python이 삭제된 경우. `.venv\pyvenv.cfg`의 `home`을 설치된 Python 3.12 폴더로 변경 |
| DB 연결 실패 | `python.exe -m ra_free.database.postgres`로 확인. PostgreSQL 서비스 실행 여부, 포트, 비밀번호 점검 |
| `이미 프로젝트 테이블이 있습니다` | 이미 구축한 DB이므로 `schema.sql`을 다시 실행하지 않음 |
| `.env`의 모델을 바꿔도 그대로임 | 채팅 창에서 `/model reset` 입력 후 다시 열기 |

DB 백업은 `.\.venv\Scripts\python.exe -m ra_free.database backup`이며 `data/backups`에 저장됩니다.

</details>

> [!NOTE]
> 두 실행 파일은 같은 폴더의 `.venv`와 Python 소스를 사용합니다. EXE만 따로 옮기지 말고 바탕화면에는 바로 가기를 만드세요.

</details>

<details>
<summary><b>02　외부 AI와 프로젝트 관리용 RA-Free 채팅 창 (선택)</b></summary>

```powershell
powershell -ExecutionPolicy Bypass -File .\desktop\build.ps1
.\RA-Free.exe
```

외부 AI를 선택하거나 프로젝트의 **벡터 갱신**을 실행할 때 사용합니다. AIPet은 로컬 모델로 대화합니다.

<img src="docs/images/chat.png" width="760" alt="RA-Free 채팅 창과 참고한 파일 목록">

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
| `/run` · `/diagnose` | 검증 명령 목록 · 최근 실패를 로컬 모델로 분석 |
| `/undo` · `/undo 번호` | 복원 후보 조회 · 지정한 변경안의 원본을 검토 후 복원 |
| `/check 번호` · `/apply 번호` | 원본 검사 · 변경안 확인 후 저장 |
| `/tools` | 로컬 모델이 쓰는 계산·날짜·파일 읽기·변경 미리보기 도구 보기. `/tools off`로 끄고 `/tools on`으로 켬 |
| `/help` | 명령 목록 보기 |
| **중지** | 생성 중인 답변 중단. 중단한 답변은 다음 대화에 포함되지 않음 |
| **일반 대화** 선택 | 파일을 참고하지 않는 대화 |

</details>

<details>
<summary><b>03　다른 PC에 줄 AIPet 만들기 (선택)</b></summary>

Python과 소스 없이 실행되는 배포 파일을 `dist`에 만듭니다. 출력 폴더를 바꾸려면 PowerShell에서 먼저 `$env:AIPET_DIST = Join-Path $PWD 'build\release'`를 지정합니다. 화면 코드나 버전, 아이콘을 고쳤다면 `AIPet.exe`를 먼저 빌드하세요.

```powershell
# 설치 파일: AIPet-Setup-버전.exe
.\.venv\Scripts\python.exe packaging\build.py --mode installed
# 설치하지 않고 쓰는 압축 파일: AIPet-버전-portable.zip
.\.venv\Scripts\python.exe packaging\build.py
```

배포 시 본체와 같은 이름의 `.sha256` 파일을 함께 확인하세요. `Get-FileHash` 결과를 신뢰할 수 있는 원본 해시와 비교합니다. 패키지의 `COMPONENTS.txt`에 구성품과 고지문 경로가 있습니다. 무인 설치 종료 코드 `5`는 프로그램 복사는 끝났지만 Windows 등록이 실패했다는 뜻입니다. 권한 확인 후 같은 위치에 다시 설치하세요.

| | 설치 파일 | 포터블 |
|---|---|---|
| 시작 | 설치 후 시작 메뉴 | 압축을 풀고 `AIPet.exe` 실행 |
| 대화와 설정 | `%LOCALAPPDATA%\AIPet` | 압축을 푼 폴더의 `data` |
| 새 버전 | 새 설치 파일 실행. 백업 후 교체 | `data`를 새 폴더로 옮김 |
| 제거 | Windows 앱 목록. 대화 보존 여부 선택 | 폴더 삭제 |

관리자 권한은 필요 없습니다. 설치할 때 쓰던 포터블판의 대화를 가져올 수 있고, 업데이트 뒤에는 앱 목록의 AIPet 제거 화면에서 이전 버전으로 되돌릴 수 있습니다. Ollama는 배포 파일에 들어 있어 따로 설치하지 않아도 됩니다. 이미 설치된 Ollama가 있으면 그것을 사용합니다. AI 모델(약 2.5GB)은 처음 실행할 때 PC 사양, 남은 공간과 저장 위치를 확인한 뒤 시작하기를 누르면 받습니다. 내 `.env`, 대화, 개인 스킨은 들어가지 않습니다.

</details>

## 기술 가이드

<details>
<summary><b>프로젝트 검색 · 문서 출처 · 데이터 관리</b></summary>

## 문서로 질문하기

1. 프로젝트 폴더에 PDF, DOCX, HWPX, HWP 파일을 넣습니다. 검색에서 제외할 문서는 먼저 `.raignore`에 등록하세요. 추출한 본문은 설정한 DB와 백업에 저장됩니다.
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

- 대화와 색인한 파일 내용은 `data/`의 SQLite DB 또는 PostgreSQL과 백업에 **암호화 없이** 저장됩니다. `data/`, `logs/`, `.env`는 Git에서 제외됩니다.
- `.env`와 인증 정보로 보이는 파일은 색인에서 제외하지만 모든 비밀값을 찾아내지는 못합니다. 민감한 경로는 `.raignore`에 적으세요.
- 프로젝트 질문은 키워드와 의미 검색을 결합합니다. 로컬 모델 `qwen3-embedding:0.6b`를 설치하고 프로젝트를 선택한 뒤 **벡터 갱신**을 누르세요. 파일 변경 후에도 같은 버튼으로 갱신합니다. 벡터가 없거나 임베딩에 실패하면 키워드 검색을 사용합니다.
- 한 번에 최대 5개의 파일 조각만 참고하므로 프로젝트 전체 분석에는 적합하지 않습니다. 중요한 답변은 표시된 파일에서 확인하세요.
- 텍스트 PDF, Word DOCX, 한글 HWPX 및 Windows용 HWP 5.x 본문을 읽습니다. 구형 DOC, 이미지 OCR, 보호 문서, 레이아웃·그림 복원은 지원하지 않습니다.

</details>

<details>
<summary><b>파일 변경 · 검증 · 복원</b></summary>

### 프로젝트 검증

프로젝트 루트를 선택하고 EXE 채팅창에 `/run`을 입력한다. 파일 저장과 복원 창에서 **unittest 실행 승인 창 열기**를 선택해도 된다. 파일 승인과 실행 승인은 별개다. 명령의 작업 폴더, 실행 파일, 인자, 예상 영향을 확인하고 **예**를 눌러야 시작한다. 승인은 5분간 유효하다.

| 명령 | 작업 |
|---|---|
| `/run test` | tests 폴더에서 unittest 자동 탐색 |
| `/run pytest` | 설치된 pytest 실행 |
| `/run check` | compileall 문법 검사와 바이트코드 생성 |
| `/run build` | 설치된 pip와 빌드 백엔드를 사용해 dist에 Python 휠 생성 |
| `/run desktop` | RA-Free 저장소 루트에서 Windows C# 앱을 build/RA-Free-check.exe에 컴파일 |
| `/diagnose` | 같은 프로젝트의 최근 실패 출력 끝부분을 로컬 Ollama에서 분석 |

프로젝트의 .venv Python을 우선하고 없으면 RA-Free의 Python을 사용한다. 셸과 자유 입력 명령은 지원하지 않는다. 실행한 프로젝트 코드는 사용자 권한으로 파일과 네트워크에 접근할 수 있으므로 신뢰하는 프로젝트만 승인한다. 테스트·빌드 도구는 별도로 설치되어 있어야 하며 자동 설치하지 않는다.

실행 시간은 120초, 표준 출력과 오류의 합계는 64 KiB로 제한한다. **중지**로 실행을 취소할 수 있다. 테스트 0건, 오류, 제한 초과는 성공으로 처리하지 않는다. 출력은 화면에만 표시하고 RA-Free 대화 DB와 진단 로그에 저장하지 않는다. 일부 인증 정보와 경로를 가리지만 프로젝트 코드 자체의 로그나 파일 접근은 제한하지 않는다. `/tools off` 또는 `/tools off suggest_check`로 명령 실행을 끌 수 있다.

### 변경 미리보기 사용법

프로젝트와 도구 호출을 지원하는 로컬 모델을 선택하고 도구를 켠다. 예를 들어 "dispatch.py 2줄의 731을 732로 바꾸는 변경안을 preview_edit 도구로 미리 보여줘"라고 요청한다. 실제 파일과 줄 번호로 바꿔서 사용한다.

채팅에 **변경 미리보기 (저장 안 함)** 표시와 함께 빨간 줄은 삭제, 초록 줄은 추가로 나타난다. 한 번에 기존 파일 한 곳에서 최대 200줄을 교체하거나 삭제할 수 있다. 한 줄 교체에서 새 줄의 앞 공백이 생략되면 원래 들여쓰기를 유지한다. 비교 결과는 실시간 화면에서만 볼 수 있다. 모델이 도구를 호출하지 않으면 비교 화면은 나오지 않는다.

- `/tools off`는 새 질문에서 자동 프로젝트 검색과 줄 지정 조회도 끈다. 기존 대화 내용은 유지한다.
- `read_file`을 끄면 줄 지정 조회와 변경 미리보기가 차단된다. 일반 검색은 `search_files`로 별도 제어한다.

### 원본 충돌 검사

미리보기 아래에 변경안 #23이 표시됐다면 같은 프로젝트에서 `/check 23`을 입력한다. AI 호출이나 재색인 없이 현재 파일 전체의 SHA-256을 비교한다. 줄바꿈이나 인코딩만 바뀌어도 변경으로 판정한다.

- 원본 일치는 검사 시점에만 유효하며 파일을 저장하거나 승인을 기록하지 않는다.
- 원본이 바뀌면 새 변경안을 만든다. 파일이 이동했거나 접근이 차단됐다면 경로와 도구 설정을 확인한다.
- 17-2 이전 변경안은 기준 해시가 없어 새 미리보기가 필요하다.

### 승인하고 저장하기

1. EXE에서 프로젝트와 로컬 모델을 선택하고 “sample.txt의 2번째 줄만 count = 732로 변경 미리보기”처럼 요청한다. 파일명과 줄 번호를 한 구간만 명시하면 도구가 제안한 원본 범위와 정확히 일치하는지 검사한다.
2. 변경안 #23이면 `/apply 23`을 입력한다. 승인 창에서 파일의 전체 경로, 인코딩, 삭제와 추가 내용을 검토한다. 취소하거나 창을 닫으면 원본을 유지한다.
3. **승인하고 저장**을 누르면 원본을 다시 검사하고 `data/backups/edits/`에 백업한 후 교체한다. 검토 번호는 10분간 한 번만 유효하다. 실패했거나 앱을 다시 시작했다면 새 미리보기를 만든다.

현재 한 번에 기존 텍스트 파일 한 구간을 처리한다. 백업은 원문이므로 접근에 주의한다. 저장 후 해당 파일을 재색인한다.

### 변경안 복원

1. 같은 프로젝트에서 `/undo`를 입력해 최근 복원 후보 30건의 번호와 경로를 확인한다. 앱을 다시 열어도 목록은 유지된다. 17-4 이전 백업은 저장 후 해시가 없어 목록에 포함되지 않는다.
2. `/undo 23`처럼 번호를 입력한다. 승인 창의 빨간 줄은 제거할 현재 내용이고 초록 줄은 되살릴 내용이다. 경로를 확인하고 **승인하고 복원**을 누른다.
3. 현재 파일도 백업한 뒤 변경 직전의 파일 전체를 복원한다. 같은 변경안을 두 번 복원할 수 없다. 같은 파일을 여러 번 변경했다면 가장 최근 변경부터 되돌린다.

저장 이후 직접 수정했거나 백업이 손상되면 복원을 중단한다. 저장과 복원 모두 해당 파일의 키워드 색인을 갱신한다. Qwen3 벡터가 있던 프로젝트는 해당 파일의 임베딩도 로컬에서 갱신한다. 색인 실패 안내가 나오면 파일 상태를 먼저 확인하고 해당 색인을 다시 실행한다.
| 에이전트 | 계획, 실행, 확인을 반복하는 작업 처리 | 예정 |

</details>

<details>
<summary><b>터미널 · FastAPI · 스트리밍</b></summary>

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
| `RA_OLLAMA_PORT` | 이 PC의 Ollama가 기본 포트를 쓰지 않을 때의 포트 | `11434` |
| `OLLAMA_MODEL` | 기본 로컬 모델. 채팅 창이나 `--use-model`에서 저장한 선택이 있으면 그 모델을 먼저 사용 | `qwen3:4b-instruct` |
| `RA_KEEP_ALIVE` | 모델을 메모리에 유지할 시간. `0`은 즉시 해제 | `10m` |
| `DB_BACKEND` | 저장할 DB. `sqlite` 또는 `postgresql` | `postgresql` |
| `DB_HOST` · `DB_PORT` · `DB_NAME` · `DB_USER` · `DB_PASSWORD` | PostgreSQL 접속 정보 | `localhost` · `5432` · `RA-Free` |
| `OPENAI_*` · `ANTHROPIC_*` · `GEMINI_*` | 외부 AI를 직접 선택할 때만 필요. `_MODEL`과 `_API_KEY`를 **둘 다** 입력해야 `/model`에서 선택 가능 | 비워 둠 |

로컬 모델이 실패해도 외부 AI로 자동 전환하지 않습니다. 외부 AI를 직접 선택하면 질문과 최근 외부 대화가 해당 서비스로 전송되고 비용이 발생할 수 있습니다. 채팅 창, 명령줄, HTTP API 모두 전송 내용을 확인한 뒤에만 보냅니다.

</details>

</details>

<details>
<summary><b>엔진 구조와 데이터 흐름</b></summary>

## 구조

```text
Windows 채팅 창 ─ Python 브리지 ─┐
CLI ─────────────────────────────┼─ 엔진 ─ 컨텍스트 구성 ─ Ollama (Qwen3)
FastAPI / SSE ───────────────────┘   │      지침 · 기억 · 이전 대화 · 파일 검색
                                     └─ PostgreSQL 또는 SQLite 저장 · 진단 로그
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
│  ├─ database/      PostgreSQL 및 SQLite 모델과 저장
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

</details>

<details>
<summary><b>Agent 명령과 여러 파일 작업</b></summary>

## 단일 Agent 사용법

[PostgreSQL 설정](docs/PostgreSQL-구축.md)을 확인하고 프로젝트와 로컬 Ollama 모델을 선택합니다.

- /plan sample.txt 2번째 줄 검토 — 읽기 전용 계획
- /agent sample.txt 2번째 줄을 count = 732로 변경하고 테스트 실행 — 계획, 수정안, 검증 명령을 각각 승인합니다.
- /tasks — 최근 작업 목록
- /resume 1 — 중단된 작업 번호로 재개를 요청합니다.

한 번에 기존 파일 최대 네 개를 수정할 수 있고, 파일마다 한 구간만 지정합니다. 검증 실패 시 한 번 더 수정안을 요청할 수 있습니다. 저장 또는 명령 실행 중에 중단되면 중복 실행을 방지하기 위해 결과를 직접 확인해야 합니다.

### 19-7 새 파일과 폴더 생성

프로젝트를 선택하고 파일 도구를 켠 뒤 채팅창에 한 줄씩 입력합니다.

    /agent mkdir src/services
    /agent create src/services/hello.py 인사하는 greet 함수를 작성해줘
    /agent create "회의 자료/메모.txt"

경로는 프로젝트 기준 상대경로입니다. 공백이 있으면 큰따옴표로 감쌉니다. 첫 승인에서 누락된 상위 폴더와 대상을 확인합니다. 내용 지시가 있으면 로컬 모델이 초안을 작성하고, 생략하면 빈 파일을 준비합니다. 두 번째 승인에서 전체 내용을 확인한 뒤 생성합니다.

기존 대상, 링크, 숨김 경로, 프로젝트 제외 규칙에 해당하는 경로는 거부합니다. 모델 출력은 UTF-8 64 KiB, 1,000줄까지 허용합니다. 생성 후 폴더 위치 또는 파일 내용 일치를 확인하며, 내용이 있는 파일은 색인을 갱신합니다. 프로그램 테스트는 별도로 /run test를 실행합니다.

신규 생성 취소는 /agent undo 작업번호를 사용합니다. 생성 도중 오류가 발생하면 이미 만든 폴더나 파일이 남을 수 있으므로 /tasks에서 상태와 경로를 확인하세요.

### 19-8~15 여러 파일 작업과 복원

    /agent src/lib.py 3줄, src/main.py 7~8줄 함수 이름을 calculate로 통일 /run test
    /agent deps src/main.py
    /tasks
    /agent undo 12
    /agent git
    /agent gemini src/lib.py 3줄 반환값을 정수로 변경 /run test
    /agent stats

| 단계 | 동작과 범위 |
|---|---|
| 19-8 | 서로 다른 파일 2~4개에 공백 없는 상대 경로와 각 1~200줄의 구간을 지정합니다. 모든 변경안을 한 창에서 검토합니다. |
| 19-9 | deps는 Python import와 JS·TS 상대 참조 후보를 조회합니다. 동적 로딩과 경로 별칭은 해석하지 않습니다. |
| 19-10 | 지정한 파일 사이에 직접 참조가 있으면 의존 대상부터 변경안을 준비합니다. 순환 참조가 남으면 요청 순서로 진행합니다. 계획 승인, 파일별 제안, 전체 승인, 순차 저장, 검증 명령 승인 순입니다. |
| 19-11 | /agent undo는 /tasks의 작업 번호로 재시도분까지 역순 복원합니다. /undo는 변경안 번호 하나를 사용합니다. 생성 취소는 이 버전에서 경로 식별자를 기록한 작업만 지원합니다. 파일을 백업한 뒤 승인된 생성 파일과 그 작업에서 만든 빈 폴더만 제거합니다. |
| 19-12 | git은 승인 후 Git 상태와 작업 폴더·스테이징 각각의 변경 줄 수를 로컬에서 조회합니다. 제외 파일과 삭제 경로는 숨깁니다. 커밋과 푸시는 수행하지 않습니다. |
| 19-13 | 테스트 실패 시 로컬 모델이 원인을 분석하고 최대 한 번 다시 제안합니다. 오류에 대상 경로가 나오면 해당 파일로 좁힙니다. 줄 수 변경, 반복 제안, 한도 소진 시 중단합니다. 저장과 실행을 다시 승인해야 합니다. |
| 19-14 | gemini를 명시하면 전송 내용과 예상 비용 확인 후 외부에 계획을 한 번 요청합니다. 로컬 모델이 변경안을 만들고 앱이 적용합니다. 별도 외부 대화방에 요청과 답변이 기록됩니다. |
| 19-15 | stats는 프로젝트 최근 작업 30건에서 종료된 실행 작업의 완료율, 평균 활성 시간, 추론·도구 호출, 검증·재검증 완료 건수를 표시합니다. 생성 작업도 완료율에 포함됩니다. |

파일별 저장은 순차적으로 수행합니다. 중간에 실패하면 이번 회차에서 저장한 파일을 역순으로 복원합니다. 외부 수정, 잠금, 프로세스 강제 종료로 복원이 중단될 수 있습니다. 이때 /tasks와 백업을 확인하세요. 명령 실행 거절이나 테스트 실패 시 저장분은 유지됩니다. 변경이 없는 파일까지 다시 쓰지 않도록 필요한 경로만 지정하세요.

코드는 [Manager.dispatch](ra_free/agent/manager.py)에서 시작합니다. [일괄 변경과 복원](ra_free/agent/batch.py), [생성과 취소](ra_free/agent/creation.py), [의존성·Git·통계](ra_free/agent/insights.py), [외부 계획](ra_free/agent/advisor.py)으로 나뉩니다.

</details>

<details>
<summary><b>구현 현황</b></summary>

## 로드맵

| 단계 | 내용 | 상태 |
|---|---|:---:|
| 로컬 챗봇 | Ollama 연결, 대화 저장, 기억과 지침 | ✅ |
| 실시간 데스크톱 | 스트리밍, 중지, Windows 채팅 창 | ✅ |
| 키워드 RAG | 프로젝트 파일 검색과 출처 표시 | ✅ |
| 하이브리드 RAG | 의미 검색(임베딩) 결합 | ✅ |
| 변경 미리보기 | 기존 텍스트 파일의 교체·삭제 비교 | 구현 |
| 원본 검사 | `/check 번호`로 변경안 생성 이후의 파일 변경 확인 | 구현 |
| 승인 후 파일 수정 | EXE에서 변경안 검토 후 기존 파일 저장 | 구현 |
| 복원과 재색인 | 적용한 변경 복구 및 검색 인덱스 갱신 | 구현 |
| 명령 실행과 검증 | 승인 후 테스트·빌드, 로컬 오류 분석 | 구현 |
| AIPet | 말풍선 대화, 파일 생성, 코드 탐색과 승인 수정 | 1차 구현 |

</details>

## 문서

| 문서 | 내용 |
|---|---|
| [상세 설명서](docs/REFERENCE.md) | 실행 옵션, API, 저장 구조, 오류 분류 |
| [로그 확인 방법](RA-Free_로그_확인방법.txt) | 오류 코드와 추적 번호로 원인 찾기 |
| [개발 방향](개발방향.md) | 세부 계획과 완료 기준 |
