"""격리된 내장 엔진으로 검증, 위치 변경, 재시작과 복사본의 검색 모델 삭제를 확인한다."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from check_engine import ROOT, MODELS, run


def main():
    with tempfile.TemporaryDirectory(dir=ROOT / "build", ignore_cleanup_errors=True) as temp:
        base = Path(temp)
        program, data = base / "프로그램", base / "데이터"
        data.mkdir()
        shutil.copytree(Path(os.getenv("AIPET_DIST") or ROOT / "dist") / "AIPet-installed", program)
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([str(compiler), "/nologo", "/codepage:65001", "/r:Microsoft.CSharp.dll", "/r:System.Core.dll",
                        f"/out:{program / 'EngineFlow.exe'}", str(ROOT / "tests/EngineFlow.cs")], check=True)
        chat = "manifests/registry.ollama.ai/library/qwen3/4b-instruct"
        search = "manifests/registry.ollama.ai/library/qwen3-embedding/0.6b"
        for name in (chat, search):
            manifest = json.loads((MODELS / name).read_bytes())
            for item in [name, *("blobs/" + layer["digest"].replace(":", "-")
                                 for layer in (manifest["config"], *manifest["layers"]))]:
                file = data / "models" / item
                file.parent.mkdir(parents=True, exist_ok=True)
                if not file.exists():
                    shutil.copyfile(MODELS / item, file)
        print(run(program, data, 24910, "storage", str(base)), flush=True)
        saved = Path((data / "aipet-model-location.txt").read_text(encoding="utf-8-sig"))
        assert saved.parent == base and (saved / chat).is_file() and (saved / search).is_file()
        project = base / "테스트 프로젝트"
        project.mkdir()
        (project / "sample.py").write_text('print("login failed")', encoding="utf8")
        lines = run(program, data, 24910, "storage-delete", str(project))
        print(lines, flush=True)
        assert "COMPLETED count=1" in lines and "COMPLETED count=0" in lines, lines
        assert (saved / chat).is_file() and not (saved / search).exists()
        assert (data / "models" / search).is_file() and (data / "models" / chat).is_file()
        print("storage OK")


if __name__ == "__main__":
    main()
