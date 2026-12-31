using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

// 말풍선 작업은 생성·단일 구간 수정과 해당 작업의 복원만 허용한다.
sealed partial class Bubble {
    PetReview review;
    readonly System.Windows.Threading.DispatcherTimer approvalDeadline=new System.Windows.Threading.DispatcherTimer {
        Interval=TimeSpan.FromMinutes(5)
    };
    StackPanel buttons;
    string pending;
    public bool Working { get; private set; }

    // 답변, 작업, 이력 조회 중에는 업데이트를 위한 종료를 미룬다.
    public bool Occupied { get { return Working || busy || loading || resetting; } }

    // 경로 확인과 생성 취소에 사용하는 작은 버튼을 만든다.
    static Button Choice(string text) {
        return new Button { Content=text, Width=122, Height=32, Margin=new Thickness(3,4,3,8) };
    }

    // 만료되거나 취소된 승인 화면에서는 이전 번호를 전송하지 않는다.
    void ClearApproval() {
        approvalDeadline.Stop();
        pending=null;
        if(buttons!=null) { messages.Children.Remove(buttons); buttons=null; }
        if(review!=null) {
            var old=review;
            review=null;
            old.Close();
        }
    }

    // 버튼과 작업을 같은 프로세스의 일회용 승인 번호에 묶는다.
    void Respond(PetEngine worker,string nonce,bool accepted,int selection=-1) {
        if(closing || active!=worker || pending!=nonce || String.IsNullOrEmpty(nonce)) return;
        ClearApproval();
        phase=accepted ? "처리 중" : "취소 중";
        Feel("think");
        worker.Respond(nonce,accepted,selection);
    }

    // 접힌 상태라면 큰 창을 강제로 띄우지 않고 다음 열기까지 기다린다.
    void Approval(PetEngine worker,PetPacket item,bool undo,bool editing) {
        ClearApproval();
        pending=item.approval;
        approvalDeadline.Start();
        phase="승인 대기 · 5분 이내";
        Feel("review");
        buttons=new StackPanel { Orientation=Orientation.Horizontal };
        var cancel=Choice("취소");
        cancel.Click+=(s,e)=>Respond(worker,item.approval,false);
        buttons.Children.Add(cancel);
        if(item.name=="PLAN") {
            Say(item.message,false);
            var next=Choice("계속");
            next.Click+=(s,e)=>Respond(worker,item.approval,true);
            buttons.Children.Add(next);
        } else if(item.name=="EDIT" || item.name=="TARGET" || item.type=="COMMAND_REVIEW") {
            var open=Choice(item.name=="TARGET" ? "수정 위치 선택" : item.type=="COMMAND_REVIEW" ? "명령 검토" : "전체 내용 검토");
            open.Click+=(s,e)=>{
                if(pending!=item.approval) return;
                if(review!=null) { review.Activate(); return; }
                var dialog=review=new PetReview(item,undo,editing) { Owner=this,Topmost=Topmost };
                dialog.Closed+=(a,b)=>{
                    if(review!=dialog) return;
                    review=null;
                    Respond(worker,item.approval,dialog.Accepted,dialog.Selection);
                };
                dialog.Show();
            };
            buttons.Children.Add(open);
            if(IsVisible) open.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        } else { Respond(worker,item.approval,false); return; }
        messages.Children.Add(buttons);
        scroll.ScrollToEnd();
    }

    // 작업 번호와 프로젝트가 일치할 때만 되돌리기 요청을 보낸다.
    void AddUndo(long id,bool editing,StackPanel verification) {
        int owner=project;
        var undo=Choice("되돌리기 #"+id);
        undo.Click+=async (s,e)=>{
            if(project!=owner || busy || loading || resetting || closing) return;
            undo.IsEnabled=false;
            if(!await FileAction("undo "+id,"작업 #"+id+(editing ? " 수정 되돌리기" : " 생성 되돌리기"),true,editing))
                undo.IsEnabled=true;
            else if(verification!=null) verification.IsEnabled=false;
        };
        messages.Children.Add(undo);
    }

    // 완료 패킷과 작업 결과를 구분한다. PARTIAL은 사용자가 경로를 확인해야 한다.
    async Task<bool> FileAction(string goal,string question,bool undo,bool editing=false) {
        bool locating=goal.StartsWith("pet-find ",StringComparison.Ordinal);
        editing=editing || locating || goal.StartsWith("pet-edit ",StringComparison.Ordinal);
        busy=Working=true;
        projects.IsEnabled=false;
        send.Content="중지";
        Say(question,true);
        phase=locating ? "관련 코드 탐색 중" : "작업 준비 중";
        Feel("think");
        watch.Restart();
        clock.Start();
        var worker=active=new PetEngine();
        long id=0;
        string state="",result="",target="";
        bool completed=false,writing=false;
        try {
            await worker.Run(new { action="agent",mode="agent",session=room,project_id=project,goal,resume=0 },item=>{
                if(closing) return;
                if(item.type=="TASK") {
                    id=item.task_id;
                    state=item.state;
                    if(state=="APPLYING") { writing=true; phase="저장 중"; }
                    if(state=="PROPOSING") phase="내용 준비 중";
                    if(state=="VERIFYING") phase="결과 확인 중";
                    if(state=="FAILED" || state=="PARTIAL" || state=="DONE") {
                        if(item.message!="#"+id+" "+state) {
                            if(state=="DONE") result=item.message;
                            else Note(item.message,true);
                        }
                    }
                } else if(item.type=="AGENT_REVIEW") {
                    if(item.target!=null) target=item.target;
                    Approval(worker,item,undo,editing);
                } else if(item.type=="COMPLETED") {
                    state=item.state;
                    completed=state=="DONE";
                } else if(item.type=="ERROR") Note(Detail(item),true);
            });
        } catch(Exception ex) {
            if(!closing) Note(Reason(ex),true);
        } finally {
            ClearApproval();
            active=null;
            busy=Working=false;
            clock.Stop();
            send.Content="보내기";
            send.IsEnabled=projects.IsEnabled=true;
        }
        if(closing) return false;
        if(completed) {
            Say(result=="" ? "작업 완료 #"+id : result,false);
            if(!undo && id>0) {
                var verification=goal.StartsWith("mkdir ",StringComparison.Ordinal) ? null : AddVerification(id);
                AddUndo(id,editing,verification);
            }
        } else if(writing || state=="PARTIAL") {
            Note("일부 작업이 반영되었을 수 있습니다. 작업 #"+id+" 경로 확인 · "+target,true);
        }
        status.Text=completed ? "작업 완료" : state=="FAILED" ? "작업 실패" : "작업 중단";
        Feel(completed ? "done" : "error");
        if(!IsVisible && Finished!=null) Finished(completed);
        scroll.ScrollToEnd();
        return completed;
    }
}
