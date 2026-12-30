"""명령 실행 승인 조건과 실제 자식 프로세스 종료 결과를 확인한다."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Timer
import unittest
from unittest.mock import patch

from ra_free.core.cancellation import Cancellation, Cancelled
from ra_free.rag.index import register
from ra_free.tools import commands
from ra_free.tools.builtin import TOOLS


class CommandTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.root = base/"project"
        (self.root/"tests").mkdir(parents=True)
        self.db = base/"test.db"
        self.key = register(self.db, str(self.root))
        self.token = Cancellation()

    def execute(self, code, **options):
        item = commands.Plan(self.root, "check", (sys.executable, "-B", "-c", code), ())
        return commands.execute(item, self.token, **options)

    def test_no_shell(self):
        for kind in ("test && echo hello", "test -s ..", "../check", None):
            with self.assertRaises(ValueError):
                commands.plan(self.db, self.key, kind)
        TOOLS.switch(self.db, False, "suggest_check")
        with self.assertRaises(ValueError):
            commands.plan(self.db, self.key, "test")

    def test_wrong_nonce(self):
        req = dict(kind="test", project_id=self.key)
        bad = dict(action="approve_command", approved=True, approval="wrong")
        with self.assertRaises(Cancelled):
            commands.confirm(req, self.db, lambda event: None, iter([json.dumps(bad)]), self.token)

    def test_empty(self):
        item = commands.plan(self.db, self.key, "test")
        self.assertEqual(commands.execute(item, self.token)["state"], "no_tests")

    def test_failure(self):
        result = self.execute("import sys; print('oops', file=sys.stderr); sys.exit(7)")
        self.assertEqual((result["state"], result["exit_code"]), ("failed", 7))
        self.assertIn("oops", result["content"])

    def test_limits(self):
        result = self.execute("print('x'*10000)", limit=512)
        self.assertEqual((result["state"], len(result["content"])), ("output_limit", 512))
        result = self.execute("import time; time.sleep(10)", seconds=0.2)
        self.assertEqual(result["state"], "timeout")

    def test_cancel(self):
        timer = Timer(0.4, self.token.cancel)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(Cancelled):
            self.execute("import time; time.sleep(20)")

    def test_changed_plan(self):
        req = dict(kind="test", project_id=self.key)
        approved = []
        def review(event):
            approved.append(json.dumps(dict(action="approve_command", approved=True, approval=event["approval"])))
            TOOLS.switch(self.db, False)
        with self.assertRaises(ValueError):
            commands.confirm(req, self.db, review, (answer for answer in approved), self.token)

    def test_model_suggests_only(self):
        from types import SimpleNamespace
        with patch("ra_free.tools.commands.subprocess.Popen") as launch:
            proposal = commands.suggest({"kind": "test"}, SimpleNamespace(path=self.db, project_id=self.key))
            launch.assert_not_called()
        self.assertEqual(proposal["command"], "/run test")

    def test_diagnosis(self):
        from desktop_bridge import diagnose
        events = []
        with patch("ra_free.providers.settings", return_value=("local", None)), patch(
                "ra_free.ollama_stream.stream", return_value=(("DELTA", {"content": "오류"}) for _ in range(1))) as call:
            diagnose(dict(project_id=self.key, content="example failure"), self.db, events.append, self.token)
        self.assertEqual([e["type"] for e in events], ["START", "DELTA", "COMPLETED"])
        self.assertEqual(call.call_args.args[0], "local")
        self.assertEqual(len(call.call_args.args), 3)
