using System;
using System.Drawing;
using System.Windows.Forms;
using System.Threading.Tasks;

// 선택한 프로젝트의 검색 데이터와 현재 대화방 근거를 읽기 전용으로 보여준다.
sealed class ProjectManager : Form {
    readonly int project;
    readonly string room;
    readonly Label path=Line("프로젝트 확인 중…");
    readonly Label stats=Line("");
    readonly Label state=Line("");
    readonly Button refresh=new Button { Text="변경 파일 재색인", Width=137, Height=33 };
    readonly Button vectors=new Button { Text="벡터 갱신", Width=110, Height=33 };
    readonly Button stop=new Button { Text="중지", Width=76, Height=33, Enabled=false };
    readonly ProgressBar progress=new ProgressBar { Dock=DockStyle.Fill };
    readonly TabControl tabs=new TabControl { Dock=DockStyle.Fill };
    readonly ListView files=Grid(), issues=Grid(), refs=Grid();
    readonly TextBox preview=new TextBox { ReadOnly=true, Multiline=true, Dock=DockStyle.Fill,
        ScrollBars=ScrollBars.Both, WordWrap=false, BackColor=Color.White, Font=new Font("Consolas",10) };
    readonly Button show=new Button { Text="선택한 원문 보기", Width=155, Height=32, Enabled=false };
    Worker worker;
    bool waiting;
    public bool Changed { get; private set; }

    static Label Line(string text) {
        return new Label { Text=text, AutoEllipsis=true, Dock=DockStyle.Fill, TextAlign=ContentAlignment.MiddleLeft };
    }
    static ListView Grid() {
        return new ListView { View=View.Details, Dock=DockStyle.Fill, FullRowSelect=true,
            MultiSelect=false, HideSelection=false, BorderStyle=BorderStyle.FixedSingle };
    }
    TabPage Page(string title, Control body) {
        var page=new TabPage(title) { Padding=new Padding(8), BackColor=Color.White };
        page.Controls.Add(body);
        tabs.TabPages.Add(page);
        return page;
    }

    public ProjectManager(int id,string name,string session) {
        project=id;
        room=String.IsNullOrWhiteSpace(session) ? "default" : session;
        Text="프로젝트 관리 — "+name;
        StartPosition=FormStartPosition.CenterParent;
        Font=new Font("Malgun Gothic",10);
        MinimumSize=new Size(830,560);
        ClientSize=new Size(960,670);
        BackColor=Color.FromArgb(242,245,248);
        var layout=new TableLayoutPanel { Dock=DockStyle.Fill, Padding=new Padding(16),
            ColumnCount=1, RowCount=7 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        foreach (int height in new[]{32,38,44,15,34,0,30})
            layout.RowStyles.Add(height==0 ? new RowStyle(SizeType.Percent,100) : new RowStyle(SizeType.Absolute,height));
        stats.Font=new Font(Font.FontFamily,12,FontStyle.Bold);
        stats.ForeColor=Color.FromArgb(25,78,116);
        var bar=new FlowLayoutPanel { Dock=DockStyle.Fill, Margin=Padding.Empty };
        bar.Controls.AddRange(new Control[]{refresh,vectors,stop});
        layout.Controls.Add(path,0,0);
        layout.Controls.Add(stats,0,1);
        layout.Controls.Add(bar,0,2);
        layout.Controls.Add(progress,0,3);
        layout.Controls.Add(state,0,4);
        layout.Controls.Add(tabs,0,5);
        layout.Controls.Add(Line("파일 변경 후 색인을 검사하고 벡터를 갱신하세요. 원문은 답변 당시와 일치할 때만 표시됩니다."),0,6);
        Controls.Add(layout);
        files.Columns.Add("프로젝트 상대 경로",536);
        files.Columns.Add("조각",65);
        files.Columns.Add("저장 벡터",93);
        files.Columns.Add("상태",112);
        issues.Columns.Add("구분",115);
        issues.Columns.Add("경로 및 사유",710);
        refs.Columns.Add("참고 파일",270);
        refs.Columns.Add("줄",142);
        refs.Columns.Add("상태",115);
        refs.Columns.Add("질문 (최근 순)",350);
        Page("색인 파일",files);
        Page("제외 및 오류",issues);
        var pane=new TableLayoutPanel { Dock=DockStyle.Fill, ColumnCount=1, RowCount=3 };
        pane.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        pane.RowStyles.Add(new RowStyle(SizeType.Percent,45));
        pane.RowStyles.Add(new RowStyle(SizeType.Absolute,38));
        pane.RowStyles.Add(new RowStyle(SizeType.Percent,55));
        pane.Controls.Add(refs,0,0);
        pane.Controls.Add(show,0,1);
        pane.Controls.Add(preview,0,2);
        Page("대화 출처",pane);
        Shown+=async (s,e)=>await LoadReport();
        refresh.Click+=async (s,e)=>await ProcessIndex(false);
        vectors.Click+=async (s,e)=>await ProcessIndex(true);
        stop.Click+=async (s,e)=>{
            var job=worker;
            if (job==null) return;
            stop.Enabled=false;
            state.Text="중지 요청 중…";
            await job.Cancel(10000);
        };
        refs.SelectedIndexChanged+=(s,e)=>{
            show.Enabled=!waiting && refs.SelectedItems.Count==1;
            preview.Clear();
        };
        refs.DoubleClick+=async (s,e)=>await Preview();
        show.Click+=async (s,e)=>await Preview();
        FormClosing+=(s,e)=>{
            if (worker!=null) { e.Cancel=true; state.Text="먼저 중지를 누르거나 작업 완료를 기다리세요."; }
        };
    }

    void Busy(bool value) {
        waiting=value;
        refresh.Enabled=vectors.Enabled=refs.Enabled=!value;
        show.Enabled=!value && refs.SelectedItems.Count==1;
        stop.Enabled=worker!=null;
        progress.Style=value ? ProgressBarStyle.Marquee : ProgressBarStyle.Blocks;
        progress.Value=0;
    }

    // 제외 경로와 읽기 실패를 분리하고 저장된 벡터 수를 파일별로 집계한다.
    void Display(Reply data) {
        path.Text=data.root;
        int chunks=0, count=0;
        files.BeginUpdate();
        files.Items.Clear();
        foreach (var f in data.entries) {
            chunks+=f.chunks;
            count+=f.vectors;
            var row=new ListViewItem(new[]{f.path,f.chunks.ToString(),f.vectors.ToString(),
                f.chunks==0 ? "조각 없음" : f.chunks==f.vectors ? "저장됨" : "갱신 필요"});
            if (f.chunks!=f.vectors) row.ForeColor=Color.DarkOrange;
            files.Items.Add(row);
        }
        files.EndUpdate();
        stats.Text="파일 "+data.entries.Length+"개      조각 "+chunks+"개      저장 벡터 "+count+"개      미생성 "+(chunks-count)+"개";
        issues.BeginUpdate();
        issues.Items.Clear();
        if (data.truncated) issues.Items.Add(new ListViewItem(new[]{"한도 초과","일부 경로는 검사되지 않았습니다."}));
        foreach (var f in data.failures) issues.Items.Add(new ListViewItem(new[]{"실패·제외",f}){ ForeColor=Color.Firebrick });
        foreach (var f in data.document_skips ?? new string[0]) issues.Items.Add(new ListViewItem(new[]{"문서 제외",f}){ ForeColor=Color.DarkOrange });
        foreach (var f in data.excluded) issues.Items.Add(new ListViewItem(new[]{"규칙 제외",f}));
        issues.EndUpdate();
        tabs.TabPages[1].Text="제외 및 오류 ("+issues.Items.Count+")";
        if (data.rows==null) return;
        refs.Items.Clear();
        foreach (var turn in data.rows) {
            int position=0;
            foreach (var src in turn.sources) {
                position++;
                var status=src.status=="unchanged" ? "일치" : src.status=="changed" ? "변경됨" :
                    src.status=="missing" ? "파일 없음" : "확인 불가";
                var row=new ListViewItem(new[]{src.path,Chat.LinePrefix(src.path)+src.start+"~"+src.end,status,turn.prompt});
                row.Tag=new {action="preview",project_id=project,session=room,question=turn.id,position};
                refs.Items.Add(row);
            }
        }
        tabs.TabPages[2].Text="대화 출처 ("+refs.Items.Count+")";
        preview.Text=refs.Items.Count==0 ? "현재 대화방에 저장된 출처가 없습니다." : "출처를 선택하고 원문 보기 버튼을 누르세요.";
    }

    // --check에서 실제 표와 출처 목록 바인딩까지 확인한다.
    internal bool CheckView() {
        Display(new Reply {root="sample", entries=new[]{new IndexedFile {path="demo.py",chunks=2,vectors=1}},
            failures=new[]{"read"},excluded=new[]{"skip"},rows=new[]{new Turn {id=1,prompt="sample",
                sources=new[]{new Source {path="demo.py",start=1,end=2,status="unchanged"}}}}});
        return files.Items.Count==1 && issues.Items.Count==2 && refs.Items.Count==1 && tabs.TabCount==3;
    }

    async Task LoadReport(Reply report=null) {
        Busy(true);
        state.Text="프로젝트와 최근 100개 대화의 출처 확인 중…";
        try {
            var data=await Task.Run(()=>Chat.Call(new {action="overview",project_id=project,session=room}));
            if (IsDisposed) return;
            if (data.error!=null) throw new Exception(data.error);
            if (report!=null) {
                data.failures=report.failures;
                data.excluded=report.excluded;
                data.truncated=report.truncated;
            }
            Display(data);
            state.Text="대화방  "+room+"   ·   변경 파일 재색인으로 최신 변경과 읽기 실패를 확인하세요.";
        } catch (Exception ex) { if (!IsDisposed) state.Text=ex.Message; }
        finally { if (!IsDisposed) Busy(false); }
    }

    async Task Preview() {
        if (waiting || refs.SelectedItems.Count!=1) return;
        var request=refs.SelectedItems[0].Tag;
        Busy(true);
        preview.Text="파일 확인 중…";
        try {
            var result=await Task.Run(()=>Chat.Call(request));
            if (!IsDisposed) preview.Text=(result.error ?? result.content).Replace("\n","\r\n");
        } catch (Exception ex) { if (!IsDisposed) preview.Text=ex.Message; }
        finally { if (!IsDisposed) Busy(false); }
    }

    // 기존 브리지의 작업별 취소와 진행 이벤트를 관리 창에서도 재사용한다.
    async Task ProcessIndex(bool build) {
        if (waiting) return;
        worker=new Worker();
        Busy(true);
        string result="작업 중지";
        Reply report=null;
        state.Text=build ? "벡터 준비 중…" : "폴더 검사 중…";
        try {
            await worker.Run(new {action=build ? "vectors" : "reindex", project_id=project}, item=>{
                if (item.type=="INDEX_PROGRESS") {
                    progress.Style=ProgressBarStyle.Blocks;
                    progress.Maximum=Math.Max(1,item.total);
                    progress.Value=item.done;
                    state.Text=(build ? "벡터 생성 " : "파일 검사 ")+item.done+" / "+item.total;
                } else if (item.type=="COMPLETED") {
                    if (build) result="벡터 "+item.done+"개 갱신 완료";
                    else {
                        report=item.report;
                        result="파일 갱신 "+item.report.updated+"개 · 삭제 "+item.report.removed+"개 · 실패·제외 "+(item.report.failures.Length+item.report.document_skips.Length)+"개";
                        if (item.report.failures.Length>0 || item.report.document_skips.Length>0 || item.report.truncated) tabs.SelectedIndex=1;
                    }
                } else if (item.type=="ERROR") result=item.message;
            });
        } catch (Exception ex) { if (!worker.Forced) result=ex.Message; }
        finally {
            worker=null;
            Changed=true;
            Busy(false);
        }
        await LoadReport(report);
        if (!IsDisposed) {
            state.Text=result;
            if (report!=null) progress.Value=progress.Maximum;
        }
    }
}
