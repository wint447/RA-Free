"""모델이 직접 변경할 수 없는 실행 한도와 상태 전이."""
LIMITS = dict(requests=8, inferences=16, tool_calls=18, edits=2, checks=2, active_ms=600000, external_cost=0)
FINAL = {"DONE","PARTIAL","CANCELLED","FAILED"}
NEXT = {
    "PLANNING": {"WAIT_PLAN","DONE"},
    "WAIT_PLAN": {"PROPOSING"},
    "PROPOSING": {"WAIT_EDIT"},
    "WAIT_EDIT": {"APPLYING","PROPOSING"},
    "APPLYING": {"WAIT_COMMAND","VERIFYING"},
    "WAIT_COMMAND": {"VERIFYING"},
    "VERIFYING": {"ANALYZING","DONE"},
    "ANALYZING": {"PROPOSING"},
    "INTERRUPTED": {"PLANNING","PROPOSING","WAIT_COMMAND"},
    "BLOCKED": {"PLANNING","PROPOSING","WAIT_COMMAND"},
}
READ = {"find_files","search_files","read_file"}


def validate(task, target, evidence):
    """상태와 검증 근거가 일치할 때만 다음 단계로 진행한다."""
    if task.state in FINAL or target not in NEXT[task.state] | {"PARTIAL","CANCELLED","FAILED","INTERRUPTED","BLOCKED"}:
        raise ValueError("현재 작업 상태에서 허용되지 않는 전환입니다.")
    if task.mode == "plan" and target not in FINAL | {"BLOCKED","INTERRUPTED","PLANNING"}:
        raise ValueError("계획 모드에서는 변경하거나 실행할 수 없습니다.")
    if task.state == "APPLYING" and target == "VERIFYING" and not (task.plan_json.get("creation") or task.plan_json.get("restore_task") or task.plan_json.get("pet_edit")):
        raise ValueError("수정 작업은 검증 명령 승인이 필요합니다.")
    if target == "DONE" and task.mode != "plan":
        if task.plan_json.get("pet_edit"):
            if (task.state!="VERIFYING" or not task.plan_json.get("saved")
                    or not evidence.get("after_hash") or evidence["after_hash"]!=task.plan_json.get("applied")):
                raise ValueError("말풍선 수정은 저장한 내용 검증이 필요합니다.")
            return
        if task.plan_json.get("restore_task"):
            if (task.state!="VERIFYING" or not task.plan_json.get("restored")
                    or not evidence.get("after_hash") or evidence["after_hash"]!=task.plan_json.get("restore_hash")):
                raise ValueError("복원 결과를 확인해야 합니다.")
            return
        if task.plan_json.get("creation"):
            if (task.state != "VERIFYING" or task.plan_json.get("created") != task.target_path
                    or not evidence.get("creation_verified")
                    or task.plan_json["creation"] == "create" and evidence.get("after_hash") != task.plan_json["expected"]):
                raise ValueError("생성 결과 검증이 필요합니다.")
            return
        if (task.state != "VERIFYING" or evidence.get("verification_state") != "passed"
                or evidence.get("exit_code") != 0 or not evidence.get("after_hash")
                or evidence.get("after_hash") != task.plan_json.get("applied")):
            raise ValueError("저장된 파일과 테스트 통과 기록이 모두 필요합니다.")
