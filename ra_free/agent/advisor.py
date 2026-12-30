"""승인된 Gemini 계획 한 건을 로컬 작업의 참고 자료로만 전달한다."""
from ..core.cancellation import Cancelled
from .. import external
from ..engine import chat
from ..database.repositories import tasks


class StageToken:
    """외부 호출 종료 시 전체 작업의 취소 기능까지 닫히지 않게 한다."""
    def __init__(self, parent):
        self.check = parent.check
        self.attached = parent.attached

    def finish(self):
        """상위 작업 취소 여부만 확인한다."""
        try:
            self.check()
            return True
        except Cancelled:
            return False


def consult(m):
    """전송 전 예상 상한, 프로젝트, 메시지를 확인하고 승인 요청을 재사용하지 않는다."""
    task = m.task
    if task.plan_json.get("advice"):
        return task.plan_json["advice"]
    if task.plan_json.get("sent"):
        raise ValueError("외부 요청이 이미 시작되었습니다. 중복 전송하지 않습니다.")
    prompt = "다음 작업을 위한 간결한 변경 계획만 제안하세요. 도구를 실행하지 마세요.\n" + task.goal.split(None,1)[1]
    session = f"agent-{task.id}-plan"
    estimate = external.preview(m.db,"gemini",session,prompt,m.project)
    if estimate["max_cost"] is None:
        raise ValueError("외부 요금 상한을 확인할 수 없습니다.")
    m.approve("EXTERNAL","Gemini 계획 요청",estimate=estimate)
    m.consume("requests")
    m.consume("inferences")
    m.task = tasks.checkpoint(m.engine,m.task,dict(sent=True,external_model=estimate["model"],
                             approved_usd=estimate["max_cost"]),m.elapsed())
    stats = {}
    answer = chat("gemini",session,prompt,m.db,project_id=m.project,cancel=StageToken(m.token),
                  check=external.verify(estimate["approval"],m.project),stats=stats)
    if not answer.strip() or stats.get("finish_reason")=="length":
        raise ValueError("외부 계획이 완성되지 않았습니다.")
    m.task = tasks.checkpoint(m.engine,m.task,dict(advice=answer[:1200]),m.elapsed())
    m.note("Gemini 계획 제안 · "+answer[:1200])
    return answer[:1200]
