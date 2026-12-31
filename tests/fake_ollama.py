"""실제 소켓으로 Ollama의 NDJSON 응답을 재현하는 테스트 서버."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread

TEXT = '한글 "따옴표"\n\n```python\nprint("안녕")\n```\n'


# 질문에 포함된 단어에 따라 정해진 응답을 보내고 수신 내용을 기록한다.
class FakeOllama(ThreadingHTTPServer):
    daemon_threads = True

    # 임의 포트에서 서버를 시작한다.
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.waiting = Event()
        self.release = Event()
        self.bodies = []
        self.models = []
        self.pulls = []
        self.fail = None
        Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    # 대기 중인 응답을 풀고 포트를 닫는다.
    def stop(self):
        self.release.set()
        self.shutdown()
        self.server_close()

    # 연결을 먼저 끊는 취소 테스트의 예외 출력을 생략한다.
    def handle_error(self, request, address):
        pass


# 요청 하나의 응답 행을 순서대로 전송한다.
class Handler(BaseHTTPRequestHandler):
    # 접근 로그를 출력하지 않는다.
    def log_message(self, *args):
        pass

    # 본문 조각 또는 임의의 행을 즉시 전송한다.
    def line(self, value):
        if isinstance(value, str):
            value = json.dumps(dict(message=dict(content=value), done=False)).encode() + b"\n"
        self.wfile.write(value)
        self.wfile.flush()

    # 테스트가 지정한 설치 모델 목록을 반환한다.
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(models=self.server.models, version="test")).encode())

    # 질문의 마지막 단어로 응답 방식을 선택한다.
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.bodies.append(body)
        if self.path == "/api/pull":
            self.send_response(200)
            self.end_headers()
            for row in self.server.pulls:
                if row == "wait":
                    self.server.release.wait(10)
                else:
                    self.line(json.dumps(row).encode() + b"\n")
            return
        if self.server.fail:
            self.send_response(self.server.fail[0])
            self.end_headers()
            self.wfile.write(json.dumps(dict(error=self.server.fail[1])).encode())
            return
        mode = body["messages"][-1]["content"].split()[-1]
        if mode == "before":
            self.server.waiting.set()
            self.server.release.wait(10)
        self.send_response(404 if mode == "missing" else 200)
        self.end_headers()
        if mode == "missing":
            return
        if mode == "tool":
            # 도구를 요청하고 결과를 받은 다음 요청에서 본문을 보낸다.
            call = dict(function=dict(name="calculate", arguments=dict(expression="6*7")))
            self.line(json.dumps(dict(message=dict(content="", tool_calls=[call]), done=False)).encode() + b"\n")
            self.line(json.dumps(dict(done=True, done_reason="stop", prompt_eval_count=5, eval_count=1,
                                      eval_duration=10**6)).encode() + b"\n")
            return
        for char in TEXT:
            self.line(char)
            if mode == "hold" and char == TEXT[0]:
                self.server.waiting.set()
                self.server.release.wait(10)
        if mode == "cut":
            self.line(b'{"message":{"content":"x"')
            return
        if mode == "fail":
            self.line(b'{"error":"private-model-error"}\n')
            return
        self.line(b"\n")
        self.line(json.dumps(dict(done=True, done_reason="length" if mode == "limit" else "stop",
                                  prompt_eval_count=5, eval_count=len(TEXT),
                                  eval_duration=10**9)).encode() + b"\n")
