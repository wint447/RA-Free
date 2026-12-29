import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
import desktop_bridge as bridge
from ra_free.api import create_app
from ra_free.core.token_manager import Budget, count_tokens
from ra_free.database import db_engine, initialize, repository
from ra_free.engine import chat
from ra_free.rag import index, scanner, search


# 파일 색인, 검색, 컨텍스트 전달과 프로젝트 격리를 검증한다.
class RagTests(unittest.TestCase):
    # 임시 프로젝트와 DB, 모의 모델을 준비한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo", "OPENAI_MODEL": "remote",
                                                  "OPENAI_API_KEY": "dummy"}))
        self.send = self.enterContext(patch("ra_free.engine.complete", return_value="답변"))
        self.db = base / "test.db"
        self.root = base / "app"
        self.root.mkdir()
        self.write("auth.py", "import os\n\n\ndef login_user(name):\n    return check(name)\n")
        self.write("docs/guide.md", "# 안내\n\n로그인에 다섯 번 실패하면 계정을 잠급니다.\n")

    # 상위 폴더를 만들고 UTF-8 또는 지정한 인코딩으로 파일을 쓴다.
    def write(self, name, text, encoding="utf8"):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding, newline="\n")

    # 프로젝트를 등록하고 색인한 뒤 ID를 반환한다.
    def ready(self):
        key = index.register(self.db, str(self.root))
        index.refresh(self.db, key)
        return key

    # 질문에 선택된 파일 경로를 반환한다.
    def paths(self, key, question):
        return [r["path"] for r in search.find(self.db, key, question)]

    # 비밀 파일, 숨김 폴더, 의존성, 바이너리와 제외 규칙을 색인하지 않는다.
    def test_scan(self):
        self.write(".gitignore", "private/\n*.tmp.py\n/only_root.md\n")
        for name in (".env", "prod.env", "client_secret.json", "credentials.toml", ".git/config.txt",
                     ".venv/lib.py", "node_modules/x.js", "private/a.py", "b.tmp.py", "only_root.md",
                     "photo.png", "empty.py", "package-lock.json"):
            self.write(name, "" if name == "empty.py" else "SECRET")
        self.write("docs/only_root.md", "ok")
        self.write("big.txt", "x" * (scanner.MAX_BYTES + 1))
        found, truncated = scanner.scan(self.root)
        self.assertEqual({e.path for e in found}, {"auth.py", "docs/guide.md", "docs/only_root.md"})
        self.assertFalse(truncated)
        with patch.object(scanner, "MAX_FILES", 1):
            self.assertTrue(scanner.scan(self.root)[1])

    # 조각의 줄 번호가 원본과 정확히 일치하고 모든 내용이 보존되는지 확인한다.
    def test_split_lines(self):
        source = "\n".join(f"def f{i}():\n    # 설명 {i}\n    return '{'값' * (i % 30)}'\n" for i in range(120))
        lines = source.split("\n")
        chunks = scanner.split(source)
        self.assertGreater(len(chunks), 5)
        covered = set()
        for start, end, body in chunks:
            self.assertEqual(body, "\n".join(lines[start-1:end]))
            self.assertLess(count_tokens(body), 420)
            covered.update(range(start, end + 1))
        self.assertTrue(all(i in covered for i, line in enumerate(lines, 1) if line.strip()))
        long = scanner.split("a\n" + "가나다 " * 2000)
        self.assertEqual((long[0][0], {e for _, e, _ in long[1:]}), (1, {2}))

    # 한국어 Windows 인코딩을 읽고 바이너리는 제외한다.
    def test_encoding(self):
        self.write("old.txt", "한글 문서", "cp949")
        self.assertEqual(scanner.read_text(self.root / "old.txt"), "한글 문서")
        (self.root / "bin.txt").write_bytes(b"a\0b")
        self.assertIsNone(scanner.read_text(self.root / "bin.txt"))

    # 조사와 이름 표기 차이를 넘어 찾고, 정의와 지목한 파일을 먼저 보여준다.
    def test_search(self):
        self.write("use.py", "from auth import login_user\nlogin_user('a')\nlogin_user('b')\n")
        key = self.ready()
        self.assertEqual(self.paths(key, "로그인을 실패하면?")[0], "docs/guide.md")
        self.assertEqual(self.paths(key, "login_user 함수는 어디 있어?")[0], "auth.py")
        self.assertEqual(self.paths(key, "use.py 역할")[0], "use.py")
        self.assertIn("auth.py", self.paths(key, "login 처리"))
        self.assertEqual(self.paths(key, "계정은 며칠 동안 잠금돼? 한 문장으로."), ["docs/guide.md"])
        self.assertEqual(self.paths(key, "오늘 날씨 어때?"), [])
        self.assertEqual(self.paths(key, '" OR * NEAR( -'), [])

    # 크기와 수정 시각이 같아도 원문이 다르면 갱신한다.
    def test_hash_refresh(self):
        key = self.ready()
        file = self.root / "auth.py"
        stat = file.stat()
        file.write_bytes(file.read_bytes().replace(b"login_user", b"fetch_data"))
        os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(index.refresh(self.db, key)["updated"], 1)
        self.assertEqual(self.paths(key, "fetch_data"), ["auth.py"])
        self.assertEqual(self.paths(key, "login_user"), [])

    # 한도 초과 시 탐색하지 않은 기존 색인을 지우지 않는다.
    def test_partial_scan(self):
        key = self.ready()
        with patch.object(scanner, "MAX_FILES", 1):
            result = index.refresh(self.db, key)
            self.assertTrue(result["truncated"])
            self.assertEqual((result["files"], result["removed"]), (2, 0))
            self.assertEqual(self.paths(key, "로그인"), ["docs/guide.md"])

    # 잠긴 파일은 성공에 포함하지 않고 다음 시도에서 복구한다.
    def test_read_failure(self):
        key = self.ready()
        self.write("auth.py", "updated_name = 1")
        with patch.object(Path, "open", side_effect=PermissionError):
            result = index.refresh(self.db, key)
        self.assertEqual((result["updated"], result["files"]), (0, 2))
        self.assertIn("auth.py", result["failures"][0])
        self.assertEqual(index.refresh(self.db, key)["updated"], 1)

    # 숨김 규칙이 없는 프로젝트도 민감한 폴더와 설정을 제외한다.
    def test_private_config(self):
        for folder in ("DATA", "logs", "backup", "backups"):
            self.write(folder + "/old.txt", "private")
        self.write("settings.json", '{"nested":{"api_key":"fakevalue"}}')
        key = index.register(self.db, str(self.root))
        result = index.refresh(self.db, key)
        self.assertEqual(result["files"], 2)
        self.assertIn("settings.json", result["failures"][0])
        self.assertNotIn("fakevalue", str(result))

    # 정션으로 판정한 디렉터리는 하위 파일을 탐색하지 않는다.
    def test_junction(self):
        with patch.object(Path, "is_junction", lambda p: p.name == "docs"):
            self.assertEqual([e.path for e in scanner.scan(self.root)[0]], ["auth.py"])
        self.assertFalse(scanner.safe_path(self.root, self.root.parent))

    # 수정, 추가, 삭제한 파일만 반영하고 검색어도 함께 정리한다.
    def test_refresh(self):
        key = self.ready()
        self.assertEqual(index.refresh(self.db, key)["updated"], 0)
        self.write("auth.py", "# 결제 모듈로 변경\n")
        self.write("new.py", "배송_상태 = 1\n")
        (self.root / "docs/guide.md").unlink()
        self.assertEqual(self.paths(key, "결제 모듈"), ["auth.py"])
        self.assertEqual(self.paths(key, "login_user"), [])
        self.assertEqual(self.paths(key, "계정을 잠급니다"), [])
        self.assertEqual(self.paths(key, "배송"), ["new.py"])
        with db_engine(self.db).connect() as db:
            count = [db.exec_driver_sql(f"SELECT count(*) FROM {t}").scalar()
                     for t in ("file_chunks", "chunk_search")]
        self.assertEqual(count, [2, 2])
        index.clear(self.db, key)
        self.assertEqual(self.paths(key, "결제 모듈"), [])

    # 폴더가 사라져도 마지막 색인으로 답변을 계속한다.
    def test_missing_folder(self):
        key = self.ready()
        self.root.rename(self.root.with_name("moved"))
        self.assertEqual(self.paths(key, "login_user"), ["auth.py"])
        with self.assertRaises(ValueError):
            index.refresh(self.db, key)

    # 드라이브 전체나 없는 폴더를 막고 같은 폴더는 한 번만 등록한다.
    def test_register(self):
        for bad in ("", "relative", str(self.root / "none"), self.root.anchor, str(Path.home())):
            with self.assertRaises(ValueError):
                index.register(self.db, bad)
        self.assertEqual(self.ready(), index.register(self.db, str(self.root).upper()))

    # 자료는 해당 로컬 프로젝트에만 전달하고 저장되는 질문에는 섞지 않는다.
    def test_context(self):
        key = self.ready()
        sources = []
        chat("ollama", "a", "login_user 설명", self.db, project_id=key, sources=sources)
        sent = self.send.call_args.args[1]
        self.assertIn("def login_user", sent[-1]["content"])
        self.assertTrue(sent[-1]["content"].endswith("질문: login_user 설명"))
        self.assertEqual(sources[0], dict(path="auth.py", start=1, end=5))
        rows = repository.history(self.db, "ollama", "demo", "a", project_id=key)
        self.assertEqual(rows[0]["prompt"], "login_user 설명")
        for provider, project in (("ollama", None), ("openai", key)):
            chat(provider, "b", "login_user 설명", self.db, project_id=project)
            self.assertNotIn("def login_user", str(self.send.call_args.args[1]))

    # 단서가 없는 후속 질문은 같은 방의 직전 질문으로 자료를 찾는다.
    def test_follow_up(self):
        key = self.ready()
        chat("ollama", "a", "login_user 설명", self.db, project_id=key)
        sources = []
        chat("ollama", "a", "왜?", self.db, project_id=key, sources=sources)
        self.assertEqual(sources[0]["path"], "auth.py")
        sources.clear()
        chat("ollama", "a", "환불 정책은?", self.db, project_id=key, sources=sources)
        self.assertEqual(sources, [])

    # 큰 프로젝트에서도 파일 조각과 대화가 토큰 예산을 넘지 않는다.
    def test_budget(self):
        for i in range(12):
            self.write(f"m{i}.py", "\n".join(f"def 주문_처리_{j}():\n    return '주문 {j}'" for j in range(60)))
        key = self.ready()
        for _ in range(4):
            sources = []
            chat("ollama", "a", "주문 처리 " + "내용 " * 200, self.db, project_id=key, sources=sources)
            self.assertTrue(sources)
            budget = self.send.call_args.kwargs["budget"]
            self.assertTrue(budget.fits(self.send.call_args.args[1]))

    # 한글은 바이트보다 정확하게, 외부 모델은 기존처럼 보수적으로 계산한다.
    def test_tokens(self):
        text = "로그인 처리 과정에서 비밀번호를 검증합니다."
        self.assertLess(count_tokens(text), len(text.encode()) // 2)
        self.assertGreaterEqual(count_tokens("1234567890 " * 40), 440)
        self.assertEqual(Budget().count(text), len(text.encode()))

    # 기존 004 DB의 대화를 유지한 채 색인 테이블만 추가한다.
    def test_migration(self):
        from alembic import command
        from alembic.config import Config
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        config.attributes["path"] = self.db
        command.upgrade(config, "004")
        with db_engine(self.db).begin() as db:
            for sql in ("INSERT INTO providers VALUES(1,'ollama',1)",
                        "INSERT INTO models(id,provider_id,name) VALUES(1,1,'demo')",
                        "INSERT INTO sessions(id,model_id,title) VALUES(1,1,'old')",
                        "INSERT INTO messages(id,session_id,role,content) VALUES(1,1,'user','기존 질문')",
                        "INSERT INTO messages(id,session_id,role,content,reply_to) VALUES(2,1,'assistant','기존 답',1)",
                        "INSERT INTO context_logs VALUES(2,10,1024,4096,0,0,0)"):
                db.exec_driver_sql(sql)
        initialize(self.db)
        self.assertEqual(repository.history(self.db, "ollama", "demo", "old")[0]["answer"], "기존 답")
        with db_engine(self.db).connect() as db:
            self.assertEqual(db.exec_driver_sql("SELECT source_count FROM context_logs").scalar(), 0)

    # HTTP에서 등록, 검색, 출처 응답과 오류 코드를 확인한다.
    def test_api(self):
        asyncio.run(self.check_api())

    # 실제 앱의 프로젝트 경로를 순서대로 호출한다.
    async def check_api(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.db)),
                                     base_url="http://127.0.0.1") as client:
            made = (await client.post("/api/projects", json=dict(path=str(self.root), name="데모")))
            self.assertEqual((made.status_code, made.json()["files"]), (201, 2))
            url = f"/api/projects/{made.json()['project_id']}"
            hits = (await client.get(url + "/search", params=dict(q="login_user"))).json()
            self.assertEqual((hits[0]["path"], hits[0]["start"]), ("auth.py", 1))
            body = dict(provider="ollama", prompt="login_user", project_id=made.json()["project_id"])
            self.assertEqual((await client.post("/api/chat", json=body)).json()["sources"][0]["path"], "auth.py")
            self.assertNotIn(self.root.name, (await client.get("/api/projects")).text)
            self.assertEqual((await client.post("/api/projects", json=dict(path="Z:/none"))).status_code, 422)
            self.assertEqual((await client.post("/api/projects/999/index")).status_code, 404)
            self.assertEqual((await client.delete(url + "/index")).status_code, 204)
            self.assertEqual((await client.get(url + "/search", params=dict(q="login_user"))).json(), [])

    # 채팅 창의 프로젝트 등록과 대화방 분리를 확인한다.
    def test_bridge(self):
        made = bridge.handle(dict(action="index", path=str(self.root)), self.db)
        key = made["project_id"]
        self.assertEqual([p["files"] for p in made["projects"] if p["id"] == key], [2])
        self.assertEqual(bridge.handle(dict(action="projects"), self.db)["projects"], made["projects"])
        chat("ollama", "방", "질문", self.db, project_id=key)
        load = dict(action="load", session="방")
        self.assertEqual(len(bridge.handle(dict(load, project_id=key), self.db)["rows"]), 1)
        self.assertEqual(bridge.handle(dict(load, project_id=None), self.db)["rows"], [])
        with self.assertRaises(ValueError):
            bridge.handle(dict(load, project_id="1"), self.db)

    # 색인 로그에 파일 이름과 내용이 남지 않는지 확인한다.
    def test_log_privacy(self):
        key = self.ready()
        self.paths(key, "login_user")
        logs = "".join(p.read_text("utf8") for p in (self.root.parent / "logs").glob("*.log"))
        self.assertIn("rag.index.done", logs)
        for hidden in ("login_user", "guide.md", self.root.name + "\\\\"):
            self.assertNotIn(hidden, logs)


if __name__ == "__main__":
    unittest.main()
