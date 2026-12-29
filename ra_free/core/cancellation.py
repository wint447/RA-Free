from contextlib import contextmanager, suppress
from socket import SHUT_RDWR
from threading import Lock


# 사용자 취소를 통신 장애와 구분한다.
class Cancelled(Exception):
    pass


# 한 요청의 취소와 저장 시작을 동기화하고 대기 중인 소켓을 깨운다.
class Cancellation:
    # 요청마다 독립적인 상태를 생성한다.
    def __init__(self):
        self._lock = Lock()
        self._socket = None
        self._state = "open"

    # 저장이 시작되기 전까지만 취소를 수락한다.
    def cancel(self):
        with self._lock:
            if self._state != "open":
                return False
            self._state = "cancelled"
            if self._socket is not None:
                with suppress(OSError):
                    self._socket.shutdown(SHUT_RDWR)
            return True

    # 취소되었으면 다음 처리 단계에 진입하지 않는다.
    def check(self):
        with self._lock:
            if self._state == "cancelled":
                raise Cancelled

    # 응답 헤더와 본문을 기다리는 동안만 연결을 등록한다.
    @contextmanager
    def attached(self, sock):
        with self._lock:
            if self._state == "cancelled":
                raise Cancelled
            self._socket = sock
        try:
            yield
        finally:
            with self._lock:
                self._socket = None

    # 저장 또는 오류 확정과 취소 요청 사이의 경합을 처리한다.
    def finish(self):
        with self._lock:
            if self._state == "cancelled":
                return False
            self._state = "finished"
            return True
