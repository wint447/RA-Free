using System;
using System.Threading.Tasks;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Interop;
using Forms = System.Windows.Forms;

// 색인 결과에서 화면에 필요한 값
public class PetReport { public int files; public bool truncated; public string[] failures; }

// 말풍선에서 프로젝트 폴더를 등록한다.
sealed partial class Bubble {
    public int SelectedProject { get { return project; } }
    // 폴더 추가 버튼은 프로젝트 목록을 바꿀 수 있을 때만 누를 수 있다.
    void ConnectAdd() {
        var add=(Button)view.FindName("AddFolder");
        add.SetBinding(IsEnabledProperty,new Binding("IsEnabled") { Source=projects });
        add.Click+=async (s,e)=>{
            string path=PickFolder();
            if(path!=null) await Register(path);
        };
    }

    // 말풍선 위에 폴더 선택 창을 열고 취소하면 null을 돌려준다.
    string PickFolder() {
        using(var dialog=new Forms.FolderBrowserDialog { Description="AI가 참고할 프로젝트 폴더를 선택하세요.",ShowNewFolderButton=false }) {
            var owner=new Forms.NativeWindow();
            owner.AssignHandle(new WindowInteropHelper(this).Handle);
            try { return dialog.ShowDialog(owner)==Forms.DialogResult.OK ? dialog.SelectedPath : null; }
            finally { owner.ReleaseHandle(); }
        }
    }

    // 선택한 프로젝트를 등록하고 파일을 색인한다.
    async Task Register(string path) {
        if(busy || loading || closing || PetSettings.Managing) return;
        // 색인 중에는 초기화와 대화 전환을 막고 중지만 받는다.
        busy=Working=loading=true;
        projects.IsEnabled=fresh.IsEnabled=false;
        send.Content="중지";
        phase= "폴더 등록 중…";
        Feel("think");
        watch.Restart();
        clock.Start();
        int id=0;
        PetReport report=null;
        string failure=null;
        var worker=active=new PetEngine();
        try {
            var request=new { action="reindex",path };
            await worker.Run(request,item=>{
                if(item.type=="START") id=item.project_id;
                else if(item.type=="INDEX_PROGRESS") phase="파일 색인 "+item.done+"/"+item.total;
                else if(item.type=="COMPLETED") report=item.report;
                else if(item.type=="ERROR") failure=Detail(item);
            });
        } catch(Exception ex) { if(!worker.Forced) failure=Reason(ex); }
        clock.Stop();
        active=null;
        busy=Working=loading=false;
        if(closing) return;
        send.Content="보내기";
        send.IsEnabled=projects.IsEnabled=fresh.IsEnabled=true;
        Feel(failure!=null ? "error" : report!=null ? "done" : "idle");
        status.Text=failure!=null ? "폴더 추가 실패" : report!=null ? "폴더 추가 완료" : "색인 중단됨";
        if(id>0) {
            project=id;
            hinted=false;
            SaveText(Chosen,id.ToString());
            await Prepare();
            if(closing) return;
        }
        if(failure!=null) Note(failure,true);
        else if(report==null) Note(id>0 ? "색인을 중단했습니다. 폴더는 등록되었으며 다음 질문 때 색인합니다." : "폴더 추가를 취소했습니다.",false);
        else Note(Summary(report),report.files==0);
        scroll.ScrollToEnd();
        if(!IsVisible && Finished!=null) Finished(failure==null);
    }

    // 색인한 파일 수와 빠진 파일이 있는지 알린다.
    static string Summary(PetReport report) {
        if(report.files==0) return "폴더를 추가했지만 읽을 수 있는 파일이 없습니다.";
        int failed=report.failures==null ? 0 : report.failures.Length;
        return "폴더를 추가했습니다. 파일 "+report.files+"개를 참고할 수 있습니다."
            +(failed>0 ? "\n읽지 못했거나 제외한 파일 "+failed+"개" : "")
            +(report.truncated ? "\n파일이 많아 일부만 색인했습니다." : "");
    }
}
