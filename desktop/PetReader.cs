using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;

// 답변과 검증 출력 전용 읽기 창. 파일 경로와 명령을 실행할 수 있는 컨트롤은 두지 않는다.
sealed class PetReader : Window {
    readonly Grid view;
    readonly ComboBox sections;
    readonly TextBox body,search;
    readonly TextBlock info;
    readonly CheckBox wrap;
    readonly List<string> contents=new List<string>();
    readonly List<int> positions=new List<int>();
    readonly int project;
    readonly long question;
    readonly string session;
    int version;
    bool ready;

    T Find<T>(string name) where T:class { return (T)view.FindName(name); }

    // position은 화면 목록의 인덱스와 관계없이 DB의 실제 출처 순번을 유지한다.
    void Add(string title,string text,int position=0) {
        sections.Items.Add(title);
        contents.Add(text);
        positions.Add(position);
    }

    // 원문은 바꾸지 않고 코드 펜스 안쪽만 들여쓰기와 빈 줄을 보존해 별도로 표시한다.
    void AddCode(string text) {
        var code=new StringBuilder();
        string fence=null,language="";
        int count=0;
        foreach(string line in text.Replace("\r\n","\n").Split('\n')) {
            string trimmed=line.TrimStart();
            if(fence==null) {
                if(!trimmed.StartsWith("```") && !trimmed.StartsWith("~~~")) continue;
                int n=3;
                while(n<trimmed.Length && trimmed[n]==trimmed[0]) n++;
                fence=trimmed.Substring(0,n);
                language=trimmed.Substring(n).Trim();
                if(language.Length>40) language=language.Substring(0,40);
                code.Clear();
            } else if(trimmed.StartsWith(fence) && trimmed.TrimEnd().All(c=>c==fence[0])) {
                Add("코드 "+(++count)+"  ·  "+(language=="" ? "일반" : language),code.ToString());
                fence=null;
            } else code.AppendLine(line);
        }
        if(fence!=null) Add("코드 "+(++count)+"  ·  닫히지 않은 블록",code.ToString());
    }

    public PetReader(string text,PetSource[] sources,int projectId,string room,long questionId,string report=null) {
        project=projectId;
        session=room;
        question=questionId;
        bool answer=report==null;
        Title=answer ? "AIPet · 답변 크게 보기" : "AIPet · 검증 결과";
        Width=Math.Min(920,SystemParameters.WorkArea.Width);
        Height=Math.Min(690,SystemParameters.WorkArea.Height);
        MinWidth=Math.Min(620,Width);
        MinHeight=Math.Min(380,Height);
        WindowStartupLocation=WindowStartupLocation.CenterScreen;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Reader.xaml"))
            view=(Grid)XamlReader.Load(stream);
        Content=view;
        sections=Find<ComboBox>("Sections");
        body=Find<TextBox>("Body");
        search=Find<TextBox>("Search");
        info=Find<TextBlock>("Info");
        wrap=Find<CheckBox>("Wrap");
        Find<TextBlock>("Heading").Text=report ?? "AI 답변";
        Add(answer ? "답변 원문" : "검증 출력",text);
        if(answer) {
            AddCode(text);
            if(sources!=null && sources.Length>0) {
                var names=sources.Select(s=>s.path+"  ·  "+s.start+"~"+s.end+"줄").ToArray();
                Add("출처 목록  ·  "+names.Length+"곳",String.Join(Environment.NewLine,names));
                for(int i=0;i<names.Length;i++) Add("출처 "+(i+1)+"  ·  "+names[i],null,i+1);
            }
        }
        sections.SelectionChanged+=async (s,e)=>await SelectSection(answer);
        Find<Button>("Copy").Click+=(s,e)=>Copy(false);
        Find<Button>("CopySelection").Click+=(s,e)=>Copy(true);
        body.SelectionChanged+=(s,e)=>Find<Button>("CopySelection").IsEnabled=ready && body.SelectionLength>0;
        Find<Button>("Close").Click+=(s,e)=>Close();
        Find<Button>("Smaller").Click+=(s,e)=>Zoom(-2);
        Find<Button>("Larger").Click+=(s,e)=>Zoom(2);
        Find<Button>("Next").Click+=(s,e)=>Search(false);
        Find<Button>("Previous").Click+=(s,e)=>Search(true);
        wrap.Checked+=(s,e)=>body.TextWrapping=TextWrapping.Wrap;
        wrap.Unchecked+=(s,e)=>body.TextWrapping=TextWrapping.NoWrap;
        search.KeyDown+=(s,e)=>{ if(e.Key==Key.Enter) { e.Handled=true; Search(Keyboard.Modifiers==ModifierKeys.Shift); } };
        PreviewKeyDown+=(s,e)=>{
            if(e.Key==Key.Escape && !sections.IsDropDownOpen) { e.Handled=true; Close(); }
            if(Keyboard.Modifiers==ModifierKeys.Control && e.Key==Key.F) {
                e.Handled=true; search.Focus(); search.SelectAll();
            }
        };
        Closed+=(s,e)=>version++;
        sections.SelectedIndex=0;
    }

    // 화면에서 임의 경로를 보내지 않고 질문 번호와 순번만 전송해 원본 해시를 재검사한다.
    async Task SelectSection(bool answer) {
        int index=sections.SelectedIndex;
        if(index<0) return;
        int current=++version, position=positions[index];
        sections.ToolTip=sections.SelectedItem;
        ready=false;
        Find<Button>("Copy").IsEnabled=false;
        Find<Button>("CopySelection").IsEnabled=false;
        bool prose=answer && index==0;
        body.FontFamily=new FontFamily(prose ? "Malgun Gothic" : "Consolas, Malgun Gothic");
        wrap.IsChecked=prose;
        string text=contents[index];
        if(position>0) {
            body.Text="";
            info.Text="저장된 출처와 현재 파일을 대조하고 있습니다.";
            if(question<=0 || project<=0) { info.Text="저장된 질문 번호가 없어 원문을 확인할 수 없습니다."; return; }
            try {
                var reply=await Task.Run(()=>PetEngine.Call(new { action="preview",project_id=project,session,question,position }));
                if(current!=version) return;
                text=reply.content;
            } catch(Exception ex) {
                if(current==version) {
                    info.Text="출처 원문을 열 수 없습니다.";
                    body.Text=ex is InvalidOperationException ? ex.Message : Bubble.Reason(ex);
                }
                return;
            }
        }
        body.Text=text ?? "";
        body.Select(0,0);
        body.ScrollToHome();
        ready=body.Text.Length>0;
        Find<Button>("Copy").IsEnabled=ready;
        info.Text=(position>0 ? "답변 당시와 일치 · 줄 번호 포함" : "읽기 전용")+"   ·   Ctrl + F 검색   ·   Esc 닫기";
    }

    // 선택 복사는 표시한 텍스트만, 전체 복사는 현재 항목만 대상으로 한다.
    void Copy(bool selection) {
        if(!ready) return;
        string text=selection ? body.SelectedText : body.Text;
        if(text.Length==0) return;
        try {
            Clipboard.SetText(text);
            info.Text=selection ? "선택한 부분을 복사했습니다." : "현재 항목을 모두 복사했습니다.";
        } catch(System.Runtime.InteropServices.ExternalException) { info.Text="클립보드를 사용하는 다른 앱을 확인하세요."; }
    }

    void Zoom(int amount) { body.FontSize=Math.Max(12,Math.Min(32,body.FontSize+amount)); }

    // 찾은 위치를 선택하고 마지막 결과를 지나면 처음부터 다시 찾는다.
    void Search(bool reverse) {
        if(!ready) return;
        string query=search.Text,text=body.Text;
        if(query.Length==0) { search.Focus(); info.Text="검색할 단어를 입력하세요."; return; }
        var mode=StringComparison.OrdinalIgnoreCase;
        int at=body.SelectionStart;
        int found=reverse ? (at>0 ? text.LastIndexOf(query,at-1,mode) : -1)
                          : text.IndexOf(query,at+body.SelectionLength,mode);
        if(found<0) found=reverse ? text.LastIndexOf(query,mode) : text.IndexOf(query,mode);
        if(found<0) { info.Text="일치하는 내용이 없습니다."; return; }
        body.Select(found,query.Length);
        int line=body.GetLineIndexFromCharacterIndex(found);
        if(line>=0) body.ScrollToLine(line);
        info.Text="일치한 위치를 선택했습니다. Enter 다음 · Shift + Enter 이전";
    }
}