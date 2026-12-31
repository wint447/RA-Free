using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

// 파일 저장과 검증은 각각 별도 요청으로 처리한다. 실행 인자는 Python 실행기에서만 정한다.
sealed partial class Bubble {
    // 생성·수정 성공 직후 해당 작업에 연결된 검증 선택지를 추가한다.
    StackPanel AddVerification(long id) {
        int owner=project;
        var bar=new StackPanel { Orientation=Orientation.Horizontal };
        var choice=new ComboBox { Width=170,Height=32,Margin=new Thickness(3,4,3,8),VerticalContentAlignment=VerticalAlignment.Center };
        var kinds=new[]{"test","pytest","check","build","desktop"};
        foreach(string label in new[]{"unittest 테스트","pytest 테스트","Python 문법 검사","Python 패키지 빌드","RA-Free 앱 빌드"})
            choice.Items.Add(label);
        choice.SelectedIndex=0;
        var run=Choice("검증 검토");
        run.Width=94;
        run.Click+=async (s,e)=>{
            if(busy || loading || resetting || closing || owner!=project || !bar.IsEnabled || choice.SelectedIndex<0) return;
            bar.IsEnabled=false;
            try { await VerifySaved(id,kinds[choice.SelectedIndex]); }
            finally { bar.IsEnabled=true; }
        };
        bar.Children.Add(choice);
        bar.Children.Add(run);
        messages.Children.Add(bar);
        return bar;
    }

    // 프로세스 종료와 검증 성공을 구분하고 테스트가 없으면 통과로 표시하지 않는다.
    static string Verdict(PetPacket result) {
        switch(result.state) {
            case "passed": return result.exit_code==0 ? "통과" : "결과 확인 필요";
            case "failed": return "실패";
            case "no_tests": return "테스트 0건";
            case "timeout": return "시간 초과";
            case "output_limit": return "출력 한도 초과";
            case "changed": return "파일 변경 · 재확인 필요";
            default: return "결과 확인 필요";
        }
    }

    // 전체 출력은 말풍선에 길게 붙이지 않고 읽기 전용 큰 창에서 다시 열 수 있게 한다.
    void ShowReport(long id,string kind,PetPacket result) {
        string title="#"+id+" · "+kind+" · "+Verdict(result)+" · 종료 코드 "+result.exit_code
            +" · "+(result.elapsed_ms/1000.0).ToString("0.00")+"초";
        Note(title,result.state!="passed" || result.exit_code!=0);
        string text=String.IsNullOrWhiteSpace(result.content) ? "출력 없음" : result.content;
        var button=ReaderButton("검증 결과 보기",text,null,0,title);
        messages.Children.Add(button);
        if(IsVisible) button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
    }

    // 경로 및 명령 확인이 끝난 동일한 프로세스로만 일회용 승인 번호를 전달한다.
    async Task VerifySaved(long id,string kind) {
        busy=Working=true;
        projects.IsEnabled=false;
        send.Content="중지";
        phase="검증 정보 확인 중";
        Feel("think");
        watch.Restart();
        clock.Start();
        var worker=active=new PetEngine();
        PetPacket result=null;
        bool cancelled=false;
        try {
            await worker.Run(new { action="command",project_id=project,task_id=id,kind },item=>{
                if(closing) return;
                switch(item.type) {
                    case "COMMAND_REVIEW": Approval(worker,item,false,false); break;
                    case "START": phase=kind+" 실행 중"; break;
                    case "COMPLETED": result=item; break;
                    case "CANCELLED": cancelled=true; break;
                    case "ERROR": Note(Detail(item),true); break;
                }
            });
        } catch(Exception ex) {
            if(!closing) Note(worker.Forced ? "검증 실행을 강제 중지했습니다." : Reason(ex),true);
        } finally {
            ClearApproval();
            clock.Stop();
            active=null;
            busy=Working=false;
            send.Content="보내기";
            send.IsEnabled=projects.IsEnabled=true;
        }
        if(closing) return;
        bool ok=result!=null && result.state=="passed" && result.exit_code==0;
        Feel(ok ? "done" : cancelled ? "idle" : "error");
        if(result!=null) {
            status.Text=kind+" · "+Verdict(result);
            ShowReport(id,kind,result);
        } else {
            status.Text=cancelled ? "검증 취소" : "검증 오류";
            if(cancelled) Note("검증을 취소했습니다. 저장한 파일은 유지됩니다.",false);
        }
        scroll.ScrollToEnd();
        if(!IsVisible && Finished!=null && !cancelled) Finished(ok);
    }
}
