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
sealed class PetSettings : Window {
    static readonly string[] Names={"walk","lock","top","fullscreen"};
    readonly PetOptions options;
    readonly FrameworkElement view;
    readonly ComboBox sizes, models;
    readonly StackPanel checks;
    readonly TextBlock result;
    readonly Button again;
    readonly PetSetup setup;
    bool filling, busy;

    // 바뀐 설정은 저장 버튼 없이 캐릭터에 바로 전달한다.
    public PetSettings(PetOptions current,Action<string> flip,Action<int> resize,Action<string> act) {
        options=current;
        Title="AIPet 설정";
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
        again.Click+=async (s,e)=>await Inspect();
        ((Button)view.FindName("Logs")).Click+=(s,e)=>OpenLogs();
        setup=new PetSetup(Inspect);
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
        if(busy) return;
        busy=true;
        again.IsEnabled=models.IsEnabled=false;
        result.Text="검사하는 중…";
        try {
            var reply=await Task.Run(()=>PetEngine.Call(new { action="health" }));
            checks.Children.Clear();
            foreach(var item in reply.checks ?? new PetCheck[0]) Add(item.name,item.state,item.detail);
            filling=true;
            models.Items.Clear();
            foreach(string name in reply.names ?? new string[0]) models.Items.Add(name);
            models.SelectedItem=reply.model;
            filling=false;
            setup.Display(reply.setup);
            int bad=(reply.checks ?? new PetCheck[0]).Count(x=>x.state=="fail");
            result.Text=(bad==0 ? "정상" : "문제 "+bad+"건")+"  ·  "+DateTime.Now.ToString("HH:mm:ss");
        } catch(Exception ex) {
            checks.Children.Clear();
            Add("Python 엔진","fail",Bubble.Reason(ex));
            result.Text="검사 실패";
        }
        busy=false;
        again.IsEnabled=true;
        models.IsEnabled=models.Items.Count>0;
    }

    // 고른 모델을 저장하고 실제로 반영됐는지 다시 검사한다.
    async Task Choose(string name) {
        if(busy) return;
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

    // 진단 로그 폴더를 연다.
    void OpenLogs() {
        string folder=PetPaths.Logs;
        if(!Directory.Exists(folder)) { result.Text="아직 로그가 없습니다."; return; }
        using(Process.Start(new ProcessStartInfo("explorer.exe","\""+folder+"\"") { UseShellExecute=true })) {}
    }
}
