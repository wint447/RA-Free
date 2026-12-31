using System;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Media;

// 저장된 대화, 기억, 프로젝트를 보고 고른 항목만 지우는 창
sealed class PetRecords : Window {
    readonly Grid view;
    readonly TabControl tabs;
    readonly ListBox chats, memories, folders;
    readonly ComboBox scope;
    readonly TextBox note;
    readonly TextBlock result;
    readonly Border confirm;
    readonly Action changed;
    readonly Action<int,string> open;
    object waiting;
    bool busy, closed;

    // 기억이나 대화를 저장하고 지우는 중인지 알려준다.
    public bool Occupied { get { return busy; } }

    // 화면을 읽고 버튼을 연결한다. 삭제는 창 아래에서 한 번 더 확인한다.
    public PetRecords(Action changed,Action<int,string> open) {
        this.changed=changed;
        this.open=open;
        Title="AIPet 기억 관리";
        Width=560;
        Height=560;
        MinWidth=460;
        MinHeight=420;
        Topmost=true;
        WindowStartupLocation=WindowStartupLocation.CenterScreen;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Records.xaml"))
            view=(Grid)XamlReader.Load(stream);
        Content=view;
        tabs=(TabControl)view.FindName("Tabs");
        chats=(ListBox)view.FindName("Chats");
        memories=(ListBox)view.FindName("Memories");
        folders=(ListBox)view.FindName("Folders");
        scope=(ComboBox)view.FindName("Scope");
        note=(TextBox)view.FindName("Note");
        result=(TextBlock)view.FindName("Result");
        confirm=(Border)view.FindName("Confirm");
        foreach(var list in new[]{chats,memories,folders}) list.SelectionChanged+=(s,e)=>{ if(e.Source==s) Sync(); };
        tabs.SelectionChanged+=(s,e)=>{ if(e.Source==tabs) Sync(); };
        note.TextChanged+=(s,e)=>Sync();
        Press("Open",()=>{ var chat=(PetChat)Picked(chats); open(chat.project_id,chat.title); });
        Press("DropChat",()=>Ask(Picked(chats)));
        Press("DropMemory",()=>Ask(Picked(memories)));
        Press("DropProject",()=>Ask(Picked(folders)));
        Press("No",Sync);
        Press("Yes",()=>{ var ignored=Erase(); });
        Press("Add",()=>{ var ignored=Add(); });
        Closed+=(s,e)=>closed=true;
        Loaded+=async (s,e)=>await Send(new { action="records" },"");
        Sync();
    }

    // 이름으로 버튼을 찾아 동작을 연결한다.
    void Press(string name,Action work) { ((Button)view.FindName(name)).Click+=(s,e)=>{ if(!busy) work(); }; }

    // 목록에서 고른 항목의 원본 값을 반환한다.
    static object Picked(ListBox list) { return list.SelectedItem==null ? null : ((ListBoxItem)list.SelectedItem).Tag; }

    // 고른 항목에 맞춰 버튼을 켜고, 선택이 바뀌면 이전 삭제 확인을 취소한다.
    void Sync() {
        waiting=null;
        confirm.Visibility=Visibility.Collapsed;
        tabs.IsEnabled=!busy;
        var chat=(PetChat)Picked(chats);
        ((Button)view.FindName("Open")).IsEnabled=chat!=null && chat.provider=="ollama";
        ((Button)view.FindName("DropChat")).IsEnabled=chat!=null;
        ((Button)view.FindName("DropMemory")).IsEnabled=Picked(memories)!=null;
        ((Button)view.FindName("DropProject")).IsEnabled=Picked(folders)!=null;
        ((Button)view.FindName("Add")).IsEnabled=note.Text.Trim().Length>0;
    }

    // 지워지는 범위를 알리고 확인을 기다린다.
    void Ask(object item) {
        if(item==null) return;
        waiting=item;
        ((TextBlock)view.FindName("Question")).Text=item is PetChat
            ? "이 대화와 관련 작업 기록을 지울까요? 되돌릴 수 없습니다. 이미 저장한 파일은 그대로입니다."
            : item is PetMemory ? "이 기억을 지울까요? 되돌릴 수 없습니다."
            : "'"+((PetProject)item).name+"'의 대화, 기억, 색인과 파일 되돌리기 기록을 지울까요? 되돌릴 수 없습니다. 실제 폴더와 파일은 그대로입니다.";
        ((Button)view.FindName("Yes")).Content=item is PetProject ? "빼기" : "삭제";
        confirm.Visibility=Visibility.Visible;
    }

    // 확인한 항목을 지우고 말풍선에도 반영한다.
    async Task Erase() {
        object item=waiting;
        if(item==null) return;
        var chat=item as PetChat;
        var memory=item as PetMemory;
        string kind=chat!=null ? "chat" : memory!=null ? "memory" : "project";
        long id=chat!=null ? chat.id : memory!=null ? memory.id : ((PetProject)item).id;
        if(await Send(new { action="records",op="erase",kind,id },kind=="project" ? "목록에서 뺐습니다." : "지웠습니다.") && kind!="memory") changed();
    }

    // 입력한 내용을 고른 범위의 기억으로 저장한다.
    async Task Add() {
        var owner=scope.SelectedItem as PetProject;
        if(await Send(new { action="records",op="add",content=note.Text,project_id=owner==null || owner.id==0 ? null : (object)owner.id },"기억했습니다. 다음 질문부터 참고합니다.")) note.Clear();
    }

    // 엔진에 요청하고 돌아온 최신 목록을 표시한다. 실패하면 기존 목록을 유지한다.
    async Task<bool> Send(object request,string done) {
        busy=true;
        Sync();
        result.Text="처리하는 중…";
        string failure=null;
        try {
            var reply=await Task.Run(()=>PetEngine.Call(request));
            if(!closed) Fill(reply);
        } catch(Exception ex) { failure=Bubble.Reason(ex); }
        busy=false;
        result.Foreground=failure==null ? Brushes.DimGray : Brushes.Firebrick;
        result.Text=failure ?? done;
        Sync();
        return failure==null;
    }

    // 세 목록과 기억을 적용할 범위를 새로 채운다.
    void Fill(PetReply reply) {
        chats.Items.Clear();
        foreach(var x in reply.chats ?? new PetChat[0])
            Put(chats,x,x.preview.Length>0 ? x.preview : "(완료된 질문 없음)",
                x.title+"  ·  "+(x.project.Length>0 ? x.project : "일반 대화")+"  ·  질문 "+x.turns+"개"+(x.provider=="ollama" ? "" : "  ·  외부 AI"));
        memories.Items.Clear();
        foreach(var x in reply.memories ?? new PetMemory[0]) Put(memories,x,x.content,x.owner);
        folders.Items.Clear();
        var before=scope.SelectedItem as PetProject;
        scope.Items.Clear();
        scope.Items.Add(new PetProject { name="모든 대화" });
        foreach(var x in reply.projects ?? new PetProject[0]) {
            Put(folders,x,x.ToString(),x.root);
            scope.Items.Add(x);
        }
        scope.SelectedItem=scope.Items.Cast<PetProject>().FirstOrDefault(x=>before!=null && x.id==before.id) ?? scope.Items[0];
    }

    // 제목과 설명 두 줄로 항목을 표시한다.
    static void Put(ListBox list,object value,string title,string detail) {
        var body=new StackPanel { Margin=new Thickness(4,5,4,5) };
        body.Children.Add(new TextBlock { Text=title,TextWrapping=TextWrapping.Wrap,Foreground=Brushes.Black });
        body.Children.Add(new TextBlock { Text=detail,TextTrimming=TextTrimming.CharacterEllipsis,FontSize=11,Foreground=Brushes.Gray,Margin=new Thickness(0,2,0,0) });
        list.Items.Add(new ListBoxItem { Content=body,Tag=value,ToolTip=detail });
    }
}
