"""작업 상태와 단계 이력을 한 트랜잭션으로 기록한다."""
from datetime import datetime, timezone
import os

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...agent.policy import FINAL, LIMITS, validate
from ..models import AgentTask as Task, AgentStep as Step
from .runs import alive


def create(engine, project, session, goal, model, mode="agent", target=None):
    """작업 중복 시작은 프로젝트별 고유 인덱스로 막는다."""
    if not project or not goal.strip() or len(goal)>4000 or mode not in ("plan","agent"):
        raise ValueError("프로젝트와 1~4000자 작업 요청을 확인하세요.")
    path, start, end = target or (None,None,None)
    try:
        with Session(engine, expire_on_commit=False) as db, db.begin():
            task = Task(project_id=project, session=session, goal=goal, model=model, mode=mode,
                        updated_at=datetime.now(timezone.utc), limits_json=LIMITS.copy(), plan_json={"owner":os.getpid()}, target_path=path,
                        start_line=start, end_line=end)
            db.add(task)
            db.flush()
            return task
    except IntegrityError as exc:
        raise ValueError("프로젝트와 진행 중인 작업을 확인하세요. /tasks에서 조회할 수 있습니다.") from exc


def get(engine, project, key):
    with Session(engine) as db:
        row = db.scalar(select(Task).where(Task.id==key, Task.project_id==project))
        if not row:
            raise ValueError("해당 프로젝트에서 작업을 찾지 못했습니다.")
        return row


def recent(engine, project):
    with Session(engine) as db:
        return list(db.scalars(select(Task).where(Task.project_id==project)
            .order_by(Task.updated_at.desc(),Task.id.desc()).limit(30)))


def move(engine, task, target, *, meta=None, elapsed=0, operation_id=None, **evidence):
    """승인을 기다리는 동안 DB 잠금을 유지하지 않고 예상 버전이 맞을 때만 진행한다."""
    validate(task, target, {**evidence, "creation_verified":(meta or {}).get("creation_verified")})
    # Windows에서 시계 보정이 일어나도 단계 종료 시각이 시작보다 앞서지 않게 한다.
    started = task.updated_at
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    now = max(datetime.now(timezone.utc), started)
    plan = {**task.plan_json, **(meta or {}), "owner":os.getpid(), "previous":task.state}
    changes = dict(state=target, version=task.version+1, updated_at=now,
                   plan_json=plan, active_ms=task.active_ms+max(0,elapsed))
    if "target" in plan:
        changes.update(zip(("target_path", "start_line", "end_line"), plan["target"]))
    if evidence.get("before_hash") and not task.base_hash:
        changes["base_hash"] = evidence["before_hash"]
    status = {"FAILED":"FAILED","INTERRUPTED":"INTERRUPTED","CANCELLED":"CANCELLED",
              "BLOCKED":"FAILED","PARTIAL":"SKIPPED"}.get(target,"COMPLETED")
    with Session(engine, expire_on_commit=False) as db, db.begin():
        changed = db.execute(update(Task).where(Task.id==task.id, Task.project_id==task.project_id,
                Task.version==task.version, Task.state==task.state).values(**changes))
        if changed.rowcount != 1:
            raise ValueError("이미 처리된 작업입니다. /tasks를 확인하세요.")
        db.add(Step(project_id=task.project_id, task_id=task.id, sequence=db.scalar(select(func.count()).select_from(Step).where(Step.task_id==task.id))+1,
                    state=status, kind=task.state+"->"+target, started_at=task.updated_at, finished_at=now,
                    attempt=max(1,plan.get("round",1)), operation_id=operation_id, **evidence))
        db.flush()
        return db.get(Task,task.id)


def live(task):
    """작업을 시작한 프로세스가 아직 살아 있고 끝나지 않았는지 확인한다."""
    return task.state not in FINAL | {"INTERRUPTED","BLOCKED"} and alive(task.plan_json.get("owner",0))


def recover(engine, task):
    """소유 프로세스가 사라졌을 때만 중단 처리한다. 명령이나 파일 쓰기를 다시 실행하지 않는다."""
    if task.state in FINAL | {"INTERRUPTED","BLOCKED"}:
        return task
    if alive(task.plan_json.get("owner",0)):
        raise ValueError("다른 창에서 진행 중인 작업입니다.")
    return move(engine, task, "INTERRUPTED", error_code="PROCESS_EXIT")


def checkpoint(engine, task, meta, elapsed):
    """모델·도구 호출 전에 누적 한도를 기록해 재개 시 초기화되지 않도록 한다."""
    with Session(engine, expire_on_commit=False) as db, db.begin():
        result = db.execute(update(Task).where(Task.id==task.id, Task.project_id==task.project_id,
            Task.version==task.version, Task.state==task.state).values(plan_json={**task.plan_json, **meta},
            active_ms=task.active_ms+elapsed, version=task.version+1, updated_at=datetime.now(timezone.utc)))
        if result.rowcount != 1:
            raise ValueError("작업이 다른 창에서 처리되었습니다.")
        return db.get(Task, task.id)
