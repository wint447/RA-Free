import os
from time import monotonic
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session
from .. import db_engine
from ..dialect import write_lock
from ..models import GenerationRun
from ...diagnostics import event


# Windows에서는 신호 전송 없이 프로세스 종료 여부만 확인한다.
def alive(pid):
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


# 소유 프로세스가 종료된 요청만 중단 상태로 복구한다.
def recover(db):
    active = GenerationRun.status.in_(("PENDING", "GENERATING"))
    for pid in db.scalars(select(GenerationRun.owner_pid).where(active).distinct()).all():
        if not alive(pid):
            db.execute(update(GenerationRun).where(active, GenerationRun.owner_pid == pid)
                       .values(status="INTERRUPTED", finish_reason="process_exit"))
            event("generation.recovered", code="PROCESS_EXIT")


# 요청별 상태와 통계를 짧은 트랜잭션으로 저장한다.
class Run:
    # 모델 호출 전에 상태 행을 생성한다. 외부 요청은 예산 확인과 예약을 한 번에 처리한다.
    def __init__(self, path, rid, scope, project_id, mode, start, reserved=None, check=None):
        self.engine = db_engine(path)
        self.rid = rid
        self.start = start
        self.stats = {}
        with Session(self.engine) as db, db.begin():
            if check:
                # 다른 창이 같은 잔액을 동시에 쓰지 못하도록 읽기 전에 쓰기 잠금을 얻는다.
                write_lock(db.connection())
                check(db)
            db.add(GenerationRun(request_id=rid, owner_pid=os.getpid(), provider=scope[0],
                                 model=scope[1], session=scope[2], project_id=project_id,
                                 mode=mode, status="PENDING", reserved_cost=reserved))

    # 첫 응답과 최신 부분 답변을 주기적으로 반영한다.
    def checkpoint(self, partial=None):
        with self.engine.begin() as db:
            db.execute(update(GenerationRun).where(GenerationRun.request_id == self.rid)
                       .values(status="GENERATING", partial=partial, **self.stats))

    # 정상 완료는 메시지 저장 트랜잭션에 참여하고 중단은 별도로 처리한다.
    def finish(self, status, partial=None, code=None, db=None, message_id=None):
        values = dict(self.stats, status=status, partial=partial or None, error_code=code,
                      total_duration_ms=round((monotonic()-self.start)*1000), message_id=message_id)
        if status != "COMPLETED":
            values["finish_reason"] = status.lower()
        stmt = update(GenerationRun).where(GenerationRun.request_id == self.rid).values(**values)
        if db is not None:
            db.execute(stmt)
        else:
            with self.engine.begin() as conn:
                conn.execute(stmt)

    # 복구 기록 실패가 원래 오류를 가리지 않게 처리한다.
    def abort(self, status, partial=None, code=None):
        try:
            self.finish(status, partial, code)
        except Exception as exc:
            event("checkpoint.failed", exc=exc)
