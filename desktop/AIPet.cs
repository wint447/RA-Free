using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Imaging;
using Forms = System.Windows.Forms;

// 별도 WPF 캐릭터 창. 클릭하면 말풍선 대화창을 열고 접는다.
sealed class AIPet : Window {
    static readonly string Root=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    readonly string chat = Path.Combine(Root,"RA-Free.exe");
    readonly Canvas pet;
    readonly Bubble bubble;
    static readonly string[] Labels={"말풍선 열기/접기","RA-Free 열기","위치 초기화","종료"};
    Point anchor;
    bool pressed;
    Forms.NotifyIcon tray;

    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd,int command);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint thread);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll",CharSet=CharSet.Unicode)]
    static extern bool GetUserObjectInformationW(IntPtr handle,int index,StringBuilder text,int bytes,out int needed);

    // 실행 파일에 포함된 임시 캐릭터를 읽고 마우스 입력을 연결한다.
    AIPet() {
        Title="AIPet";
        WindowStyle=WindowStyle.None;
        AllowsTransparency=true;
        Background=Brushes.Transparent;
        ResizeMode=ResizeMode.NoResize;
        Topmost=true;
        ShowActivated=false;
        ShowInTaskbar=false;
        SizeToContent=SizeToContent.WidthAndHeight;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Pet.xaml"))
            pet=(Canvas)XamlReader.Load(stream);
        LoadSkin();
        Content=pet;
        Cursor=Cursors.Hand;
        ToolTip="클릭 · 말풍선 열기/접기    끌기 · 이동    우클릭 · 메뉴";
        bubble=new Bubble(this);
        Home();
        MouseLeftButtonDown+=(s,e)=>{anchor=e.GetPosition(this);pressed=true;CaptureMouse();};
        MouseLeave+=(s,e)=>{if(!IsMouseCaptured) pressed=false;};
        LostMouseCapture+=(s,e)=>pressed=false;
        MouseMove+=(s,e)=>{
            if (!pressed || e.LeftButton!=MouseButtonState.Pressed) return;
            Vector delta=e.GetPosition(this)-anchor;
            if(Math.Abs(delta.X)<SystemParameters.MinimumHorizontalDragDistance &&
               Math.Abs(delta.Y)<SystemParameters.MinimumVerticalDragDistance) return;
            pressed=false;
            ReleaseMouseCapture();
            if(Mouse.LeftButton==MouseButtonState.Pressed) DragMove();
        };
        MouseLeftButtonUp+=(s,e)=>{
            if(!pressed) return;
            pressed=false;
            ReleaseMouseCapture();
            bubble.Toggle();
        };
        var menu=new ContextMenu();
        foreach(var label in Labels) {
            var item=new MenuItem { Header=label };
            item.Click+=(s,e)=>ActionFor(label);
            menu.Items.Add(item);
        }
        ContextMenu=menu;
        Loaded+=(s,e)=>StartPet();
        LocationChanged+=(s,e)=>{if(bubble.IsVisible)bubble.Place();};
        Closing+=(s,e)=>bubble.Shutdown();
        Closed+=(s,e)=>{if(tray!=null)tray.Dispose();};
    }

    // 개인 스킨은 로컬에서만 읽고 파일 잠금 없이 원본 비율과 투명도를 유지한다.
    void LoadSkin() {
        string path=Path.Combine(Root,@"data\skins\AIPet.png");
        if(!File.Exists(path)) return;
        var bitmap=new BitmapImage();
        try {
            using(var input=File.OpenRead(path)) {
                bitmap.BeginInit();
                bitmap.CacheOption=BitmapCacheOption.OnLoad;
                bitmap.StreamSource=input;
                bitmap.DecodePixelWidth=320;
                bitmap.EndInit();
                bitmap.Freeze();
            }
        } catch(Exception) { return; }
        var body=(Canvas)pet.FindName("Body");
        body.Children.Clear();
        pet.Width=148;
        pet.Height=164;
        var image=new Image {Source=bitmap,Width=148,Height=160,Stretch=Stretch.Uniform};
        RenderOptions.SetBitmapScalingMode(image,BitmapScalingMode.HighQuality);
        Canvas.SetTop(image,4);
        body.Children.Add(image);
        Canvas.SetTop(pet.Children[0],151);
        Canvas.SetLeft(pet.Children[0],31);
    }

    // 기본 위치는 주 모니터 작업 영역의 오른쪽 아래다.
    void Home() {
        Left=SystemParameters.WorkArea.Right-pet.Width-24;
        Top=SystemParameters.WorkArea.Bottom-pet.Height-24;
    }

    // 우클릭과 트레이 메뉴의 공통 동작을 실행한다.
    void ActionFor(string label) {
        if(label=="종료") Close();
        else if(label=="위치 초기화") Home();
        else if(label=="RA-Free 열기") OpenChat();
        else bubble.Toggle();
    }

    // 천천히 움직이는 대기 상태와 트레이 메뉴를 준비한다.
    void StartPet() {
        var body=(Canvas)pet.FindName("Body");
        var bounce=new DoubleAnimation(0,-3,TimeSpan.FromSeconds(1.6)) {
            AutoReverse=true,RepeatBehavior=RepeatBehavior.Forever,
            EasingFunction=new SineEase { EasingMode=EasingMode.EaseInOut }
        };
        body.RenderTransform.BeginAnimation(TranslateTransform.YProperty,bounce);
        var menu=new Forms.ContextMenuStrip();
        foreach(var label in Labels)
            menu.Items.Add(label,null,(s,e)=>ActionFor(label));
        tray=new Forms.NotifyIcon { Icon=System.Drawing.SystemIcons.Application,Text="AIPet",ContextMenuStrip=menu,Visible=true };
        tray.DoubleClick+=(s,e)=>bubble.Toggle();
    }

    // 같은 폴더의 채팅 창을 다시 사용하고 없을 때만 실행한다.
    void OpenChat() {
        try {
            foreach(var p in Process.GetProcessesByName("RA-Free")) using(p) {
                try {
                    if(!String.Equals(p.MainModule.FileName,chat,StringComparison.OrdinalIgnoreCase)) continue;
                    var handle=p.MainWindowHandle;
                    // 다른 데스크톱에 숨은 창은 앞으로 가져올 수 없으므로 새로 연다. 막 시작한 창은 기다린다.
                    if(handle==IntPtr.Zero && (DateTime.Now-p.StartTime).TotalSeconds>10) continue;
                    if(handle!=IntPtr.Zero) {
                        if(IsIconic(handle)) ShowWindowAsync(handle,9);
                        SetForegroundWindow(handle);
                    }
                    return;
                } catch(InvalidOperationException) {} catch(System.ComponentModel.Win32Exception) {}
            }
            if(!File.Exists(chat)) throw new FileNotFoundException("AIPet.exe와 같은 폴더에 RA-Free.exe가 필요합니다.");
            using(var started=Process.Start(new ProcessStartInfo(chat) {
                WorkingDirectory=Path.GetDirectoryName(chat),UseShellExecute=false })) {}
        } catch(Exception ex) { MessageBox.Show(this,ex.Message,"대화창 연결 오류"); }
    }

    // 같은 폴더의 캐릭터라도 보이지 않는 다른 데스크톱에 떠 있으면 중복으로 보지 않는다.
    static string InstanceName() {
        var desktop=new StringBuilder(256);
        int needed;
        GetUserObjectInformationW(GetThreadDesktop(GetCurrentThreadId()),2,desktop,desktop.Capacity*2,out needed);
        return @"Local\RA-Free-AIPet-"+desktop+"-"+Root.ToLowerInvariant().Replace('\\','/');
    }

    // 자체 점검 또는 데스크톱당 한 개의 캐릭터를 실행한다.
    [STAThread]
    static int Main(string[] args) {
        var app=new Application();
        var window=new AIPet();
        if(args.Length==1 && args[0]=="--check") {
            var body=window.pet.FindName("Body") as Canvas;
            bool custom=File.Exists(Path.Combine(Root,@"data\skins\AIPet.png"));
            return body!=null && window.bubble.Ready && body.RenderTransform is TranslateTransform && File.Exists(window.chat)
                && (!custom || body.Children[0] is Image) ? 0 : 1;
        }
        bool first;
        using(var mutex=new System.Threading.Mutex(true,InstanceName(),out first)) {
            if(!first) return 0;
            return app.Run(window);
        }
    }
}
