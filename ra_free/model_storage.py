"""내장 Ollama 전용 모델 관리. 저장 위치는 데스크톱이 실행과 로드 검증 후 확정한다."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from uuid import uuid4

import httpx

from . import model_registry, model_setup, ollama_endpoint, paths
from .providers import local_model

BLOB = re.compile(r"sha256-([0-9a-f]{64})")
PART = re.compile(r"sha256-[0-9a-f]{64}-partial(?:-\d+)?")
MODELS = {m["name"]: m for m in (*model_setup.CATALOG, model_setup.SEARCH)}


def checked(path):
    """링크와 정션을 따라가 외부 파일을 옮기지 않는다."""
    if path.is_symlink() or path.is_junction():
        raise ValueError("링크 또는 정션이 포함된 모델 폴더는 사용할 수 없습니다.")
    return path


def files(root):
    """Ollama의 모델 목록과 데이터 조각만 열거한다."""
    def walk(folder):
        for item in checked(folder).iterdir():
            if checked(item).is_dir():
                yield from walk(item)
            elif item.is_file():
                yield item
    for name in ("manifests", "blobs"):
        folder = checked(root / name)
        if folder.exists():
            for item in walk(folder):
                if name == "manifests" or BLOB.fullmatch(item.name) or PART.fullmatch(item.name):
                    yield item


def digest(file):
    with checked(file).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def layers(manifest):
    """모델의 실제 구성 파일과 크기를 manifest에서 확인한다."""
    data = json.loads(checked(manifest).read_bytes())
    for part in [data["config"], *data["layers"]]:
        name = part["digest"].replace(":", "-")
        if not BLOB.fullmatch(name):
            raise ValueError("모델 목록에 잘못된 파일 이름이 있습니다.")
        yield name, int(part["size"])


def copy_store(source, parent):
    """빈 전용 폴더를 만들고 원본을 유지한 채 복사본의 해시와 참조를 검증한다."""
    if not parent.is_absolute() or not checked(parent).is_dir() or str(parent).startswith("\\\\"):
        raise ValueError("쓰기 가능한 로컬 드라이브의 폴더를 선택하세요.")
    parent = parent.resolve()
    if parent.is_relative_to(paths.DATA.resolve()) or parent.is_relative_to(paths.ROOT.resolve()):
        raise ValueError("AIPet 프로그램과 데이터 폴더 밖을 선택하세요.")
    if source and parent.is_relative_to(source.resolve()):
        raise ValueError("현재 모델 폴더 밖을 선택하세요.")
    items = list(files(source)) if source else []
    if sum(f.stat().st_size for f in items) + 64 * 1024**2 > shutil.disk_usage(parent).free:
        raise ValueError("대상 드라이브의 여유 공간이 부족합니다.")
    target = parent / ("AIPet-models-" + uuid4().hex)
    target.mkdir()
    try:
        for src in items:
            rel = src.relative_to(source)
            dst = target / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            match = BLOB.fullmatch(src.name) if rel.parts[0] == "blobs" else None
            if digest(dst) != (match[1] if match else digest(src)):
                raise ValueError("복사한 모델의 해시가 다릅니다. 원본을 검사하세요.")
        for manifest in (target / "manifests").rglob("*"):
            if manifest.is_file():
                for name, size in layers(manifest):
                    blob = target / "blobs" / name
                    if not blob.is_file() or blob.stat().st_size != size:
                        raise ValueError("누락된 모델 파일이 있습니다. 먼저 복구하세요.")
        (target / ".aipet-store").write_text(target.name, encoding="ascii")
        return target
    except Exception:
        # 이번 요청에서 직접 만든 비공개 복사본만 정리한다.
        shutil.rmtree(target, ignore_errors=True)
        raise


def verify_loaded(names):
    """전환한 엔진의 모델 목록을 대조하고 대화·임베딩 모델을 실제로 로드한다."""
    with httpx.Client(base_url=ollama_endpoint.url(), trust_env=False, timeout=180) as client:
        rows = model_registry.installed()
        if sorted(names) != sorted(r["name"] for r in rows):
            raise ValueError("이동 전후 모델 목록이 다릅니다.")
        for row in rows:
            name = row["name"]
            if row["selectable"]:
                reply = client.post("/api/generate", json=dict(model=name, stream=False,
                                     prompt="OK", options={"num_predict": 1}, keep_alive=0))
                if not reply.raise_for_status().json().get("done"):
                    raise ValueError("대화 모델 로드에 실패했습니다.")
            elif name == model_setup.VECTOR_MODEL:
                reply = client.post("/api/embed", json=dict(model=name, input="test", keep_alive=0))
                if not reply.raise_for_status().json().get("embeddings"):
                    raise ValueError("검색 모델 로드에 실패했습니다.")
            else:
                raise ValueError("로드를 확인할 수 없는 모델이 있어 이전 경로를 유지합니다.")


def operate(req, db):
    """호출자가 보낸 경로를 삭제 대상으로 사용하지 않는다."""
    op = req.get("op")
    own = ollama_endpoint.mode() == "own"
    if not paths.PACKAGED or (not own and op != "new"):
        raise ValueError("AIPet 내장 엔진에서만 관리할 수 있습니다.")
    if op == "new" and not own:
        return dict(content=str(copy_store(None, Path(req["parent"]))))
    root = checked(Path(os.environ["OLLAMA_MODELS"]))
    if not root.is_dir() or not root.is_absolute():
        raise ValueError("내장 엔진의 모델 저장 경로를 확인하세요.")
    if op == "copy":
        return dict(content=str(copy_store(root, Path(req["parent"]))))
    if op == "verify":
        verify_loaded(req["names"])
        return {}
    if op == "clean":
        count = 0
        for item in files(root):
            if item.parent == root / "blobs" and PART.fullmatch(item.name):
                item.unlink()
                count += 1
        return dict(content=f"미완료 파일 {count}개를 정리했습니다.")
    name = req.get("model")
    if name not in MODELS:
        raise ValueError("AIPet 추천 모델만 관리할 수 있습니다.")
    if op == "delete":
        current = model_registry.full_name(local_model(db)[0] or "") or None
        if "selected" not in req or req["selected"] != current:
            raise ValueError("대화 모델 선택이 바뀌었습니다. 목록을 다시 확인하세요.")
        with httpx.Client(base_url=ollama_endpoint.url(), trust_env=False, timeout=60) as client:
            client.request("DELETE", "/api/delete", json={"model": name}).raise_for_status()
        if any(row["name"] == name for row in model_registry.installed()):
            raise ValueError("모델 삭제 결과를 확인할 수 없습니다.")
        if current == name:
            model_registry.reset(db)
        return dict(content="모델을 삭제했습니다. 설정에서 다시 받을 수 있습니다.")
    if op == "check":
        model, tag = name.split(":")
        manifest = root / "manifests" / "registry.ollama.ai" / "library" / model / tag
        for folder in manifest.parents:
            checked(folder)
            if folder == root:
                break
        blobs = checked(root / "blobs")
        bad = []
        for key, size in layers(manifest):
            file = checked(blobs / key)
            if not file.is_file() or file.stat().st_size != size or digest(file) != key[7:]:
                bad.append(file)
        for file in set(bad):
            if file.is_file():
                file.rename(file.with_name("damaged-" + uuid4().hex + "-" + file.name))
        return dict(content="복구 필요" if bad else "모든 구성 파일의 크기와 SHA-256이 일치합니다.")
    raise ValueError("모델 관리 요청을 확인하세요.")
