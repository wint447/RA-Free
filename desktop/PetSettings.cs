using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Media;

// 캐릭터 설정, 로컬 모델 선택과 연결 상태를 한곳에 모은 창
sealed partial class PetSettings : Window {
    static readonly string[] Names={"walk","lock","top","fullscreen"};
    readonly PetOptions options;
    readonly FrameworkElement view;
    readonly ComboBox sizes, models;
    readonly StackPanel checks;
    readonly TextBlock result;
    readonly Button again, report;
    string summary;
    readonly PetSetup setup;
    bool filling, busy;

    // 바뀐 설정은 저장 버튼 없이 캐릭터에 바로 전달한다.
    public PetSettings(PetOptions current,Action<string> flip,Action<int> resize,Action<string> act) {
        options=current;
        Title="AIPet 설정 · "+typeof(PetSettings).Assembly.GetName().Version.ToString(3);
        Width=470;
        Height=700;
        Topmost=true;
        WindowStartupLocation=WindowStartupLocation.CenterScreen;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Settings.xaml"))
            view=(FrameworkElement)XamlReader.Load(stream);
        Content=view;
        sizes=(ComboBox)view.FindName("Sizes");
        models=(ComboBox)view.FindName("Models");
        checks=(StackPanel)view.FindName("Checks");
        result=(TextBlock)view.FindName("Result");
        again=(Button)view.FindName("Again");
        foreach(string name in Names) {
            string key=name;
            ((CheckBox)view.FindName(name)).Click+=(s,e)=>{ flip(key); Sync(); };
        }
        // 개발판과 포터블판은 폴더를 옮길 수 있으므로 설치판에서만 자동 시작을 제공한다.
        var login=(CheckBox)view.FindName("login");
        login.Visibility=PetPaths.Installed ? Visibility.Visible : Visibility.Collapsed;
        login.Click+=(s,e)=>{ PetLogin.Set(login.IsChecked==true); Sync(); };
        foreach(int size in PetOptions.Sizes) sizes.Items.Add(size+"%");
        sizes.SelectionChanged+=(s,e)=>{ if(!filling && sizes.SelectedIndex>=0) resize(PetOptions.Sizes[sizes.SelectedIndex]); };
        models.SelectionChanged+=async (s,e)=>{ if(!filling && models.SelectedItem!=null) await Choose((string)models.SelectedItem); };
        ((Button)view.FindName("Swap")).Click+=(s,e)=>act("캐릭터 바꾸기");
        ((Button)view.FindName("Moves")).Click+=(s,e)=>act("동작 보기");
        ((Button)view.FindName("ResetLook")).Click+=(s,e)=>{ act("화면 설정 초기화"); Sync(); };
        report=(Button)view.FindName("Report");
        report.IsEnabled=false;
        report.Click+=(s,e)=>Export();
        again.Click+=async (s,e)=>await Inspect();
        ((Button)view.FindName("Logs")).Click+=(s,e)=>OpenLogs();
        BindVectors();
        BindUpdates();
        BindBackups();
        setup=new PetSetup(Inspect);
        Closing+=(s,e)=>{ if(Managing) e.Cancel=true; };
        ((StackPanel)view.FindName("Setup")).Children.Add(setup);
        PetSetup.Changed+=Refresh;
        Closed+=(s,e)=>{ PetSetup.Changed-=Refresh; setup.Stop(); };
        Sync();
        Loaded+=async (s,e)=>await Inspect();
        // 메뉴에서 바꾼 뒤 돌아와도 현재 값을 보여준다.
        Activated+=(s,e)=>Sync();
    }

    // 말풍선에서 모델을 고르거나 받으면 목록을 새로 읽는다.
    async void Refresh() { await Inspect(); }

    // 저장된 설정을 화면에 맞춘다.
    void Sync() {
        filling=true;
        foreach(string name in Names) ((CheckBox)view.FindName(name)).IsChecked=options[name];
        ((CheckBox)view.FindName("login")).IsChecked=PetPaths.Installed && PetLogin.On;
        sizes.SelectedIndex=Array.IndexOf(PetOptions.Sizes,options.Size);
        filling=false;
    }

    // Python 엔진으로 연결 상태를 검사해 항목별로 표시한다.
    async Task Inspect() {
        if(busy || Managing) return;
        busy=true;
        report.IsEnabled=again.IsEnabled=models.IsEnabled=tryModel.IsEnabled=false;
        result.Text="검사하는 중…";
        try {
            var reply=await Task.Run(()=>PetEngine.Call(new { action="health" }));
            checks.Children.Clear();
            // 세부 설명은 경로와 모델 이름을 포함할 수 있어 내보내지 않는다.
            var mode=PetPaths.Installed ? "installed" : PetPaths.Packaged ? "portable" : "dev";
            summary=Title+" ("+mode+")\r\n"+String.Join("\r\n",(reply.checks ?? new PetCheck[0])
                .Select(x=>x.name+" · "+x.state+(String.IsNullOrEmpty(x.code) ? "" : " · "+x.code)));
            report.IsEnabled=true;
            Add("AIPet","ok",typeof(PetSettings).Assembly.GetName().Version.ToString(3));
            foreach(var item in reply.checks ?? new PetCheck[0]) Add(item.name,item.state,item.detail);
            filling=true;
            models.Items.Clear();
            foreach(string name in reply.names ?? new string[0]) models.Items.Add(name);
            models.SelectedItem=reply.model;
            filling=false;
            setup.Display(reply.setup);
            Storage(reply.setup);
            ShowBackups(reply.backups);
            await RefreshVectors(reply.setup);
            int bad=(reply.checks ?? new PetCheck[0]).Count(x=>x.state=="fail");
            result.Text=(bad==0 ? "정상" : "문제 "+bad+"건")+"  ·  "+DateTime.Now.ToString("HH:mm:ss");
        } catch(Exception ex) {
            vectors.IsEnabled=false;
            vectorStatus.Text="연결을 확인한 뒤 다시 검사하세요.";
            checks.Children.Clear();
            Add("Python 엔진","fail",Bubble.Reason(ex));
            ShowBackups(null);
            summary=Title+" ("+(PetPaths.Installed ? "installed" : PetPaths.Packaged ? "portable" : "dev")+")\r\nPython 엔진 · fail · "+PetEngine.Fault(ex)[0];
            report.IsEnabled=true;
            result.Text="검사 실패";
        }
        busy=false;
        again.IsEnabled=true;
        tryModel.IsEnabled=models.IsEnabled=models.Items.Count>0;
    }

    // 고른 모델을 저장하고 실제로 반영됐는지 다시 검사한다.
    async Task Choose(string name) {
        if(busy || Managing) return;
        busy=true;
        models.IsEnabled=again.IsEnabled=false;
        result.Text="모델 바꾸는 중…";
        string failure=null;
        try { await Task.Run(()=>PetEngine.Call(new { action="models",model=name })); }
        catch(Exception ex) { failure=Bubble.Reason(ex); }
        busy=false;
        if(failure==null) { PetSetup.Announce(); return; }
        await Inspect();
        Add("모델 변경","fail",failure);
    }

    // 상태를 색과 글자로 함께 표시한다.
    void Add(string name,string state,string detail) {
        string mark=state=="ok" ? "정상" : state=="warn" ? "주의" : "실패";
        string color=state=="ok" ? "#2E7D5B" : state=="warn" ? "#9A6700" : "#B42318";
        var row=new DockPanel { Margin=new Thickness(0,0,0,7) };
        row.Children.Add(new TextBlock { Text=mark,Width=36,FontWeight=FontWeights.Bold,Foreground=(Brush)new BrushConverter().ConvertFromString(color) });
        row.Children.Add(new TextBlock { Text=name,Width=92,Foreground=Brushes.Black });
        row.Children.Add(new TextBlock { Text=detail,TextWrapping=TextWrapping.Wrap,Foreground=Brushes.DimGray });
        checks.Children.Add(row);
    }

    // 화면에서 본 검사 이름과 결과만 미리 보고 로컬 텍스트 파일로 저장한다.
    void Export() {
        if(String.IsNullOrEmpty(summary)) return;
        if(MessageBox.Show(this,summary+"\n\n이 내용만 파일에 저장할까요?", "진단 보고서 미리보기",
            MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
        var dialog=new Microsoft.Win32.SaveFileDialog { FileName="AIPet-report.txt",Filter="텍스트 파일|*.txt" };
        if(dialog.ShowDialog(this)!=true) return;
        try { File.WriteAllText(dialog.FileName,summary,System.Text.Encoding.UTF8); result.Text="저장 완료"; }
        catch(IOException) { result.Text="저장 실패"; }
        catch(UnauthorizedAccessException) { result.Text="쓰기 권한 없음"; }
    }

    // 진단 로그 폴더를 연다.
    void OpenLogs() {
        string folder=PetPaths.Logs;
        if(!Directory.Exists(folder)) { result.Text="아직 로그가 없습니다."; return; }
        using(Process.Start(new ProcessStartInfo("explorer.exe","\""+folder+"\"") { UseShellExecute=true })) {}
    }
}
