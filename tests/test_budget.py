"""외부 AI의 일·월·모델별 집계, 월 예산 예약과 오류별 비용 처리를 검증한다."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest
from unittest.mock import patch

import httpx
from sqlalchemy.orm import Session

import desktop_bridge as bridge
from ra_free import external, pricing
from ra_free.api import create_app
from ra_free.database import db_engine, repository
from ra_free.database.models import GenerationRun
from ra_free.database.repositories.runs import Run
from ra_free.engine import chat
from ra_free.providers import http_error

MODEL = "gemini-3.8-flash"


# 네트워크 없이 저장된 요청과 예산만으로 비용 관리를 확인한다.
class BudgetTests(unittest.IsolatedAsyncioTestCase):
    # 가짜 키와 임시 DB를 준비한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.db = base / "test.db"
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo", "GEMINI_MODEL": MODEL,
                                                  "GEMINI_API_KEY": "secret-key"}, clear=True))
        repository.ensure_ready(self.db)

    # 지정한 날짜의 PC 시각 정오에 보낸 외부 요청을 만든다.
    def add(self, rid, day, status="COMPLETED", tokens=(1000, 1000), code=None, reserved=0.01, model=MODEL,
            provider="gemini", pid=None):
        noon = datetime(day.year, day.month, day.day, 12).astimezone(timezone.utc).replace(tzinfo=None)
        with Session(db_engine(self.db)) as db, db.begin():
            db.add(GenerationRun(request_id=rid, owner_pid=pid or os.getpid(), provider=provider, model=model,
                                 session="방", mode="stream", status=status, error_code=code, created_at=noon,
                                 input_tokens=tokens[0], output_tokens=tokens[1], reserved_cost=reserved))

    # 오늘·이번 달·전체와 모델별 금액을 구분하고 요청마다 한 번만 센다.
    def test_summary(self):
        today = date(2027, 1, 15)
        self.add("a", today)
        self.add("b", date(2027, 1, 2))
        self.add("c", date(2026, 12, 31))
        self.add("d", today, model="gemini-other")
        self.add("local", today, provider="ollama")
        data = pricing.summary(self.db, today)
        self.assertEqual((data["today_requests"], data["month_requests"], data["requests"]), (2, 3, 4))
        self.assertAlmostEqual(data["today_cost"], 0.009)
        self.assertAlmostEqual(data["month_cost"], 0.018)
        # 2026년 요청에는 당시 단가를 그대로 적용한다.
        self.assertAlmostEqual(data["cost"], 0.018 + 0.0045)
        rows = {row["model"]: row for row in data["models"]}
        self.assertEqual((rows[MODEL]["month_requests"], rows[MODEL]["month_input"]), (2, 2000))
        self.assertEqual(rows["gemini-other"]["unknown"], 1)
        self.assertEqual([row["date"] for row in data["days"]], ["2027-01-02", "2027-01-15"])

    # 서버가 거절한 요청은 0원, 비용을 모르는 요청과 진행 중인 요청은 예약 금액으로 예산에 잡는다.
    def test_committed(self):
        today = date.today()
        self.add("busy", today, "FAILED", (None, None), "MODEL_BUSY")
        self.add("quota", today, "FAILED", (None, None), "MODEL_QUOTA")
        self.add("stop", today, "CANCELLED", (None, None))
        self.add("cut", today, "FAILED", (None, None), "MODEL_INTERRUPTED")
        self.add("now", today, "GENERATING", (None, None))
        pricing.set_budget(self.db, 1)
        data = pricing.summary(self.db)
        self.assertEqual((data["rejected"], data["unknown"], data["pending"]), (2, 2, 1))
        self.assertAlmostEqual(data["committed"], 0.03)
        self.assertAlmostEqual(data["remaining"], 0.97)
        self.assertEqual(data["cost"], 0)

    # 예산을 넘으면 미리보기와 전송 모두 막고 로컬 대화는 제한하지 않는다.
    def test_limit(self):
        approval = external.preview(self.db, "gemini", "방", "질문")
        self.assertIsNone(approval["budget"])
        pricing.set_budget(self.db, 0.02)
        self.assertEqual(external.preview(self.db, "gemini", "방", "질문")["budget"], dict(limit=0.02, committed=0))
        self.add("old", date.today(), "CANCELLED", (None, None), reserved=0.01)
        with self.assertRaises(pricing.BudgetError):
            external.preview(self.db, "gemini", "방", "질문")
        with patch("ra_free.providers.HTTPSConnection") as conn:
            events = []
            bridge.ask_external(dict(provider="gemini", session="방", prompt="질문", approval=approval["approval"]),
                                events.append, bridge.Cancellation(), self.db)
            conn.assert_not_called()
        self.assertEqual((events[-1]["type"], events[-1]["code"]), ("ERROR", "BUDGET"))
        self.assertIn("BUDGET", bridge.GUIDE)
        self.assertEqual(pricing.summary(self.db)["requests"], 1)
        with patch("ra_free.engine.complete", return_value="답"):
            self.assertEqual(chat("ollama", "방", "질문", self.db), "답")
        with patch.dict(os.environ, GEMINI_MODEL="gemini-other"), self.assertRaises(pricing.BudgetError):
            external.preview(self.db, "gemini", "방", "질문")
        pricing.set_budget(self.db, None)
        external.preview(self.db, "gemini", "방", "질문")

    # 동시에 보낸 여러 요청 중 예산 안에 들어가는 수만 예약된다.
    def test_concurrent(self):
        pricing.set_budget(self.db, 0.035)
        gate, results = Barrier(8), []

        # 모든 스레드가 동시에 최대 0.01달러를 예약한다.
        def reserve(number):
            gate.wait(5)
            try:
                Run(self.db, f"r{number}", ("gemini", MODEL, f"방{number}"), None, "stream", 0,
                    **pricing.reservation(0.01))
                results.append("ok")
            except pricing.BudgetError:
                results.append("budget")

        threads = [Thread(target=reserve, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual((results.count("ok"), results.count("budget")), (3, 5))
        self.assertEqual(pricing.summary(self.db)["pending"], 3)

    # 종료된 창의 진행 중 요청은 비용 미확인으로 정리하고 예약은 유지한다.
    def test_dead_owner(self):
        self.add("dead", date.today(), "GENERATING", (None, None), pid=2 ** 30)
        pricing.set_budget(self.db, 0.015)
        with patch("ra_free.database.repositories.runs.alive", side_effect=lambda pid: pid == os.getpid()):
            with self.assertRaises(pricing.BudgetError):
                Run(self.db, "new", ("gemini", MODEL, "방"), None, "stream", 0, **pricing.reservation(0.01))
            pricing.set_budget(self.db, 1)
            Run(self.db, "new", ("gemini", MODEL, "방"), None, "stream", 0, **pricing.reservation(0.01))
        data = pricing.summary(self.db)
        self.assertEqual((data["requests"], data["unknown"], data["pending"]), (2, 1, 1))

    # 지난달 사용액은 이번 달 예산에 포함하지 않는다.
    def test_month(self):
        first = date.today().replace(day=1)
        self.add("last", first - timedelta(days=1), tokens=(10**7, 10**7))
        pricing.set_budget(self.db, 0.05)
        self.assertEqual(pricing.summary(self.db)["committed"], 0)
        external.preview(self.db, "gemini", "방", "질문")

    # 하루 한도 소진, 분당 제한, 키 오류를 서로 다른 안내로 구분한다.
    def test_quota(self):
        daily = json.dumps(dict(error=dict(status="RESOURCE_EXHAUSTED", details=[dict(violations=[dict(
            quotaId="GenerateRequestsPerDayPerProjectPerModel-FreeTier")])]))).encode()
        minute = daily.replace(b"PerDay", b"PerMinute")
        cases = [(429, daily, "MODEL_QUOTA"), (429, minute, "MODEL_RATE_LIMIT"),
                 (429, b'{"error":{"type":"insufficient_quota"}}', "MODEL_QUOTA"),
                 (400, b'{"error":{"details":"API_KEY_INVALID"}}', "MODEL_AUTH"), (403, b"", "MODEL_AUTH")]
        for status, raw, code in cases:
            self.assertEqual(http_error("gemini", status, raw).code, code)
        self.assertEqual(len({bridge.GUIDE[c] for c in ("MODEL_QUOTA", "MODEL_RATE_LIMIT", "MODEL_AUTH")}), 3)

    # 브리지와 API에서 예산을 바꾸고 잘못된 값과 예산 초과를 거절한다.
    async def test_entrypoints(self):
        self.assertEqual(bridge.handle(dict(action="budget", limit=5), self.db)["cost"]["budget"], 5)
        for value in (0, -1, 10001, "5", True, float("nan")):
            with self.assertRaises(ValueError):
                bridge.handle(dict(action="budget", limit=value), self.db)
        self.assertIsNone(bridge.handle(dict(action="budget", limit=None), self.db)["cost"]["budget"])
        body = dict(provider="gemini", session="방", prompt="질문")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.db)),
                                     base_url="http://127.0.0.1") as client:
            sent = dict(body, approval=(await client.post("/api/chat/preview", json=body)).json()["approval"])
            self.assertEqual((await client.put("/api/engine/budget", json=dict(limit=0))).status_code, 422)
            self.assertEqual((await client.put("/api/engine/budget", json=dict(limit=0.01))).json()["budget"], 0.01)
            self.assertEqual((await client.post("/api/chat/preview", json=body)).status_code, 402)
            self.assertEqual((await client.post("/api/chat", json=sent)).status_code, 402)
            self.assertEqual((await client.get("/api/engine/costs")).json()["requests"], 0)


if __name__ == "__main__":
    unittest.main()
