# AIPet 업데이트 배포

설치판은 배포 위치의 `release.json`을 읽어 새 버전을 찾습니다. 사용자가 승인하면 설치 파일을 받아 크기, SHA-256, 버전을 검사한 뒤 설치 화면을 엽니다. 포터블판은 `data`를 보존하고 ZIP으로 직접 교체합니다.

| 방식 | 배포 위치 | 목록 서명 | 현재 상태 |
|---|---|---|---|
| 로컬 폴더 | 사용자가 설정에서 고른 폴더 | 검사하지 않음 | 사용 가능 |
| HTTPS | 빌드할 때 넣은 주소 하나 | 필수 | 서버와 키 미설정 |

## 1. 새 버전 만들기

1. `pyproject.toml`과 `ra_free/api.py`의 버전을 올립니다. 같은 버전 번호로 내용이 다른 파일을 배포하지 않습니다.
2. `packaging/release-notes.txt`에 변경 사항을 2,000자 이내로 적습니다. 업데이트 확인 화면에 그대로 표시됩니다.
3. AIPet을 종료하고 프로젝트 루트에서 빌드합니다.

```powershell
& .\desktop\build-aipet.ps1
.\.venv\Scripts\python.exe packaging\build.py --mode installed
```

`dist`에 `AIPet-Setup-버전.exe`, `.sha256`, `release.json`이 생깁니다. 다른 폴더에 만들려면 먼저 `$env:AIPET_DIST`를 지정합니다.

## 2. 로컬 폴더로 배포

`release.json`과 `AIPet-Setup-버전.exe`를 같은 폴더에 둡니다. 설치 파일을 먼저 복사하고 `release.json`을 마지막에 바꿉니다.

AIPet에서 **캐릭터 우클릭 → 설정 → 프로그램 업데이트 → 배포 폴더 선택**으로 폴더를 고릅니다. 서명을 검사하지 않으므로 다른 사람이 수정할 수 있는 폴더는 고르지 않습니다. 네트워크 드라이브는 지원하지 않습니다.

## 3. HTTPS로 배포

### 키 만들기 (처음 한 번)

개인 키는 저장소 밖에 둡니다. 저장소 안의 경로는 스크립트가 거절합니다.

```powershell
& .\packaging\sign-update.ps1 -PrivateKey 'D:\AIPet-key\update.key' -CreateKey
```

- `update.key`는 개인 키입니다. 만든 Windows 계정에서만 읽을 수 있으므로 **파일만 복사해서는 다른 PC나 계정에서 쓸 수 없습니다.** 이 계정을 잃으면 이미 배포한 AIPet에 새 목록을 보낼 수 없고, 사용자가 새 설치 파일을 직접 받아야 합니다.
- `update.key.public.xml`은 빌드에 넣는 공개키입니다.

### 주소와 공개키를 넣어 빌드

```powershell
& .\desktop\build-aipet.ps1 -UpdateUrl 'https://example.com/aipet/' -UpdatePublicKey 'D:\AIPet-key\update.key.public.xml'
.\.venv\Scripts\python.exe packaging\build.py --mode installed
& .\packaging\sign-update.ps1 -PrivateKey 'D:\AIPet-key\update.key'
```

서명 스크립트는 설치 파일의 버전, 크기, SHA-256이 목록과 맞을 때만 `release.json.sig`를 만듭니다. `release.json`을 고치거나 다시 빌드하면 다시 서명합니다.

### 올리는 순서

1. `AIPet-Setup-버전.exe`
2. `release.json.sig`와 `release.json`을 연달아 교체

두 파일을 바꾸는 사이에 확인한 사용자는 서명 오류를 보게 됩니다. 현재 버전은 유지되며 다시 확인하면 됩니다. 다른 주소로 넘기는 리디렉션은 따라가지 않습니다.

목록 서명은 Windows 코드 서명과 다릅니다. 코드 서명이 없으면 설치 파일을 직접 실행할 때 Windows 경고가 나올 수 있습니다.

## 4. 업데이트가 중단됐을 때

교체 중에 꺼지면 프로그램 폴더에 `AIPet.pending`이 남고 AIPet 실행과 이전 버전으로 되돌리기가 막힙니다. 설치 파일을 같은 위치에 다시 실행하면 이전 프로그램, DB, 설정을 복구한 뒤 업데이트를 다시 진행합니다. `AIPet.pending`을 직접 지우지 않습니다.

받은 설치 파일은 데이터 폴더의 `updates`에 있으며 설치 후 다음 자동 확인 때 지웁니다.

## 5. 시험

| 파일 | 확인하는 것 |
|---|---|
| `tests/check_updates.ps1` | 서명, 해시 불일치, 취소, 이전 버전 거절, 자동 확인, 파일 정리 |
| `tests/check_update_install.py` | 0.3.2에서 업데이트, 중단 복구, 교체 후 실패 복구. `dist`에 0.3.2 설치 파일이 필요 |
| `tests/check_setup.py` | 설치, 업데이트, 되돌리기, 제거 |
