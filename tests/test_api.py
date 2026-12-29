import os
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from ra_free.api import create_app


# 채팅 API의 정상 응답과 예외 처리를 검증한다.
class ApiTests(unittest.IsolatedAsyncioTestCase):
    # 임시 DB와 모의 모델을 사용하는 비동기 테스트 클라이언트를 준비한다.
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo",
            "OPENAI_API_KEY": "secret-test-key"}, clear=True))
        folder = self.enterContext(TemporaryDirectory())
        self.logs = Path(folder) / "logs"
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", self.logs))
        app = create_app(Path(folder) / "test.db")
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"))
        self.send = self.enterContext(patch("ra_free.engine.complete", return_value="답변"))

    # 외부 제공자는 미리보기에서 받은 승인을 붙여 질문을 보낸다.
    async def ask(self, body):
        if body["provider"] != "ollama":
            item = (await self.client.post("/api/chat/preview", json=body)).json()
            body = dict(body, approval=item["approval"])
        return await self.client.post("/api/chat", json=body)

    # 성능 목록에 대화 내용이나 대화방 이름이 노출되지 않는지 확인한다.
    async def test_runs(self):
        body = dict(provider="ollama", prompt="private-input", session="private-title")
        reply = await self.client.post("/api/chat", json=body)
        runs = await self.client.get("/api/engine/runs?mode=normal")
        self.assertNotIn("private", runs.text)
        row = runs.json()[0]
        self.assertEqual(row["request_id"], reply.headers["x-request-id"])
        self.assertEqual(row["status"], "COMPLETED")
        self.assertIsNone(row["first_token_ms"])
        self.assertNotIn("partial", row)
        self.assertEqual((await self.client.get("/api/engine/runs?mode=stream")).json(), [])

    # 일반·오류 분리, 요청 추적, 비밀정보 제외를 함께 검증한다.
    async def test_diagnostics(self):
        from ra_free.diagnostics import ProviderError
        body = dict(provider="ollama", prompt="hidden-prompt", session="hidden-room")
        self.send.return_value = "hidden-answer"
        first = await self.client.post("/api/chat", json=body)
        self.send.side_effect = ProviderError("MODEL_AUTH", "secret-test-key", 401)
        second = await self.client.post("/api/chat?q=hidden-query", json=body)
        self.assertEqual(second.status_code, 502)
        self.assertNotEqual(first.headers["x-request-id"], second.headers["x-request-id"])
        files = list(self.logs.glob("*.log"))
        self.assertEqual(len(files), 2)
        for path in files:
            data = path.read_text(encoding="utf8")
            self.assertNotIn("hidden-", data)
            self.assertNotIn("secret-test-key", data)
            rows = [json.loads(line) for line in data.splitlines()]
            if path.name.startswith("error-"):
                self.assertTrue(all(row["level"] == "ERROR" for row in rows))
                self.assertTrue(all(row["request_id"] == second.headers["x-request-id"] for row in rows))
                self.assertIn("MODEL_AUTH", [row["code"] for row in rows])
            else:
                self.assertTrue(all(row["level"] == "INFO" for row in rows))
                self.assertIn("storage.done", [row["event"] for row in rows])

    # 로컬 지침의 적용과 외부 모델 격리, 지침 해제를 검증한다.
    async def test_prompt_scope(self):
        url = "/api/engine/prompts"
        pid = (await self.client.get("/api/memories/targets")).json()["projects"][0]["id"]
        os.environ["OPENAI_MODEL"] = "remote"
        rule = dict(scope="project", target_id=pid, content="local-secret")
        self.assertEqual((await self.client.put(url, json=rule)).status_code, 200)
        self.assertIn(rule, (await self.client.get(url)).json())
        for name in ["ollama", "openai"]:
            r = await self.ask(dict(provider=name, project_id=pid, prompt="hi", task="once"))
            self.assertEqual(r.status_code, 200)
            sent = self.send.call_args.args[1]
            self.assertEqual("local-secret" in str(sent), name == "ollama")
            self.assertIn("once", sent[-1]["content"])
        await self.client.put(url, json=dict(rule, content=""))
        self.assertEqual((await self.client.get(url)).json(), [])

    # 입력 한도 초과 시 모델을 호출하지 않고, 성공한 요청만 통계를 남긴다.
    async def test_budget(self):
        url = "/api/engine/limits"
        model = (await self.client.get(url)).json()[0]
        os.environ["OLLAMA_MODEL"] = model["name"]
        target = url + "/" + str(model["id"])
        limits = dict(context_tokens=2048, output_tokens=512)
        self.assertEqual((await self.client.put(target, json=limits)).status_code, 200)
        body = dict(provider="ollama", prompt="긴" * 1600)
        self.assertEqual((await self.client.post("/api/chat", json=body)).status_code, 413)
        self.send.assert_not_called()
        for i in range(5):
            body["prompt"] = "결정: SQLite 적용. " + "가"*350
            self.assertEqual((await self.client.post("/api/chat", json=body)).status_code, 200)
        stats = (await self.client.get("/api/engine/stats")).json()
        self.assertEqual(len(stats), 5)
        self.assertEqual(stats[0]["context_limit"], 2048)
        self.assertLessEqual(stats[0]["estimated_input"], 1536)
        self.assertGreater(stats[0]["compressed"], 0)
        self.assertIn("SQLite", self.send.call_args.args[1][0]["content"])

    # 개인 기억의 생성, 검색, 부분 수정, 삭제와 외부 API 격리를 확인한다.
    async def test_personal_memory(self):
        url = "/api/memories"
        r = await self.client.post(url, json={"scope":"user", "content":"비공개 설정"})
        self.assertEqual(r.status_code, 201)
        item = f"{url}/{r.json()['id']}"
        r = await self.client.patch(item, json={"importance":9})
        self.assertEqual(r.json()["importance"], 9)
        self.assertEqual(len((await self.client.get(url, params=dict(scope="user", q="비공개"))).json()), 1)
        os.environ["OPENAI_MODEL"] = "mock"
        for provider in ["ollama", "openai"]:
            await self.ask(dict(provider=provider, prompt="hello"))
            self.assertEqual("비공개" in str(self.send.call_args.args[1]), provider=="ollama")
        self.assertEqual((await self.client.delete(item)).status_code, 204)
        self.assertEqual((await self.client.delete(item)).status_code, 404)
        self.assertEqual((await self.client.get(url+"?scope=user")).json(), [])

    # 프로젝트 기억은 해당 프로젝트에서만, 세션 기억은 지정한 대화방에서만 보인다.
    async def test_memory_scopes(self):
        url = "/api/memories"
        pid = (await self.client.get(url+"/targets")).json()["projects"][0]["id"]
        body = dict(provider="ollama", session="a", prompt="hello", project_id=pid)
        await self.client.post("/api/chat", json=body)
        sid = (await self.client.get(url+"/targets")).json()["sessions"][0]["id"]
        for target in [dict(scope="project", project_id=pid, content="project-X"),
                       dict(scope="session", session_id=sid, content="room-X")]:
            self.assertEqual((await self.client.post(url, json=target)).status_code, 201)
        for project, name in [(pid,"a"), (pid,"b"), (None,"a")]:
            r = await self.client.post("/api/chat", json=dict(body, project_id=project, session=name))
            self.assertEqual(r.status_code, 200)
            sent = str(self.send.call_args.args[1])
            self.assertEqual("project-X" in sent, project == pid)
            self.assertEqual("room-X" in sent, project == pid and name == "a")
        invalid = dict(scope="user", session_id=sid, content="hidden")
        self.assertEqual((await self.client.post(url, json=invalid)).status_code, 422)
        self.assertEqual((await self.client.post("/api/chat", json=dict(body, project_id=999))).status_code, 404)

    # 기본 단기 기억 범위를 넘은 이전 질문은 첫 문장만 발췌한다.
    async def test_excerpt(self):
        for i in range(12):
            await self.client.post("/api/chat", json=dict(provider="ollama", prompt=f"시작{i}. 상세{i}!"))
        context = self.send.call_args.args[1]
        self.assertEqual(context[0]["role"], "system")
        self.assertIn("시작0", context[0]["content"])
        self.assertNotIn("상세0", context[0]["content"])
        self.assertEqual(len(context), 22)

    # 상태 조회와 API 문서 응답, 인증 키 노출 여부를 확인한다.
    async def test_status(self):
        self.assertEqual((await self.client.get("/api/health")).status_code, 200)
        models = await self.client.get("/api/models")
        self.assertNotIn("secret-test-key", models.text)
        self.assertTrue(models.json()["models"][0]["configured"])
        self.assertEqual((await self.client.get("/openapi.json")).status_code, 200)

    # 연속 대화 저장과 세션별 기록 조회를 검증한다.
    async def test_chat(self):
        scope = dict(provider="ollama", session="한글")
        for prompt in ["첫 질문", "둘째 질문"]:
            reply = await self.client.post("/api/chat", json=dict(scope, prompt=prompt))
            self.assertEqual(reply.json()["answer"], "답변")
        self.assertEqual(len(self.send.call_args.args[1]), 4)
        sessions = (await self.client.get("/api/sessions")).json()
        self.assertEqual(sessions, [dict(scope, model="demo", turns=2)])
        history = await self.client.get("/api/history", params=dict(scope, model="demo"))
        self.assertEqual(history.json()[0]["prompt"], "첫 질문")
        other = await self.client.get("/api/history", params=dict(scope, model="other"))
        self.assertEqual(other.json(), history.json())
        self.assertEqual(history.json()[0]["model"], "demo")
        remote = dict(provider="openai", session="한글")
        self.assertEqual((await self.client.get("/api/history", params=remote)).status_code, 422)
        rows = await self.client.get("/api/history", params=dict(remote, model="demo"))
        self.assertEqual(rows.json(), [])

    # 잘못된 요청과 모델 오류의 응답 및 저장 여부를 확인한다.
    async def test_errors(self):
        for name, prompt, code in [("ollama", " ", 422), ("unknown", "x", 422),
                                   ("openai", "x", 503)]:
            r = await self.client.post("/api/chat", json=dict(provider=name, prompt=prompt))
            self.assertEqual(r.status_code, code)
        self.send.assert_not_called()
        self.send.side_effect = RuntimeError("secret-test-key")
        r = await self.client.post("/api/chat", json=dict(provider="ollama", prompt="x"))
        self.assertEqual(r.status_code, 502)
        self.assertNotIn("secret-test-key", r.text)
        self.assertEqual((await self.client.get("/api/sessions")).json(), [])
