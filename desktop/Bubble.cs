using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Threading;
using Forms = System.Windows.Forms;
using Shape = System.Windows.Shapes.Path;

// 캐릭터 옆에 열리는 말풍선 대화창. 접어도 진행 중인 답변은 계속 받는다.
sealed partial class Bubble : Window {
    const string First="AIPet";
    static readonly string Current=PetPaths.File("aipet-room.txt");
    static readonly string Chosen=PetPaths.File("aipet-project.txt");
    static readonly Regex AboutFiles=new Regex(@"[A-Za-z]:[\\/]|\.(py|cs|js|ts|java|md|txt|json|sql|pdf|docx|hwpx?)\b|파일|폴더|프로젝트|소스",RegexOptions.IgnoreCase);
    const int Recent=20;
    readonly Window pet;
    readonly Grid view;
    readonly TextBox input;
    readonly TextBlock status;
    readonly Button send, fresh;
    readonly ScrollViewer scroll;
    readonly StackPanel messages;
    readonly ComboBox projects;
    readonly Shape tail;
    readonly DispatcherTimer clock=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(200) };
    readonly Stopwatch watch=new Stopwatch();
    PetEngine active, warmup;
    PetSetup setup;
    string phase="", room=First;
    int project;
    bool loading, loaded, busy, closing, filling, hinted, warmed, resetting;

    // 접혀 있는 동안 답변이 끝나면 성공 여부를 캐릭터에 알린다.
    public event Action<bool> Finished;

    // 대화 상태가 바뀌면 캐릭터 동작에 쓸 이름을 전달한다.
    public event Action<string> Changed;

    // 지금 이어지는 대화 상태. 답변 중이 아니면 idle이다.
    public string Mood { get; private set; }

    // 같은 상태가 반복되면 다시 알리지 않는다. 완료와 오류는 잠깐 보여준 뒤 대기로 돌아간다.
    void Feel(string mood) {
        string keep=mood=="think" || mood=="talk" || mood=="review" ? mood : "idle";
        if(keep==Mood && keep==mood) return;
        Mood=keep;
        if(Changed!=null) Changed(mood);
    }

    // 화면 구성을 읽고 입력과 접기 동작을 연결한다.
    public Bubble(Window owner) {
        pet=owner;
        approvalDeadline.Tick+=(s,e)=>{
            approvalDeadline.Stop();
            if(active==null || pending==null) return;
            Note("승인 시간이 만료되었습니다. 작업을 다시 요청하세요.",true);
            Respond(active,pending,false);
        };
        Mood="idle";
        Title="AIPet 대화";
        WindowStyle=WindowStyle.None;
        AllowsTransparency=true;
        Background=Brushes.Transparent;
        ResizeMode=ResizeMode.NoResize;
        ShowInTaskbar=false;
        Topmost=true;
        SizeToContent=SizeToContent.WidthAndHeight;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Bubble.xaml"))
            view=(Grid)XamlReader.Load(stream);
        Content=view;
        input=(TextBox)view.FindName("Input");
        status=(TextBlock)view.FindName("Status");
        send=(Button)view.FindName("Send");
        scroll=(ScrollViewer)view.FindName("Scroll");
        messages=(StackPanel)view.FindName("Messages");
        tail=(Shape)view.FindName("Tail");
        ((Button)view.FindName("Fold")).Click+=(s,e)=>Hide();
        fresh=(Button)view.FindName("Fresh");
        fresh.Click+=(s,e)=>Reset();
        projects=(ComboBox)view.FindName("Projects");
        projects.SelectionChanged+=async (s,e)=>{ if(!filling) await Choose(); };
        ConnectAdd();
        PetSetup.Changed+=ModelChanged;
        room=ReadRoom();
        int.TryParse(ReadText(Chosen),out project);
        send.Click+=async (s,e)=>{ if(busy) await Stop(); else await Ask(); };
        input.PreviewKeyDown+=async (s,e)=>{
            // 한글 조합 중에는 Key가 ImeProcessed이므로 전송하지 않는다.
            if(e.Key!=Key.Return || (Keyboard.Modifiers & ModifierKeys.Shift)!=0) return;
            e.Handled=true;
            if(!busy) await Ask();
        };
        PreviewKeyDown+=(s,e)=>{ if(e.Key==Key.Escape && !projects.IsDropDownOpen) { e.Handled=true; Hide(); } };
        // 읽기 전용 글상자 위에서도 대화 전체가 스크롤되게 한다.
        scroll.PreviewMouseWheel+=(s,e)=>{ scroll.ScrollToVerticalOffset(scroll.VerticalOffset-e.Delta/2.0); e.Handled=true; };
        clock.Tick+=(s,e)=>status.Text=phase+" "+(watch.ElapsedMilliseconds/1000.0).ToString("0.0")+"초";
        Closing+=(s,e)=>{ if(!closing) { e.Cancel=true; Hide(); } };
    }

    // 필요한 화면 요소가 모두 연결됐는지 확인한다.
    public bool Ready { get { return input!=null && fresh!=null && projects!=null && status!=null && send!=null && scroll!=null && messages!=null && tail!=null; } }

    // 닫혀 있으면 열고 열려 있으면 접는다.
    public async void Toggle() {
        if(IsVisible) { Hide(); return; }
        if(Owner==null) Owner=pet;
        Place();
        Show();
        Activate();
        input.Focus();
        if(!loaded && !loading) await Prepare();
    }

    // 캐릭터가 있는 모니터 안에서 넓은 쪽으로 펼치고 꼬리를 캐릭터에 맞춘다.
    public void Place() {
        var source=PresentationSource.FromVisual(pet);
        if(source==null || source.CompositionTarget==null) return;
        var scale=source.CompositionTarget.TransformToDevice;
        var area=Forms.Screen.FromRectangle(new System.Drawing.Rectangle((int)(pet.Left*scale.M11),(int)(pet.Top*scale.M22),
            (int)(pet.ActualWidth*scale.M11),(int)(pet.ActualHeight*scale.M22))).WorkingArea;
        double left=area.Left/scale.M11, right=area.Right/scale.M11, top=area.Top/scale.M22, bottom=area.Bottom/scale.M22;
        bool before=pet.Left-left>=view.Width || pet.Left-left>=right-pet.Left-pet.ActualWidth;
        double x=before ? pet.Left-view.Width+12 : pet.Left+pet.ActualWidth-12;
        double middle=pet.Top+pet.ActualHeight*0.4;
        Left=Math.Max(left,Math.Min(x,right-view.Width));
        Top=Math.Max(top,Math.Min(middle-view.Height*0.7,bottom-view.Height));
        // 꼬리는 테두리 안쪽에서 시작해 이음선을 가린다.
        tail.RenderTransform=new ScaleTransform(before ? 1 : -1,1);
        Canvas.SetLeft(tail,before ? view.Width-18 : 3);
        Canvas.SetTop(tail,Math.Max(40,Math.Min(middle-Top-11,view.Height-62)));
    }

    // 처음 열 때만 최근 대화를 표시하고 모델을 미리 준비한다.
    async Task Prepare() {
        loading=true;
        send.IsEnabled=fresh.IsEnabled=projects.IsEnabled=false;
        status.Text="대화 불러오는 중…";
        CloseReaders();
        messages.Children.Clear();
        try {
            // 목록과 대화를 함께 불러오고, 고른 프로젝트가 없어졌으면 일반 대화로 돌아간다.
            var list=Task.Run(()=>PetEngine.Call(new { action="projects" }));
            var history=Task.Run(()=>PetEngine.Call(LoadRequest()));
            Fill((await list).projects);
            if(project!=0 && projects.SelectedIndex==0) {
                project=0;
                SaveText(Chosen,"0");
                var ignored=history.ContinueWith(t=>t.Exception);
                history=Task.Run(()=>PetEngine.Call(LoadRequest()));
            }
            var reply=await history;
            var rows=reply.rows ?? new PetTurn[0];
            for(int i=Math.Max(0,rows.Length-Recent);i<rows.Length;i++) { Say(rows[i].prompt,true); Finish(Say(rows[i].answer,false),rows[i].sources,rows[i].id); }
            if(rows.Length==0) Welcome();
            loaded=true;
            scroll.ScrollToEnd();
        } catch(Exception ex) {
            Note("대화를 불러오지 못했습니다. 접었다가 다시 열면 재시도합니다. 우클릭 메뉴의 설정에서 연결 상태를 볼 수 있습니다.\n"+Reason(ex),true);
            status.Text="불러오기 실패";
        }
        loading=false;
        send.IsEnabled=fresh.IsEnabled=projects.IsEnabled=true;
        if(!loaded || closing || warmed) { if(loaded) status.Text="준비 완료"; return; }
        await Warm();
    }

    // 모델을 미리 준비하고, 고르거나 받아야 할 모델이 있으면 안내를 표시한다.
    async Task Warm() {
        if(closing || warmup!=null) return;
        if(setup!=null && setup.Working) { KeepSetup(); status.Text="모델 받는 중"; return; }
        warmed=true;
        if(!busy) status.Text="모델 준비 중…";
        string result="준비 실패";
        PetSetupInfo need=null;
        try {
            warmup=new PetEngine();
            await warmup.Run(new { action="preload",guide=true },item=>{
                if(item.type=="PRELOAD_READY" || item.type=="PRELOAD_SKIPPED") result="준비 완료";
                else if(item.type=="SETUP" && item.setup.state!="selected") need=item.setup;
                else if(item.type=="SETUP" && !closing) Note(item.setup.model+" 모델을 사용합니다. 설정에서 바꿀 수 있습니다.",false);
                else if(item.type=="ERROR" && !closing) Note(Detail(item),true);
            });
        } catch(Exception ex) { if(!closing) Note(Reason(ex),true); }
        warmup=null;
        if(closing) return;
        if(need!=null) {
            result="모델 설정 필요";
            if(setup==null) setup=new PetSetup(Warm) { Listed=true };
            setup.Display(need);
            KeepSetup();
            scroll.ScrollToEnd();
        } else if(result=="준비 완료") DropSetup();
        if(result!="준비 완료") warmed=false;
        if(!busy) status.Text=result;
    }

    // 대화를 비워도 끝나지 않은 모델 안내는 계속 보여준다.
    void KeepSetup() {
        if(setup==null) return;
        messages.Children.Remove(setup);
        messages.Children.Add(setup);
    }

    // 모델이 준비되면 안내를 치운다.
    void DropSetup() {
        if(setup==null) return;
        messages.Children.Remove(setup);
        setup=null;
    }

    // 말풍선이나 설정에서 모델을 고르면 안내를 치우고 그 모델을 준비한다.
    async void ModelChanged() {
        if(setup==null || closing) return;
        DropSetup();
        Note("대화 모델이 준비되었습니다. 설정에서 바꿀 수 있습니다.",false);
        await Warm();
    }

    // 질문을 표시하고 답변 조각을 도착하는 대로 이어 붙인다.
    async Task Ask() {
        string question=input.Text.Trim();
        if(PetSettings.Managing) { status.Text="모델 관리 중입니다."; return; }
        if(question.Length==0 || busy || loading) return;
        if(setup!=null) {
            KeepSetup();
            Note("먼저 위 안내에서 대화 모델을 준비하세요.",true);
            return;
        }
        string goal=PetRequest.Parse(question);
        if(goal!=null) {
            if(goal=="" || project==0) {
                Note(goal=="" ? PetRequest.Help : "위에서 작업할 프로젝트를 선택하거나 +로 폴더를 추가한 후 다시 보내세요.",true);
                return;
            }
            input.Clear();
            await FileAction(goal,question,false);
            return;
        }
        busy=true;
        projects.IsEnabled=false;
        send.Content="중지";
        input.Clear();
        Say(question,true);
        scroll.ScrollToEnd();
        if(project==0 && !hinted && AboutFiles.IsMatch(question)) {
            hinted=true;
            Note("일반 대화에서는 파일을 볼 수 없습니다. 파일에 관한 질문이면 위에서 프로젝트를 선택하거나 +로 폴더를 추가하세요.",false);
            scroll.ScrollToEnd();
        }
        PetSource[] sources=null;
        phase="생각 중…";
        Feel("think");
        watch.Restart();
        clock.Start();
        TextBox answer=null;
        PetPacket last=null;
        string failure=null;
        var worker=active=new PetEngine();
        try {
            await worker.Run(new { action="stream",session=room,prompt=question,project_id=ProjectKey(project) },item=>{
                if(closing) return;
                bool end=AtEnd();
                if(item.sources!=null) sources=item.sources;
                if(item.type=="DELTA") {
                    if(answer==null) answer=Say("",false);
                    phase="답변 중…";
                    Feel("talk");
                    answer.AppendText(item.content);
                } else if(item.type=="TOOL") { Feel("think"); Note("도구 · "+item.label+"  "+item.detail,false);
                    if(item.preview_id>0) Note("저장하려면 파일과 줄을 지정해 요청하세요. 예) sample.txt 2줄을 hello로 변경해줘",false);
                }
                else if(item.type=="USAGE") phase="저장 중…";
                else if(item.type=="COMPLETED" || item.type=="CANCELLED" || item.type=="ERROR") last=item;
                if(end) scroll.ScrollToEnd();
            });
            if(last!=null && last.type=="ERROR") failure=Detail(last);
        } catch(Exception ex) { if(!worker.Forced) failure=Reason(ex); }
        clock.Stop();
        active=null;
        busy=false;
        if(closing) return;
        Feel(failure!=null ? "error" : last!=null && last.type=="COMPLETED" ? "done" : "idle");
        send.Content="보내기";
        send.IsEnabled=projects.IsEnabled=true;
        string total=" · "+(watch.ElapsedMilliseconds/1000.0).ToString("0.0")+"초";
        bool follow=AtEnd();
        if(answer!=null) Finish(answer,failure==null && last!=null && last.type=="COMPLETED" ? sources : null,last==null ? 0 : last.question_id);
        if(failure==null && last!=null && last.type=="COMPLETED") {
            if(last.finish_reason=="length") Note("출력 한도에 도달해 답변이 잘렸을 수 있습니다.",false);
            status.Text="저장 완료"+total;
        } else {
            // 저장되지 않은 질문은 다시 보낼 수 있게 되돌린다.
            if(input.Text.Length==0) { input.Text=question; input.CaretIndex=question.Length; }
            Note(failure ?? "중지했습니다. 이 답변은 다음 대화에 포함되지 않습니다.",failure!=null);
            status.Text=(failure==null ? "중단됨" : "처리 실패")+total;
        }
        if(follow) { scroll.UpdateLayout(); scroll.ScrollToEnd(); }
        if(!IsVisible && Finished!=null) Finished(failure==null);
    }

    // 답변 중이면 중지하고 화면과 입력을 비운 뒤 새 대화방으로 바꾼다. 이전 대화는 지우지 않는다.
    public async void Reset() {
        if(loading || resetting) return;
        resetting=true;
        fresh.IsEnabled=false;
        if(busy) {
            await Stop();
            while(busy && !closing) await Task.Delay(50);
        }
        resetting=false;
        if(closing) return;
        fresh.IsEnabled=true;
        room=First+" "+DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss");
        SaveText(Current,room);
        hinted=false;
        CloseReaders();
        messages.Children.Clear();
        input.Clear();
        Note("말풍선을 초기화했습니다. 이전 대화는 우클릭 메뉴의 기억 관리에서 다시 열 수 있습니다.",false);
        Welcome();
        KeepSetup();
        status.Text="초기화됨";
        // 아직 목록과 모델을 준비하지 않았으면 다음에 열 때 불러온다.
        if(!loaded) return;
        input.Focus();
    }

    // 저장된 대화나 프로젝트를 지운 뒤 목록과 화면을 다시 읽는다. 아직 연 적이 없으면 처음 열 때 읽는다.
    public async void Reload() {
        while((loading || resetting) && !closing) await Task.Delay(50);
        if(!closing && loaded && !busy) await Prepare();
    }

    // 백업에서 복원하면 처음 여는 것처럼 대화와 프로젝트를 다시 읽는다.
    public async void Restored() {
        while((loading || resetting) && !closing) await Task.Delay(50);
        if(closing || busy) return;
        loaded=false;
        if(IsVisible) await Prepare();
    }

    // 이전 대화를 골라 이어서 연다. 답변 중이면 바꾸지 않는다.
    public async Task Continue(int owner,string name) {
        while((loading || resetting) && !closing) await Task.Delay(50);
        if(closing || busy) return;
        project=owner;
        room=name;
        hinted=false;
        SaveText(Chosen,project.ToString());
        SaveText(Current,room);
        loaded=false;
        if(IsVisible) await Prepare();
        else Toggle();
    }

    // 마지막에 쓰던 대화방을 읽고 값이 없거나 잘못되면 기본 대화방을 쓴다.
    static string ReadRoom() {
        string name=ReadText(Current);
        return name.Length>0 && name.Length<=128 && name.IndexOf('\n')<0 ? name : First;
    }

    // 화면 설정 파일을 읽고 없거나 읽을 수 없으면 빈 글자를 반환한다.
    static string ReadText(string path) {
        try { return File.Exists(path) ? File.ReadAllText(path).Trim() : ""; }
        catch(IOException) { return ""; } catch(UnauthorizedAccessException) { return ""; }
    }

    // 화면 설정을 저장한다. 실패해도 대화는 계속한다.
    static void SaveText(string path,string value) {
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path,value);
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
    }

    // 일반 대화는 프로젝트 번호 없이 요청한다.
    static object ProjectKey(int id) { return id==0 ? null : (object)id; }

    // 현재 대화방과 프로젝트의 이력을 조회하는 요청을 만든다.
    object LoadRequest() { return new { action="load",session=room,project_id=ProjectKey(project) }; }

    // 등록된 프로젝트를 표시하고 마지막 선택을 되살린다.
    void Fill(PetProject[] rows) {
        filling=true;
        projects.Items.Clear();
        projects.Items.Add(new PetProject { name="일반 대화" });
        foreach(var row in rows ?? new PetProject[0]) projects.Items.Add(row);
        projects.SelectedItem=projects.Items.Cast<PetProject>().FirstOrDefault(p=>p.id==project) ?? projects.Items[0];
        filling=false;
    }

    // 고른 프로젝트를 기억하고 그 프로젝트의 대화를 표시한다.
    async Task Choose() {
        var picked=projects.SelectedItem as PetProject;
        if(picked==null || picked.id==project || busy || loading) return;
        project=picked.id;
        hinted=false;
        SaveText(Chosen,project.ToString());
        await Prepare();
        input.Focus();
    }

    // 빈 대화에 지금 할 수 있는 일을 알린다.
    void Welcome() {
        Note(project==0 ? "무엇을 도와드릴까요? 파일을 보려면 위에서 프로젝트를 선택하거나 +로 폴더를 추가하세요."
            : "생성 예) docs/hello.txt 만들어줘. 인사말 한 줄\n수정 예) docs/hello.txt 1줄을 안녕으로 변경해줘\n자동 탐색 예) 로그인 오류 문구를 찾아서 고쳐줘",false);
    }

    // 끝난 답변에 서식을 적용하고 원문을 복사하는 버튼을 붙인다.
    void Finish(TextBox answer,PetSource[] sources,long questionId) {
        string text=answer.Text;
        if(text.Trim().Length==0) return;
        var frame=(Border)answer.Parent;
        var styled=PetMarkdown.Render(text,246);
        if(styled!=null) frame.Child=styled;
        var copy=new Button { Content="복사",Width=44,Height=20,FontSize=11,Background=Brushes.Transparent,Foreground=Paint("#6B7280"),
            HorizontalAlignment=HorizontalAlignment.Left,Margin=new Thickness(2,-3,0,5),ToolTip="답변 원문 복사" };
        copy.Click+=async (s,e)=>{
            // 다른 프로그램이 클립보드를 쓰는 중이면 실패를 표시한다.
            try { Clipboard.SetText(text.Replace("\r\n","\n").Replace("\n",Environment.NewLine)); copy.Content="복사됨"; }
            catch(System.Runtime.InteropServices.ExternalException) { copy.Content="실패"; }
            await Task.Delay(1500);
            copy.Content="복사";
        };
        int place=messages.Children.IndexOf(frame)+1;
        var actions=new StackPanel { Orientation=Orientation.Horizontal };
        var open=ReaderButton("크게 보기",text,sources,questionId,null);
        open.Width=78;
        open.Height=24;
        open.FontSize=11.5;
        open.Margin=new Thickness(0,0,4,6);
        actions.Children.Add(open);
        actions.Children.Add(copy);
        messages.Children.Insert(place,actions);
        if(sources==null || sources.Length==0) return;
        // 같은 범위는 한 번만, 최대 5곳까지 표시한다.
        var lines=sources.Select(x=>x.path+"  "+x.start+"~"+x.end+"줄").Distinct().ToArray();
        string list=String.Join("\n",lines.Take(5))+(lines.Length>5 ? "\n외 "+(lines.Length-5)+"곳" : "");
        messages.Children.Insert(place,new TextBlock { Text="참고한 파일\n"+list,TextWrapping=TextWrapping.Wrap,FontSize=11,
            Margin=new Thickness(6,-1,4,5),Foreground=Paint("#4B6584") });
    }

    // 열었던 응답의 프로젝트와 대화방을 유지하고 동일한 창의 중복 생성을 막는다.
    Button ReaderButton(string label,string text,PetSource[] sources,long questionId,string report) {
        int owner=project;
        string session=room;
        var button=Choice(label);
        PetReader reader=null;
        button.Click+=(s,e)=>{
            if(closing || owner!=project || session!=room) return;
            if(reader!=null) {
                if(reader.WindowState==WindowState.Minimized) reader.WindowState=WindowState.Normal;
                reader.Activate();
                return;
            }
            reader=new PetReader(text,sources,owner,session,questionId,report) { Owner=this, Topmost=Topmost };
            reader.Closed+=(a,b)=>reader=null;
            reader.Show();
        };
        return button;
    }

    // 다른 프로젝트나 대화로 이동할 때 이전 원문을 화면에 남기지 않는다.
    void CloseReaders() {
        foreach(var reader in OwnedWindows.OfType<PetReader>().ToArray()) reader.Close();
    }

    // 생성 중인 답변에 중지를 요청하고 끝날 때까지 기다린다.
    async Task Stop() {
        var worker=active;
        if(worker==null) return;
        send.IsEnabled=false;
        ClearApproval();
        phase="중지하는 중…";
        await worker.Cancel(10000);
    }

    // 사용자가 대화의 마지막 부분을 보고 있는지 확인한다.
    bool AtEnd() { return scroll.VerticalOffset>=scroll.ScrollableHeight-24; }

    // 선택과 복사가 가능한 메시지 한 개를 좌우로 구분해 추가한다.
    TextBox Say(string text,bool mine) {
        var box=new TextBox {
            Text=text,IsReadOnly=true,TextWrapping=TextWrapping.Wrap,BorderThickness=new Thickness(0),Background=Brushes.Transparent,
            Foreground=Paint(mine ? "#FFFFFF" : "#1F2937"),Padding=new Thickness(0)
        };
        messages.Children.Add(new Border {
            Child=box,CornerRadius=new CornerRadius(12),Padding=new Thickness(9,7,9,7),MaxWidth=264,
            Margin=new Thickness(0,3,0,5),Background=Paint(mine ? "#5B6B82" : "#E6E9EE"),
            HorizontalAlignment=mine ? HorizontalAlignment.Right : HorizontalAlignment.Left
        });
        return box;
    }

    // 안내와 오류를 대화와 구분되는 작은 글씨로 표시한다.
    void Note(string text,bool bad) {
        messages.Children.Add(new TextBlock { Text=text,TextWrapping=TextWrapping.Wrap,FontSize=11.5,Margin=new Thickness(4,3,4,6),
            Foreground=Paint(bad ? "#B42318" : "#6B7280") });
        if(bad) scroll.ScrollToEnd();
    }

    // 색상 코드를 붓으로 바꾼다.
    static Brush Paint(string color) { return (Brush)new BrushConverter().ConvertFromString(color); }

    // 엔진 오류에 로그 검색용 코드와 추적 번호를 붙인다.
    internal static string Detail(PetPacket item) { return item.message+"\n["+item.code+" / "+item.request_id+"]"; }

    // 엔진이 보낸 오류는 그대로, 통신 실패는 점검할 위치로 안내한다.
    internal static string Reason(Exception ex) {
        return ex is InvalidOperationException && ex.Message.Contains("[") ? ex.Message
            : String.Join(" [",PetEngine.Fault(ex).Reverse())+"]";
    }

    // 캐릭터를 종료할 때 진행 중인 작업에 종료를 알리고 창을 닫는다.
    public void Shutdown() {
        closing=true;
        ClearApproval();
        clock.Stop();
        if(active!=null) active.Disconnect();
        if(warmup!=null) warmup.Disconnect();
        if(setup!=null) setup.Stop();
    }
}
