using System;
using System.Diagnostics;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

// 설정 창의 대화 백업, 복원과 모델 실행 확인
sealed partial class PetSettings {
    ComboBox backups;
    Button saveBackup, restore, tryModel;
    Border backupCard, restoreAsk;
    TextBlock restoreText, backupStatus;

    // 복원이 끝나면 말풍선과 기억 관리 창이 새 대화를 읽게 한다.
    public Action Restored;

    // 백업 화면의 버튼을 연결한다. 복원은 한 번 더 확인한다.
    void BindBackups() {
        backups=(ComboBox)view.FindName("Backups");
        saveBackup=(Button)view.FindName("SaveBackup");
        restore=(Button)view.FindName("Restore");
        tryModel=(Button)view.FindName("TryModel");
        backupCard=(Border)view.FindName("BackupCard");
        restoreAsk=(Border)view.FindName("RestoreAsk");
        restoreText=(TextBlock)view.FindName("RestoreText");
        backupStatus=(TextBlock)view.FindName("BackupStatus");
        backups.SelectionChanged+=(s,e)=>{
            var item=backups.SelectedItem as PetBackup;
            restore.IsEnabled=item!=null && item.state=="ok";
            restoreAsk.Visibility=Visibility.Collapsed;
        };
        saveBackup.Click+=async (s,e)=>await Backup(new { action="backups",op="save" },"백업하는 중…","지금 대화를 백업했습니다.",false);
        restore.Click+=(s,e)=>{
            var item=backups.SelectedItem as PetBackup;
            if(item==null) return;
            restoreText.Text=item+"\n\n이 시점으로 되돌릴까요? 그 뒤에 나눈 대화는 목록에서 사라지고, 그 뒤에 지운 대화는 다시 나타납니다. 지금 대화는 '복원 전' 백업으로 남겨 다시 돌아올 수 있습니다.";
            restoreAsk.Visibility=Visibility.Visible;
        };
        ((Button)view.FindName("RestoreNo")).Click+=(s,e)=>restoreAsk.Visibility=Visibility.Collapsed;
        ((Button)view.FindName("RestoreYes")).Click+=async (s,e)=>{
            var item=backups.SelectedItem as PetBackup;
            if(item!=null) await Backup(new { action="backups",op="restore",id=item.id },"백업을 검사하고 복원하는 중…",item.time+" 시점으로 복원했습니다.",true);
        };
        tryModel.Click+=async (s,e)=>await TryModel();
    }

    // 백업 목록을 채운다. PostgreSQL을 쓰는 개발 환경에서는 숨긴다.
    void ShowBackups(PetBackup[] rows) {
        backupCard.Visibility=rows==null ? Visibility.Collapsed : Visibility.Visible;
        restoreAsk.Visibility=Visibility.Collapsed;
        backups.ItemsSource=rows;
        backups.IsEnabled=rows!=null && rows.Length>0;
        backups.SelectedItem=rows==null ? null : rows.FirstOrDefault(x=>x.state=="ok");
        if(rows!=null && rows.Length==0) backupStatus.Text="아직 백업이 없습니다. 지금 백업을 눌러 만들어 두세요.";
    }

    // 다른 작업이 없을 때만 백업하거나 복원한다. 끝날 때까지 창과 앱을 닫지 못하게 한다.
    async Task Backup(object request,string working,string done,bool reload) {
        if(busy || Managing || PetSetup.Downloading || (AllowStorage!=null && !AllowStorage())) {
            backupStatus.Text="현재 작업이 끝난 후 다시 시도하세요.";
            return;
        }
        Managing=true;
        view.IsEnabled=false;
        restoreAsk.Visibility=Visibility.Collapsed;
        backupStatus.Text=working;
        bool ok=false;
        try {
            var reply=await Task.Run(()=>PetEngine.Call(request));
            ShowBackups(reply.backups);
            backupStatus.Text=done;
            ok=true;
        } catch(Exception ex) { backupStatus.Text=Bubble.Reason(ex); }
        finally { Managing=false; view.IsEnabled=true; }
        if(!ok || !reload) return;
        if(Restored!=null) Restored();
        await Inspect();
    }

    // 선택한 모델을 실제로 메모리에 올려 설치 확인만으로 알 수 없는 문제를 구분한다.
    async Task TryModel() {
        if(busy || Managing || PetSetup.Downloading || (AllowStorage!=null && !AllowStorage())) {
            result.Text="현재 작업이 끝난 후 다시 시도하세요.";
            return;
        }
        Managing=true;
        view.IsEnabled=false;
        result.Text="모델 불러오는 중…";
        string state="fail", detail="", code="";
        var time=Stopwatch.StartNew();
        try {
            await new PetEngine().Run(new { action="preload" },x=>{
                if(x.type=="PRELOAD_READY") { state="ok"; detail="실행됨, "+(time.ElapsedMilliseconds/1000.0).ToString("0.0")+"초"; }
                else if(x.type=="PRELOAD_SKIPPED") { state="warn"; detail="모델을 바로 내리는 설정이라 확인하지 않았습니다."; }
                else if(x.type=="ERROR") { detail=Bubble.Detail(x); code=x.code; }
            });
        } catch(Exception ex) { detail=Bubble.Reason(ex); code=PetEngine.Fault(ex)[0]; }
        finally { Managing=false; view.IsEnabled=true; }
        // 여러 번 눌러도 마지막 결과만 남긴다.
        const string name="모델 실행";
        foreach(var old in checks.Children.OfType<DockPanel>().Where(x=>((TextBlock)x.Children[1]).Text==name).ToArray()) checks.Children.Remove(old);
        Add(name,state,detail);
        summary=String.Join("\r\n",(summary ?? Title).Split(new[]{"\r\n"},StringSplitOptions.None).Where(x=>!x.StartsWith(name+" · ")))
            +"\r\n"+name+" · "+state+(code=="" ? "" : " · "+code);
        result.Text=state=="fail" ? "모델 실행 실패" : "모델 확인 완료";
    }
}
