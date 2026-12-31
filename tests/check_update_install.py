"""독립 시험 폴더에서 이전 배포본 → 새 설치본 → 교체 중단 후 재시도를 확인한다."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib

from check_setup import Home, ROOT, make, LATE


def install(home, exe):
    log = home.root / "update-test.log"
    log.unlink(missing_ok=True)
    result = subprocess.run([str(exe), "/silent", f"/root={home.root}", f"/log={log}"], timeout=180)
    code, message = log.read_text("utf8").split("\n", 1)
    assert result.returncode == int(code), message
    if code == "5" and "UnauthorizedAccessException" in message:
        print("Registration unavailable in this Windows account", flush=True)
    else:
        assert code == "0", message


def main():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]["version"]
    dist = Path(os.environ.get("AIPET_DIST") or ROOT / "dist")
    old, new = dist / "AIPet-Setup-0.3.2.exe", dist / f"AIPet-Setup-{version}.exe"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        home = Home(Path(temp), "업데이트")
        try:
            install(home, old)
            home.seed(home.program, home.data, "이전 대화")
            options = home.data / "aipet-options.txt"
            options.write_text("size=125", encoding="utf8")
            install(home, new)
            assert home.version() == version and home.mark() == "이전 대화"
            pending = home.program / "AIPet.pending"
            assert not pending.exists()
            snapshot = Path((home.old / "AIPet.snapshot").read_text("utf8"))
            journal = (snapshot / "versions.json").read_bytes()
            meta = json.loads(journal)
            assert meta["fromVersion"] == "0.3.2" and meta["toVersion"] == version
            assert meta["schemaBefore"] and meta["schemaAfter"] == home.sql("SELECT version_num FROM alembic_version")
            print("Update and schema OK:", meta, flush=True)
            # 새 DB와 설정을 바꾼 직후 정상 검사 전에 멈춘 경우를 재현한다.
            home.sql("UPDATE settings SET value='중단됨' WHERE key='표시'")
            options.write_text("size=50", encoding="utf8")
            pending.write_bytes(journal)
            # 복구 전에는 되돌리기로 프로그램 폴더를 바꾸지 못한다.
            print(home.run(home.program / "AIPet-Uninstall.exe", "/rollback", ok=False).strip(), flush=True)
            assert home.version() == version and pending.read_bytes() == journal
            install(home, new)
            assert home.version() == version and not pending.exists()
            assert home.mark() == "이전 대화" and options.read_text("utf8") == "size=125"
            print("Interrupted update: program, DB and settings recovered OK", flush=True)
            # 실제 교체 후에만 실패하는 임시 마이그레이션을 넣는다.
            broken = make(Path(temp), "88.1.1", LATE)
            print(home.run(broken, ok=False), flush=True)
            assert home.version() == version and not pending.exists()
            assert home.mark() == "이전 대화" and options.read_text("utf8") == "size=125"
            assert home.sql("SELECT version_num FROM alembic_version") == meta["schemaAfter"]
            print("Post-swap migration failure rollback OK")
        finally:
            home.clean()


if __name__ == "__main__":
    main()
