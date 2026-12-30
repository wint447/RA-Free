using System;
using System.Diagnostics;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Threading;
using Forms = System.Windows.Forms;

// 캐릭터 옆에 열리는 말풍선 대화창. 접어도 진행 중인 답변은 계속 받는다.
sealed class Bubble : Window {
    const string Room="AIPet";
    const int Recent=20;
    readonly Window pet;
    readonly Grid view;
    readonly TextBox input;
    readonly TextBlock status;
    readonly Button send;
    readonly ScrollViewer scroll;
    readonly StackPanel messages;
    readonly Path tail;
    readonly DispatcherTimer clock=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(200) };
    readonly Stopwatch watch=new Stopwatch();
    PetEngine active, warmup;
    string phase="";
    bool loading, loaded, busy, closing;

    // 화면 구성을 읽고 입력과 접기 동작을 연결한다.
    public Bubble(Window owner) {
        pet=owner;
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
        tail=(Path)view.FindName("Tail");
        ((Button)view.FindName("Fold")).Click+=(s,e)=>Hide();
        send.Click+=async (s,e)=>{ if(busy) await Stop(); else await Ask(); };
        input.PreviewKeyDown+=async (s,e)=>{
            // 한글 조합 중에는 Key가 ImeProcessed이므로 전송하지 않는다.
            if(e.Key!=Key.Return || (Keyboard.Modifiers & ModifierKeys.Shift)!=0) return;
            e.Handled=true;
            if(!busy) await Ask();
        };
        PreviewKeyDown+=(s,e)=>{ if(e.Key==Key.Escape) { e.Handled=true; Hide(); } };
        // 읽기 전용 글상자 위에서도 대화 전체가 스크롤되게 한다.
        scroll.PreviewMouseWheel+=(s,e)=>{ scroll.ScrollToVerticalOffset(scroll.VerticalOffset-e.Delta/2.0); e.Handled=true; };
        clock.Tick+=(s,e)=>status.Text=phase+" "+(watch.ElapsedMilliseconds/1000.0).ToString("0.0")+"초";
        Closing+=(s,e)=>{ if(!closing) { e.Cancel=true; Hide(); } };
    }

    // 필요한 화면 요소가 모두 연결됐는지 확인한다.
    public bool Ready { get { return input!=null && status!=null && send!=null && scroll!=null && messages!=null && tail!=null; } }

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
        send.IsEnabled=false;
        status.Text="대화 불러오는 중…";
        messages.Children.Clear();
        try {
            var reply=await Task.Run(()=>PetEngine.Load(Room));
            if(reply.error!=null) throw new InvalidOperationException(reply.error);
            var rows=reply.rows ?? new PetTurn[0];
            for(int i=Math.Max(0,rows.Length-Recent);i<rows.Length;i++) { Say(rows[i].prompt,true); Say(rows[i].answer,false); }
            if(rows.Length==0) Note("무엇을 도와드릴까요?",false);
            loaded=true;
            scroll.ScrollToEnd();
        } catch(Exception ex) {
            Note("대화를 불러오지 못했습니다. 접었다가 다시 열면 재시도합니다.\n"+Reason(ex),true);
            status.Text="불러오기 실패";
        }
        loading=false;
        send.IsEnabled=true;
        if(!loaded || closing) return;
        status.Text="모델 준비 중…";
        string result="준비 실패";
        try {
            warmup=new PetEngine();
            await warmup.Run(new { action="preload" },item=>{
                if(item.type=="PRELOAD_READY" || item.type=="PRELOAD_SKIPPED") result="준비 완료";
                else if(item.type=="ERROR" && !closing) Note(Detail(item),true);
            });
        } catch(Exception ex) { if(!closing) Note(Reason(ex),true); }
        warmup=null;
        if(!busy) status.Text=result;
    }

    // 질문을 표시하고 답변 조각을 도착하는 대로 이어 붙인다.
    async Task Ask() {
        string question=input.Text.Trim();
        if(question.Length==0 || busy || loading) return;
        busy=true;
        send.Content="중지";
        input.Clear();
        Say(question,true);
        scroll.ScrollToEnd();
        phase="생각 중…";
        watch.Restart();
        clock.Start();
        TextBox answer=null;
        PetPacket last=null;
        string failure=null;
        var worker=active=new PetEngine();
        try {
            await worker.Run(new { action="stream",session=Room,prompt=question },item=>{
                if(closing) return;
                bool end=AtEnd();
                if(item.type=="DELTA") {
                    if(answer==null) answer=Say("",false);
                    phase="답변 중…";
                    answer.AppendText(item.content);
                } else if(item.type=="TOOL") Note("도구 · "+item.label+"  "+item.detail,false);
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
        send.Content="보내기";
        send.IsEnabled=true;
        string total=" · "+(watch.ElapsedMilliseconds/1000.0).ToString("0.0")+"초";
        bool follow=AtEnd();
        if(failure==null && last!=null && last.type=="COMPLETED") {
            if(last.finish_reason=="length") Note("출력 한도에 도달해 답변이 잘렸을 수 있습니다.",false);
            status.Text="저장 완료"+total;
        } else {
            // 저장되지 않은 질문은 다시 보낼 수 있게 되돌린다.
            if(input.Text.Length==0) { input.Text=question; input.CaretIndex=question.Length; }
            Note(failure ?? "중지했습니다. 이 답변은 다음 대화에 포함되지 않습니다.",failure!=null);
            status.Text=(failure==null ? "중단됨" : "처리 실패")+total;
        }
        if(follow) scroll.ScrollToEnd();
    }

    // 생성 중인 답변에 중지를 요청하고 끝날 때까지 기다린다.
    async Task Stop() {
        var worker=active;
        if(worker==null) return;
        send.IsEnabled=false;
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
    static string Detail(PetPacket item) { return item.message+"\n["+item.code+" / "+item.request_id+"]"; }

    // 엔진이 보낸 오류는 그대로, 통신 실패는 점검할 위치로 안내한다.
    static string Reason(Exception ex) {
        return ex is InvalidOperationException && ex.Message.Contains("[") ? ex.Message
            : "Python 연결 실패. AIPet.exe가 .venv와 desktop_bridge.py가 있는 프로젝트 폴더에 있는지 확인하세요.";
    }

    // 캐릭터를 종료할 때 진행 중인 작업에 종료를 알리고 창을 닫는다.
    public void Shutdown() {
        closing=true;
        clock.Stop();
        if(active!=null) active.Disconnect();
        if(warmup!=null) warmup.Disconnect();
    }
}
