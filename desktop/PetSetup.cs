using System;
using System.Diagnostics;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

// 대화 모델 준비에 필요한 상태와 선택지
public class PetPlan { public PetCheck[] checks; public long size; public string folder; public bool resume, blocked; }
public class PetSetupInfo { public PetPlan plan; public string state, model; public PetModel[] choices, offers, inventory; public string storage; public bool own, vectorReady; }
public class PetModel { public bool managed; public string name, license, note; public long size; }

// 말풍선과 설정 창이 함께 쓰는 모델 선택·내려받기 화면
sealed class PetSetup : StackPanel {
    const string Page="https://ollama.com/download/windows";
    static bool downloading;
    readonly Func<Task> recheck;
    PetEngine worker;
    bool stopped, later;

    // 어느 화면에서든 대화 모델이 바뀌면 알려준다.
    public static event Action Changed;

    // 이 화면에서 내려받는 중인지 알려준다.
    public bool Working { get { return worker!=null; } }

    // 말풍선이나 설정 창에서 모델을 내려받는 중인지 알려준다.
    public static bool Downloading { get { return downloading; } }

    // 다시 확인할 때 부를 동작을 받아 둔다.
    public PetSetup(Func<Task> check) { recheck=check; Margin=new Thickness(4,4,4,8); }

    // 다른 화면에도 바뀐 모델을 반영하게 한다.
    public static void Announce() { if(Changed!=null) Changed(); }

    // 모델이 준비됐으면 추가로 받을 모델만, 아니면 지금 필요한 일을 보여준다.
    public void Display(PetSetupInfo info) {
        if(worker!=null) return;
        Children.Clear();
        if(info==null) return;
        if(info.state=="missing") {
            Write("AI를 실행하는 Ollama가 필요합니다. 설치한 뒤 다시 확인을 누르세요.",false);
            Row(Make("Ollama 다운로드 페이지",()=>Open()),Again());
        } else if(info.state=="engine") {
            Write("AI를 실행하는 내장 엔진을 시작하지 못했습니다. 다시 확인을 누르고, 계속되면 AIPet을 다시 시작하세요.",true);
            Row(Again());
        } else if(info.state=="stopped") {
            Write("Ollama가 실행되지 않았습니다. Ollama를 켠 뒤 다시 확인을 누르세요.",false);
            Row(Again());
        } else {
            // 설정 창에는 이미 모델 목록이 있으므로 말풍선에서만 목록을 함께 보여준다.
            if(info.state=="choose" && Listed) Choices(info.choices);
            if(info.state=="download" && info.plan!=null && info.offers.Length>0) { Plan(info); return; }
            if(info.state=="download") Write("대화에 사용할 모델이 없습니다. 추천 모델을 받으면 바로 대화할 수 있습니다.",false);
            if(!Listed && info.inventory!=null) {
                Write((info.own ? "내장 엔진 · 저장 위치 " : "기존 Ollama · 예상 저장 위치 ")+info.storage,false);
                foreach(var model in info.inventory)
                    Write((model.name==info.model ? "사용 중 · " : "")+model.name+"  "+Gigabytes(model.size)+" GB",false);
            }
            foreach(var item in info.offers ?? new PetModel[0]) Offer(item);
            if(info.state!="ready" && Listed) Row(Again());
        }
    }

    // 설치된 모델을 고르는 목록을 함께 보여줄지 정한다.
    public bool Listed { get; set; }

    // 첫 실행에는 PC 점검 결과와 받을 용량을 보여주고 시작 버튼 하나로 준비한다.
    void Plan(PetSetupInfo info) {
        if(later) {
            Write("AI 모델을 받으면 대화할 수 있습니다.",false);
            Row(Make("준비 계속하기",()=>{ later=false; Children.Clear(); Plan(info); }));
            return;
        }
        Children.Add(new TextBlock { Text="AIPet 시작 준비",FontWeight=FontWeights.Bold,FontSize=14,Margin=new Thickness(0,0,0,8) });
        foreach(var item in info.plan.checks) {
            string color=item.state=="ok" ? "#2E7D5B" : item.state=="warn" ? "#9A6700" : "#B42318";
            var line=new DockPanel { Margin=new Thickness(0,0,0,4) };
            line.Children.Add(new TextBlock { Text=item.state=="ok" ? "✓" : item.state=="warn" ? "!" : "✕",Width=16,FontWeight=FontWeights.Bold,
                FontSize=12,Foreground=(Brush)new BrushConverter().ConvertFromString(color) });
            line.Children.Add(new TextBlock { Text=item.name,Width=66,FontSize=12 });
            line.Children.Add(new TextBlock { Text=item.detail,TextWrapping=TextWrapping.Wrap,FontSize=12,Foreground=Brushes.DimGray });
            Children.Add(line);
        }
        var offer=info.offers[0];
        var size=Write((info.plan.resume ? "더 받을 AI 모델 약 " : "받을 AI 모델 약 ")+Gigabytes(info.plan.size)+" GB · 라이선스 "+offer.license,false);
        size.Margin=new Thickness(0,6,0,2);
        size.Foreground=Brushes.Black;
        Write("저장 위치 "+info.plan.folder+"\n한 번 받으면 인터넷 없이 대화합니다. 나중에 설정에서 바꿀 수 있습니다.",false);
        var text=Write("",false);
        text.Visibility=Visibility.Collapsed;
        Button begin=null, skip=null;
        begin=Make(info.plan.resume ? "이어받기" : "시작하기",async ()=>{
            skip.Visibility=Visibility.Collapsed;
            await Press(offer,begin,text);
            if(worker==null) skip.Visibility=Visibility.Visible;
        });
        begin.IsEnabled=!info.plan.blocked;
        skip=Make("나중에",()=>{ later=true; Children.Clear(); Plan(info); });
        if(info.plan.checks.Any(x=>x.state=="fail" || x.name=="인터넷" && x.state!="ok")) Row(begin,skip,Again()); else Row(begin,skip);
    }

    // 설치된 모델 중 하나를 골라 저장한다.
    void Choices(PetModel[] rows) {
        Write("대화에 사용할 모델을 고르세요. 나중에 설정에서 바꿀 수 있습니다.",false);
        var list=new ComboBox { Height=26,Margin=new Thickness(0,0,0,6),ItemsSource=rows.Select(x=>x.name).ToArray(),SelectedIndex=0 };
        Children.Add(list);
        Button use=null;
        use=Make("이 모델 사용",async ()=>{
            use.IsEnabled=list.IsEnabled=false;
            string name=(string)list.SelectedItem, failure=null;
            try { await Task.Run(()=>PetEngine.Call(new { action="models",model=name })); }
            catch(Exception ex) { failure=Bubble.Reason(ex); }
            use.IsEnabled=list.IsEnabled=true;
            if(failure==null) Announce(); else Write(failure,true);
        });
        Row(use);
    }

    // 크기와 라이선스를 보여주고 버튼을 눌렀을 때만 내려받는다.
    void Offer(PetModel item) {
        Write("추천 · "+item.name+"\n"+item.note+"\n약 "+Gigabytes(item.size)+" GB · 라이선스 "+item.license+" · 인터넷에서 내려받습니다",false);
        var text=Write("",false);
        text.Visibility=Visibility.Collapsed;
        Button button=null;
        button=Make("받기",async ()=>await Press(item,button,text));
        Row(button);
    }

    // 받는 중이면 중지하고, 아니면 내려받기를 시작한다.
    async Task Press(PetModel item,Button button,TextBlock text) {
        if(PetSettings.Managing) return;
        if(worker!=null) {
            button.IsEnabled=false;
            stopped=true;
            await worker.Cancel(10000);
            return;
        }
        text.Visibility=Visibility.Visible;
        if(downloading) { text.Text="다른 창에서 내려받는 중입니다."; return; }
        await Download(item,button,text);
    }

    // 진행률을 표시하며 내려받고, 끝나면 모델 선택까지 마친다.
    async Task Download(PetModel item,Button button,TextBlock text) {
        downloading=true;
        stopped=false;
        button.Content="중지";
        text.Foreground=Brushes.DimGray;
        text.Text="내려받기 준비 중…";
        string failure=null;
        bool done=false;
        var current=worker=new PetEngine();
        try {
            await current.Run(new { action="pull",model=item.name },e=>{
                if(e.type=="PULL_PROGRESS") text.Text=e.done>=e.total*99/100 ? "파일 확인 중…"
                    : "내려받는 중 "+e.done*100/Math.Max(1,e.total)+"%  ("+Gigabytes(e.done)+" / "+Gigabytes(e.total)+" GB)";
                else if(e.type=="COMPLETED") done=true;
                else if(e.type=="ERROR") failure=Bubble.Detail(e);
            });
        } catch(Exception ex) { if(!current.Forced) failure=Bubble.Reason(ex); }
        worker=null;
        downloading=false;
        button.IsEnabled=true;
        button.Content=done ? "받기" : "이어받기";
        text.Text=failure ?? (done ? "설치했습니다." : "중지했습니다. 받은 부분은 남아 있어 이어받을 수 있습니다.");
        if(failure!=null) text.Foreground=Brushes.Firebrick;
        if(done) Announce();
    }

    // 창을 닫을 때 진행 중인 내려받기를 중지한다. 받은 부분은 남는다.
    public void Stop() { if(worker!=null && !stopped) worker.Disconnect(); }

    // Ollama 공식 다운로드 페이지를 기본 브라우저로 연다.
    void Open() {
        try { using(Process.Start(new ProcessStartInfo(Page) { UseShellExecute=true })) {} }
        catch(System.ComponentModel.Win32Exception) { Write("브라우저를 열지 못했습니다. "+Page,true); }
    }

    // 상태를 다시 검사하는 버튼을 만든다.
    Button Again() {
        Button button=null;
        button=Make("다시 확인",async ()=>{
            if(worker!=null) return;
            button.IsEnabled=false;
            await recheck();
            button.IsEnabled=true;
        });
        return button;
    }

    // 누르면 동작 하나를 실행하는 버튼을 만든다.
    static Button Make(string label,Action work) {
        var button=new Button { Content=label,Height=28,MinWidth=Math.Max(78,label.Length*11+14),Margin=new Thickness(0,0,8,6) };
        button.Click+=(s,e)=>work();
        return button;
    }

    // 버튼을 가로로 놓는다.
    void Row(params Button[] buttons) {
        var row=new StackPanel { Orientation=Orientation.Horizontal };
        foreach(var button in buttons) row.Children.Add(button);
        Children.Add(row);
    }

    // 안내 문장을 추가한다.
    TextBlock Write(string value,bool bad) {
        var text=new TextBlock { Text=value,TextWrapping=TextWrapping.Wrap,FontSize=12,Margin=new Thickness(0,0,0,6),
            Foreground=bad ? Brushes.Firebrick : Brushes.DimGray };
        Children.Add(text);
        return text;
    }

    // 바이트를 소수 한 자리 GB로 바꾼다.
    static string Gigabytes(long bytes) { return (bytes/1e9).ToString("0.0"); }
}
