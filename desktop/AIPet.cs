using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Win32;
using Forms = System.Windows.Forms;

// 별도 WPF 캐릭터 창. 클릭하면 말풍선 대화창을 열고 접는다.
sealed class AIPet : Window {
    static readonly string Saved=PetPaths.File("aipet-position.txt");
    readonly Canvas pet;
    readonly Bubble bubble;
    readonly Border badge;
    readonly PetActor actor;
    readonly PetOptions options=new PetOptions(PetPaths.Data);
    readonly PetWalker walker;
    readonly DispatcherTimer updateClock=new DispatcherTimer { Interval=TimeSpan.FromHours(1) };
    readonly DispatcherTimer watch=new DispatcherTimer { Interval=TimeSpan.FromSeconds(1.5) };
    static readonly string[] Labels={"말풍선 열기/접기","말풍선 초기화","캐릭터 바꾸기","산책","자리 고정","위치 초기화","숨기기","기억 관리","설정","종료"};
    Point anchor;
    bool pressed, dragging, hidden, covered;
    Forms.NotifyIcon tray;
    PetSettings settings;
    PetRecords records;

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
        Topmost=options["top"];
        ShowActivated=false;
        ShowInTaskbar=false;
        SizeToContent=SizeToContent.WidthAndHeight;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Pet.xaml"))
            pet=(Canvas)XamlReader.Load(stream);
        actor=new PetActor(pet,PetPaths.Data);
        Content=pet;
        Cursor=Cursors.Hand;
        ToolTip="클릭 · 말풍선 열기/접기    끌기 · 이동    우클릭 · 메뉴";
        bubble=new Bubble(this) { Topmost=options["top"] };
        walker=new PetWalker(this,actor,()=>options["walk"] && IsVisible && !IsMouseOver && !pressed && !dragging && !bubble.IsVisible
            && bubble.Mood=="idle" && (actor.Mood=="idle" || actor.Mood=="walk" || actor.Mood=="sit"),()=>Area(Screen()));
        watch.Tick+=(s,e)=>CheckScreen();
        badge=new Border { Width=24,Height=24,CornerRadius=new CornerRadius(12),BorderBrush=Brushes.White,BorderThickness=new Thickness(2),
            Visibility=Visibility.Hidden,Child=new TextBlock { Foreground=Brushes.White,FontWeight=FontWeights.Bold,FontSize=12,
                HorizontalAlignment=HorizontalAlignment.Center,VerticalAlignment=VerticalAlignment.Center } };
        Canvas.SetLeft(badge,pet.Width-28);
        Canvas.SetTop(badge,4);
        pet.Children.Add(badge);
        bubble.Finished+=Notify;
        bubble.Changed+=mood=>{
            walker.Halt();
            actor.React(mood);
            if(settings!=null) settings.IsEnabled=!bubble.Working;
            if(records!=null) records.IsEnabled=!bubble.Working;
            ShowPending();
        };
        bubble.IsVisibleChanged+=(s,e)=>{if(bubble.IsVisible) {badge.Visibility=Visibility.Hidden;walker.Halt();} else ShowPending();};
        pet.LayoutTransform=new ScaleTransform(options.Size/100.0,options.Size/100.0);
        Restore();
        MouseEnter+=(s,e)=>walker.Halt();
        MouseLeftButtonDown+=(s,e)=>{walker.Halt();anchor=e.GetPosition(this);pressed=true;CaptureMouse();};
        MouseLeave+=(s,e)=>{if(!IsMouseCaptured) pressed=false;};
        LostMouseCapture+=(s,e)=>pressed=false;
        MouseMove+=(s,e)=>{
            if (!pressed || e.LeftButton!=MouseButtonState.Pressed) return;
            Vector delta=e.GetPosition(this)-anchor;
            if(Math.Abs(delta.X)<SystemParameters.MinimumHorizontalDragDistance &&
               Math.Abs(delta.Y)<SystemParameters.MinimumVerticalDragDistance) return;
            pressed=false;
            ReleaseMouseCapture();
            if(Mouse.LeftButton!=MouseButtonState.Pressed || options["lock"]) return;
            dragging=true;
            actor.React("drag");
            try { DragMove(); } finally { dragging=false; }
            Settle();
            // 끄는 동안 답변 상태가 바뀌었으면 최신 상태를 따른다.
            actor.React(bubble.Mood);
        };
        MouseLeftButtonUp+=(s,e)=>{
            if(!pressed) return;
            pressed=false;
            ReleaseMouseCapture();
            actor.Touch();
            bubble.Toggle();
        };
        var menu=new ContextMenu();
        foreach(var label in Labels) {
            var item=new MenuItem { Header=label };
            item.Click+=(s,e)=>ActionFor(label);
            menu.Items.Add(item);
        }
        menu.Opened+=(s,e)=>{ foreach(MenuItem item in menu.Items) item.IsChecked=Checked((string)item.Header); };
        ContextMenu=menu;
        Loaded+=(s,e)=>StartPet();
        LocationChanged+=(s,e)=>{if(bubble.IsVisible)bubble.Place();};
        Closing+=(s,e)=>{ if(PetSettings.Managing) e.Cancel=true; else bubble.Shutdown(); };
        SystemEvents.DisplaySettingsChanged+=ScreensChanged;
        Closed+=(s,e)=>{watch.Stop();walker.Stop();actor.Stop();SystemEvents.DisplaySettingsChanged-=ScreensChanged;if(tray!=null)tray.Dispose();};
    }

    // 크기 설정을 반영한 캐릭터의 너비와 높이
    double Wide { get { return pet.Width*options.Size/100; } }
    double High { get { return pet.Height*options.Size/100; } }

    // 발 위치를 유지하면서 크기를 바꾸고 화면 안으로 맞춘다.
    void Resize(int size) {
        walker.Halt();
        double center=Left+Wide/2, bottom=Top+High;
        options.Resize(size);
        pet.LayoutTransform=new ScaleTransform(size/100.0,size/100.0);
        UpdateLayout();
        Left=center-Wide/2;
        Top=bottom-High;
        Settle();
        if(bubble.IsVisible) bubble.Place();
    }

    // 설정 창은 하나만 열고 이미 있으면 앞으로 가져온다.
    void OpenSettings() {
        if(bubble.Working) return;
        if(settings==null) {
            settings=new PetSettings(options,Apply,Resize,ActionFor);
            settings.CurrentProject=()=>bubble.SelectedProject;
            settings.AllowStorage=()=>!bubble.Occupied && (records==null || !records.Occupied);
            settings.Restored=()=>{ if(records!=null) records.Close(); bubble.Restored(); };
            settings.Closed+=(s,e)=>settings=null;
            settings.Show();
        }
        if(settings.WindowState==WindowState.Minimized) settings.WindowState=WindowState.Normal;
        settings.Activate();
    }

    // 기억 관리 창도 하나만 연다. 답변 중에는 지우는 내용과 겹치지 않게 열지 않는다.
    void OpenRecords() {
        if(bubble.Working) return;
        if(records==null) {
            records=new PetRecords(bubble.Reload,ContinueChat);
            records.Closed+=(s,e)=>records=null;
            records.Show();
        }
        if(records.WindowState==WindowState.Minimized) records.WindowState=WindowState.Normal;
        records.Activate();
    }

    // 고른 이전 대화를 말풍선에서 이어서 연다.
    async void ContinueChat(int project,string room) {
        hidden=covered=false;
        Present();
        await bubble.Continue(project,room);
    }

    // 접혀 있는 동안에는 캐릭터에 승인 요청을 표시한다.
    void ShowPending() {
        if(bubble.IsVisible || bubble.Mood!="review") return;
        ((TextBlock)badge.Child).Text="?";
        badge.Background=Brushes.DarkSlateBlue;
        badge.Visibility=Visibility.Visible;
    }

    // 기본 위치는 주 모니터 작업 영역의 오른쪽 아래다.
    void Home() {
        Left=SystemParameters.WorkArea.Right-Wide-24;
        Top=SystemParameters.WorkArea.Bottom-High-24;
    }

    // 접혀 있는 동안 끝난 답변을 캐릭터 위의 작은 표시로 알린다.
    void Notify(bool success) {
        ((TextBlock)badge.Child).Text=success ? "✓" : "!";
        badge.Background=success ? Brushes.SeaGreen : Brushes.Firebrick;
        badge.Visibility=Visibility.Visible;
    }

    // 화면 좌표를 WPF 단위로 바꾸는 시스템 배율을 구한다.
    static double Scale() {
        using(var g=System.Drawing.Graphics.FromHwnd(IntPtr.Zero)) return g.DpiX/96.0;
    }

    // 모니터의 작업 영역을 WPF 단위로 반환한다.
    static Rect Area(Forms.Screen screen) {
        double scale=Scale();
        var a=screen.WorkingArea;
        return new Rect(a.Left/scale,a.Top/scale,a.Width/scale,a.Height/scale);
    }

    // 캐릭터가 가장 많이 걸친 모니터를 찾는다.
    Forms.Screen Screen() {
        double scale=Scale();
        return Forms.Screen.FromRectangle(new System.Drawing.Rectangle((int)(Left*scale),(int)(Top*scale),
            (int)(Wide*scale),(int)(High*scale)));
    }

    // 직접 숨겼거나 전체 화면에 가려야 하면 창을 숨기고 움직임도 멈춘다.
    void Present() {
        bool show=!hidden && !covered;
        if(show==IsVisible) return;
        if(show) {
            Show();
            actor.Resume(bubble.Mood);
            if(options["walk"]) walker.Wait();
        } else {
            walker.Stop();
            bubble.Hide();
            Hide();
            actor.Pause();
        }
    }

    // 말풍선을 쓰는 중에는 숨기지 않는다. 전체 화면이 끝나면 다시 표시한다.
    void CheckScreen() {
        covered=options["fullscreen"] && bubble.Mood!="review" && !bubble.IsVisible && !dragging && FullScreen.Covers(Screen());
        Present();
    }

    // 켜고 끄는 메뉴의 현재 상태를 반환한다.
    bool Checked(string label) {
        string name=Option(label);
        return name!=null ? options[name] : label=="숨기기" && hidden;
    }

    // 메뉴 이름에 해당하는 설정 이름을 반환한다. 나머지 설정은 설정 창에서 바꾼다.
    static string Option(string label) {
        return label=="산책" ? "walk" : label=="자리 고정" ? "lock" : null;
    }

    // 설정을 바꾸고 바로 적용한다. 산책은 메뉴가 닫힌 뒤 출발한다.
    void Apply(string name) {
        options.Flip(name);
        Topmost=bubble.Topmost=options["top"];
        if(!options["walk"]) walker.Stop();
        else if(name=="walk") walker.Begin();
        CheckScreen();
    }

    // 끌어 놓은 자리가 화면 밖이면 가장 많이 걸친 모니터 안으로 옮기고 저장한다.
    void Settle() {
        var screen=Screen();
        var area=Area(screen);
        double width=Math.Max(1,area.Width-Wide), height=Math.Max(1,area.Height-High);
        double x=Math.Max(0,Math.Min(1,(Left-area.Left)/width)), y=Math.Max(0,Math.Min(1,(Top-area.Top)/height));
        Left=area.Left+x*width;
        Top=area.Top+y*height;
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(Saved));
            File.WriteAllText(Saved,String.Format(CultureInfo.InvariantCulture,"{0}|{1:0.#####}|{2:0.#####}",screen.DeviceName,x,y));
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
    }

    // 저장한 모니터의 같은 비율 위치로 옮긴다. 모니터가 없거나 값이 잘못되면 기본 위치를 쓴다.
    void Restore() {
        try {
            if(File.Exists(Saved)) {
                var parts=File.ReadAllText(Saved).Trim().Split('|');
                double x, y;
                if(parts.Length==3 && Double.TryParse(parts[1],NumberStyles.Float,CultureInfo.InvariantCulture,out x)
                    && Double.TryParse(parts[2],NumberStyles.Float,CultureInfo.InvariantCulture,out y) && x>=0 && x<=1 && y>=0 && y<=1)
                    foreach(var screen in Forms.Screen.AllScreens) if(screen.DeviceName==parts[0]) {
                        var area=Area(screen);
                        Left=area.Left+x*Math.Max(0,area.Width-Wide);
                        Top=area.Top+y*Math.Max(0,area.Height-High);
                        return;
                    }
            }
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
        Home();
    }

    // 모니터 연결이나 해상도가 바뀌면 저장값을 유지한 채 보이는 위치로 다시 놓는다.
    void ScreensChanged(object sender,EventArgs e) { Dispatcher.BeginInvoke(new Action(Restore)); }

    // 캐릭터의 모습, 크기, 위치와 표시 설정만 처음 상태로 돌린다. 대화와 모델은 바꾸지 않는다.
    void ResetLook() {
        walker.Stop();
        options.Reset();
        Resize(options.Size);
        Topmost=bubble.Topmost=options["top"];
        Home();
        Settle();
        actor.Default();
        CheckScreen();
    }

    // 우클릭과 트레이 메뉴의 공통 동작을 실행한다.
    void ActionFor(string label) {
        if(label=="종료") Close();
        else if(Option(label)!=null) Apply(Option(label));
        else if(label=="숨기기") { hidden=!hidden; covered=false; Present(); }
        else if(label=="위치 초기화") { Home(); Settle(); }
        else if(label=="설정") OpenSettings();
        else if(label=="기억 관리") OpenRecords();
        else if(label=="말풍선 초기화") bubble.Reset();
        else if(label=="캐릭터 바꾸기") { if(!actor.Switch()) OpenSkins(); }
        else if(label=="화면 설정 초기화") ResetLook();
        else if(label=="동작 보기") actor.Preview();
        else Talk();
    }

    // 개인 이미지가 없으면 넣을 폴더를 만들어 열고 방법을 알린다.
    void OpenSkins() {
        string folder=PetPaths.File("skins");
        try {
            Directory.CreateDirectory(folder);
            using(System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("explorer.exe","\""+folder+"\"") { UseShellExecute=true })) {}
        } catch(Exception) { /* 폴더를 열지 못해도 아래에서 위치를 안내한다. */ }
        MessageBox.Show(this,"배경이 투명한 PNG 이미지를 AIPet.png 이름으로 아래 폴더에 넣은 뒤 캐릭터 바꾸기를 다시 누르세요.\n\n"+folder,"캐릭터 바꾸기");
    }

    // 숨겨져 있으면 캐릭터부터 다시 표시하고 말풍선을 연다.
    void Talk() {
        hidden=covered=false;
        Present();
        bubble.Toggle();
    }

    // 자동 확인은 알림만 표시한다. 사용자가 설정에서 승인할 때까지 설치 파일을 받지 않는다.
    async void CheckRelease() {
        await PetUpdate.Check(true,text=>{
            if(tray!=null && tray.Visible) tray.ShowBalloonTip(5000,"AIPet 업데이트",text+" · 설정에서 확인하세요.",Forms.ToolTipIcon.Info);
        });
    }

    // 천천히 움직이는 대기 상태와 트레이 메뉴를 준비한다.
    void StartPet() {
        actor.Start();
        var menu=new Forms.ContextMenuStrip();
        foreach(var label in Labels)
            menu.Items.Add(label,null,(s,e)=>ActionFor(label));
        tray=new Forms.NotifyIcon { Icon=System.Drawing.Icon.ExtractAssociatedIcon(typeof(PetPaths).Assembly.Location) ?? System.Drawing.SystemIcons.Application,Text="AIPet",ContextMenuStrip=menu,Visible=true };
        menu.Opening+=(s,e)=>{ foreach(Forms.ToolStripMenuItem item in menu.Items) item.Checked=Checked(item.Text); };
        tray.DoubleClick+=(s,e)=>Talk();
        if(PetPaths.Installed) {
            tray.BalloonTipClicked+=(s,e)=>OpenSettings();
            updateClock.Tick+=(s,e)=>CheckRelease();
            updateClock.Start();
            Closed+=(s,e)=>updateClock.Stop();
            CheckRelease();
        }
        if(options["walk"]) walker.Wait();
        watch.Start();
    }

    // 설치 프로그램의 종료 요청은 진행 중인 일이 없을 때만 따른다. 거절하면 설치 프로그램이 안내한다.
    void Quit() {
        if(!PetSettings.Managing && !bubble.Occupied && !PetSetup.Downloading && (records==null || !records.Occupied)) Close();
    }

    // 같은 폴더의 캐릭터라도 보이지 않는 다른 데스크톱에 떠 있으면 중복으로 보지 않는다.
    static string InstanceName() {
        var desktop=new StringBuilder(256);
        int needed;
        GetUserObjectInformationW(GetThreadDesktop(GetCurrentThreadId()),2,desktop,desktop.Capacity*2,out needed);
        return @"Local\RA-Free-AIPet-"+desktop+"-"+(PetPaths.Packaged ? PetPaths.Data : PetPaths.Program).ToLowerInvariant().Replace('\\','/');
    }

    // 자체 점검 또는 데스크톱당 한 개의 캐릭터를 실행한다.
    [STAThread]
    static int Main(string[] args) {
        // 말풍선을 연 적이 없어도 캐릭터를 닫으면 프로세스를 끝낸다.
        string problem=PetPaths.Prepare();
        if(problem!=null) {
            if(args.Length==0) MessageBox.Show(problem,"AIPet 시작 오류");
            return 2;
        }
        if(PetPaths.Installed && args.Length==0 && File.Exists(Path.Combine(PetPaths.Program,"AIPet.pending"))) {
            MessageBox.Show("업데이트가 완료되지 않았습니다. 설치 파일을 같은 위치에 다시 실행하면 이전 상태를 복구합니다.","AIPet 업데이트 복구");
            return 3;
        }
        var app=new Application { ShutdownMode=ShutdownMode.OnMainWindowClose };
        var window=new AIPet();
        if(args.Length==1 && args[0]=="--check") {
            var body=window.pet.FindName("Body") as Canvas;
            bool custom=File.Exists(PetPaths.File(@"skins\AIPet.png"));
            var review=new PetReview(new PetPacket { target="sample.txt",diff="+hello",encoding="UTF-8" },false);
            var reader=new PetReader("check",null,0,"check",0);
            return reader.Content!=null && !review.Accepted && body!=null && window.bubble.Ready && new PetRecords(()=>{},(x,y)=>{}).Content!=null && new PetSettings(window.options,x=>{},x=>{},x=>{}).Content!=null && body.RenderTransform is TransformGroup && File.Exists(PetPaths.Python)
                && (!custom || window.actor.HasSkin) ? 0 : 1;
        }
        bool first;
        using(var mutex=new System.Threading.Mutex(true,InstanceName(),out first)) {
            if(!first) return 0;
            using(var quit=new System.Threading.EventWaitHandle(false,System.Threading.EventResetMode.AutoReset,PetPaths.QuitName)) {
                var wait=System.Threading.ThreadPool.RegisterWaitForSingleObject(quit,
                    (state,timeout)=>app.Dispatcher.BeginInvoke(new Action(window.Quit)),null,-1,false);
                try { return app.Run(window); } finally { wait.Unregister(null); PetOllama.Stop(); }
            }
        }
    }
}
