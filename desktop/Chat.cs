using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// 로컬 엔진과 주고받는 대화 데이터
public class Turn { public long id; public string prompt, answer; public Source[] sources; }

// 채팅 창에서 선택할 수 있는 프로젝트. id가 0이면 일반 대화다.
public class Project {
    public int id, files;
    public string name;

    // 선택 목록에 이름과 색인된 파일 수를 표시한다.
    public override string ToString() { return id==0 ? name : name+(files>0 ? " ("+files+"개 파일)" : " (색인 전)"); }
}

// 답변에 참고한 파일과 줄 범위
public class Source { public string path, method, status; public int start, end; }
public class IndexedFile { public string path; public int chunks, vectors; }
public class Reply {
    public string root, content;
    public IndexedFile[] entries;
    public string[] excluded, document_skips;
    public string error, model, answer;
    public string[] rooms;
    public Turn[] rows;
    public Project[] projects;
    public int project_id, files, updated, removed;
    public bool truncated;
    public string[] failures;
}

// Python 브리지가 한 줄씩 보내는 스트리밍 이벤트
public class Packet {
    public string type, request_id, content, finish_reason, code, message, model;
    public Source[] sources;
    public int done, total;
    public Reply report;
    public int? elapsed_ms, duration_ms, input_tokens, output_tokens, load_ms, prompt_eval_ms, generation_ms;
    public double? tokens_per_second, prompt_tokens_per_second;
}

// 요청 하나를 담당하는 Python 자식 프로세스의 통신, 중지와 정리를 관리한다.
class Worker {
    readonly object gate=new object();
    readonly TaskCompletionSource<bool> ended=new TaskCompletionSource<bool>();
    Process process;
    string requestId;
    bool cancelled, finished, forced;

    // 자식 프로세스 정리까지 끝났는지 알려준다.
    public Task Ended { get { return ended.Task; } }

    // 정상 중지에 응답하지 않아 강제로 종료했는지 알려준다.
    public bool Forced { get { return forced; } }

    // 첫 요청을 보내고 종료 이벤트까지 호출한 스레드에서 순서대로 전달한다.
    public async Task Run(object request, Action<Packet> receive) {
        try {
            await Task.Run(()=>Start(request));
            var json=new JavaScriptSerializer { MaxJsonLength=32000000 };
            string line;
            while ((line=await process.StandardOutput.ReadLineAsync())!=null) {
                var item=json.Deserialize<Packet>(line);
                if (item==null || item.type==null) throw new InvalidDataException();
                bool last=item.type=="COMPLETED" || item.type=="CANCELLED" || item.type=="ERROR"
                    || item.type=="PRELOAD_READY" || item.type=="PRELOAD_SKIPPED";
                lock (gate) {
                    if (item.type=="START") requestId=item.request_id;
                    if (last) finished=true;
                }
                receive(item);
                if (last) return;
            }
            throw new EndOfStreamException();
        } finally {
            var cleanup=Task.Run((Action)Release);
        }
    }

    // 표준 입력은 중지 요청을 위해 열어 두고 오류 출력은 저장하지 않고 비운다.
    void Start(object request) {
        lock (gate) {
            process=Process.Start(Chat.Python("desktop_bridge.py --stream"));
            var drain=process.StandardError.BaseStream.CopyToAsync(Stream.Null);
            Write(request);
            if (cancelled) Write(new { action="cancel" });
        }
    }

    // UTF-8 JSON 한 줄을 즉시 전송한다.
    void Write(object value) {
        var bytes=Encoding.UTF8.GetBytes(new JavaScriptSerializer { MaxJsonLength=32000000 }.Serialize(value)+"\n");
        process.StandardInput.BaseStream.Write(bytes,0,bytes.Length);
        process.StandardInput.BaseStream.Flush();
    }

    // 중지를 먼저 요청하고 제한 시간 안에 끝나지 않은 해당 자식만 강제 종료한다.
    public async Task Cancel(int timeout) {
        await Task.Run(()=>{
            lock (gate) {
                if (cancelled || finished) return;
                cancelled=true;
                if (process==null) return;
                try { Write(requestId==null ? (object)new { action="cancel" } : new { action="cancel", request_id=requestId }); }
                catch (Exception) { /* 이미 종료된 자식은 Run에서 처리한다. */ }
            }
        });
        await Task.WhenAny(Ended,Task.Delay(timeout));
        lock (gate) if (!finished) Kill();
    }

    // 표준 입력을 닫아 부모가 종료됨을 알린다.
    public void Disconnect() {
        lock (gate) {
            cancelled=true;
            try { if (process!=null) process.StandardInput.Close(); } catch (Exception) { }
        }
    }

    // 이 요청이 소유한 프로세스만 종료한다.
    void Kill() {
        try { if (process!=null && !process.HasExited) { forced=true; process.Kill(); } } catch (Exception) { }
    }

    // 파이프와 프로세스를 닫고 대기 중인 창에 알린다.
    void Release() {
        try {
            lock (gate) finished=true;
            Disconnect();
            if (process!=null) {
                try { if (!process.WaitForExit(5000)) process.Kill(); } catch (Exception) { }
                process.Dispose();
            }
        } finally { ended.TrySetResult(true); }
    }
}

// 읽던 위치와 선택 영역을 유지하면서 끝에 내용을 덧붙이는 대화 화면
class Transcript : RichTextBox {
    [StructLayout(LayoutKind.Sequential)]
    struct ScrollInfo { public int size, mask, min, max, page, pos, track; }
    [DllImport("user32.dll")] static extern bool GetScrollInfo(IntPtr window, int bar, ref ScrollInfo info);
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, int message, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, int message, IntPtr w, ref Point l);

    // 창 메시지를 정수 인자로 전송한다.
    int Send(int message, int w, int l) { return SendMessage(Handle,message,(IntPtr)w,(IntPtr)l).ToInt32(); }

    // 사용자가 대화의 마지막 부분을 보고 있는지 확인한다.
    bool AtEnd() {
        var info=new ScrollInfo { size=Marshal.SizeOf(typeof(ScrollInfo)), mask=7 };
        return !GetScrollInfo(Handle,1,ref info) || info.pos+info.page>=info.max-40;
    }

    // 끝을 보고 있을 때만 새 내용을 따라 이동한다.
    public void Write(string text, Color color, bool follow) {
        bool end=follow || AtEnd();
        int start=SelectionStart, length=SelectionLength, top=Send(0xCE,0,0);
        var position=new Point();
        SendMessage(Handle,0x4DD,IntPtr.Zero,ref position);
        Send(0x0B,0,0);
        Send(0x43F,1,0);
        try {
            Select(TextLength,0);
            SelectionColor=color;
            SelectedText=text;
            Select(length>0 ? start : TextLength,length);
        } finally {
            Send(0x43F,HideSelection ? 1 : 0,0);
            Send(0x0B,1,0);
            // 선택 변경과 화면 갱신이 끝난 뒤에 위치를 복원해야 밀리지 않는다.
            if (end) Send(0x115,7,0);
            else {
                SendMessage(Handle,0x4DE,IntPtr.Zero,ref position);
                int moved=top-Send(0xCE,0,0);
                if (moved!=0) Send(0xB6,0,moved);
            }
            Invalidate();
        }
    }
}

// 단일 사용자용 로컬 채팅 창
class Chat : Form {
    readonly ComboBox rooms = new ComboBox { Width=200, MaxLength=128, Text="default" };
    readonly Label status = new Label { AutoSize=true, ForeColor=Muted };
    readonly Label ready = new Label { AutoSize=true, ForeColor=Muted, Margin=new Padding(8,8,0,0) };
    readonly Transcript log = new Transcript { AccessibleName="대화 내용", ReadOnly=true, Dock=DockStyle.Fill, BorderStyle=BorderStyle.None,
        BackColor=Surface, DetectUrls=false, Font=new Font("Malgun Gothic",11) };
    readonly TextBox input = new TextBox { Multiline=true, Dock=DockStyle.Fill, ScrollBars=ScrollBars.Vertical, AccessibleName="질문 입력" };
    readonly Button send = new Button { Text="보내기", Dock=DockStyle.Fill };
    readonly FlowLayoutPanel bar = new FlowLayoutPanel { Dock=DockStyle.Fill, WrapContents=false };
    readonly Button open = new Button { Text="열기", Width=62, Height=31 };
    readonly Button fresh = new Button { Text="새 대화", Width=78, Height=31 };
    readonly Button copy = new Button { Text="답변 복사", Width=88, Height=31 };
    readonly Button logs = new Button { Text="로그 폴더", Width=88, Height=31 };
    readonly Button retry = new Button { Text="다시 준비", Width=88, Height=31, Visible=false };
    readonly ComboBox projects = new ComboBox { Width=230, DropDownStyle=ComboBoxStyle.DropDownList, AccessibleName="프로젝트" };
    readonly Button folder = new Button { Text="폴더 추가", Width=88, Height=31 };
    readonly Button manage = new Button { Text="프로젝트 관리", Width=116, Height=31, Enabled=false };
    readonly Button vectors = new Button { Text="벡터 갱신", Width=92, Height=31 };
    readonly Label indexed = new Label { AutoSize=true, ForeColor=Muted, Margin=new Padding(8,8,0,0) };
    readonly Timer clock = new Timer { Interval=200 };
    readonly Stopwatch watch = new Stopwatch();
    readonly StringBuilder answer = new StringBuilder();
    readonly TrackBar opacity = new TrackBar { Minimum=50, Maximum=100, Value=95, TickStyle=TickStyle.None,
        SmallChange=1, LargeChange=5, AutoSize=false, Size=new Size(130,24), Margin=new Padding(0,2,0,0), AccessibleName="창 불투명도" };
    readonly Label percent = new Label { AutoSize=true, ForeColor=Muted, Margin=new Padding(0,3,4,0) };
    // 연한 회색 화면의 배경, 버튼, 글자와 상태별 색상
    static readonly Color Back = Color.FromArgb(236,238,240), Surface = Color.FromArgb(250,250,251);
    static readonly Color Soft = Color.FromArgb(217,220,224), Accent = Color.FromArgb(92,101,112);
    static readonly Color Ink = Color.FromArgb(45,50,56), Muted = Color.FromArgb(92,99,107);
    static readonly Color Good = Color.FromArgb(39,116,72), Wait = Color.FromArgb(146,94,10), Bad = Color.FromArgb(176,48,48);
    int project;
    string current = "", phase = "";
    bool busy, preparing, closing;
    Worker active, warmup;

    // Python 실행이나 통신 실패를 민감한 내용 없이 기록하고 안내 문구를 만든다.
    static string Report(Exception ex) {
        string id=Guid.NewGuid().ToString("N").Substring(0,12);
        string code=ex is System.ComponentModel.Win32Exception ? "PYTHON_START" : "DESKTOP_BRIDGE";
        try {
            Directory.CreateDirectory(LogFolder);
            var now=DateTimeOffset.Now;
            string row=new JavaScriptSerializer().Serialize(new {
                time=now.ToString("o"), request_id=id, level="ERROR", code=code,
                @event="desktop.bridge", exception=ex.GetType().Name
            });
            File.AppendAllText(Path.Combine(LogFolder,"error-"+now.ToString("yyyy-MM-dd")+".log"),
                row+Environment.NewLine,new UTF8Encoding(false));
        } catch (Exception) { /* 로그 기록 실패 시에도 오류 안내는 유지한다. */ }
        return "Python 연결 실패. .venv와 desktop_bridge.py를 확인하세요.\n["+code+" / "+id+"]";
    }

    // 실행 파일 옆의 진단 로그 폴더 경로를 반환한다.
    static string LogFolder { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"logs"); } }

    // 단건 요청의 통신 실패를 추적 번호가 있는 오류로 바꾼다.
    internal static Reply Call(object request) {
        try { return InvokeEngine(request); }
        catch (Exception ex) { throw new Exception(Report(ex)); }
    }

    // 프로젝트 가상환경의 Python을 창 없이 실행하는 설정을 만든다.
    internal static ProcessStartInfo Python(string arguments) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        return new ProcessStartInfo(Path.Combine(root, @".venv\Scripts\python.exe"), "-X utf8 "+arguments) {
            WorkingDirectory=root, UseShellExecute=false, CreateNoWindow=true, StandardOutputEncoding=Encoding.UTF8,
            RedirectStandardInput=true, RedirectStandardOutput=true, RedirectStandardError=true
        };
    }

    // 질문을 명령줄에 노출하지 않고 UTF-8 표준 입력으로 전송한다.
    static Reply InvokeEngine(object request) {
        var json = new JavaScriptSerializer { MaxJsonLength=32000000 };
        using (var p=Process.Start(Python("desktop_bridge.py"))) {
            var errors=p.StandardError.ReadToEndAsync();
            var bytes=Encoding.UTF8.GetBytes(json.Serialize(request));
            p.StandardInput.BaseStream.Write(bytes,0,bytes.Length);
            p.StandardInput.Close();
            string output=p.StandardOutput.ReadToEnd();
            p.WaitForExit();
            errors.Wait();
            if (p.ExitCode!=0 || output.Length==0)
                throw new Exception("RA-Free 폴더의 .venv와 desktop_bridge.py를 확인하세요.");
            var data=json.Deserialize<Reply>(output);
            if (data==null) throw new InvalidDataException();
            return data;
        }
    }

    // 사용자와 모델의 답변을 구분해 표시한다.
    void Append(string who, string text) {
        log.Write(who+"\n",who=="나" ? Color.FromArgb(24,112,112) : Color.FromArgb(58,88,150),true);
        log.Write(text,Ink,true);
    }

    // 창을 멈추지 않고 Ollama와 모델을 준비하며 실패하면 재시도 버튼을 표시한다.
    async Task Prepare() {
        if (preparing || closing) return;
        preparing=true;
        retry.Visible=false;
        SetReady("Ollama 준비 중…",Wait);
        try {
            warmup=new Worker();
            await warmup.Run(new { action="preload" }, item=>{
                if (closing) return;
                if (item.type=="MODEL_LOADING") SetReady("모델 로딩 중…",Wait);
                else if (item.type=="PRELOAD_READY") SetReady("준비 완료",Good);
                else if (item.type=="PRELOAD_SKIPPED") SetReady("사전 로딩 생략",Muted);
                else if (item.type=="ERROR") PrepareFailed(item.message+"\n["+item.code+" / "+item.request_id+"]");
            });
        } catch (Exception ex) {
            if (!closing) PrepareFailed(Report(ex));
        } finally { preparing=false; }
    }

    // 모델 준비 상태를 상단에 표시한다.
    void SetReady(string text, Color color) { ready.Text=text; ready.ForeColor=color; }

    // 준비 오류의 코드와 추적 번호를 대화 화면에 남기고 재시도할 수 있게 한다.
    void PrepareFailed(string detail) {
        SetReady("준비 실패",Bad);
        retry.Visible=true;
        log.Write("[모델 준비 실패] "+detail+"\n\n",Bad,false);
    }

    // 생성 여부에 맞춰 입력 버튼과 대화방 조작 가능 여부를 바꾼다.
    void SetControls() {
        bool idle=!busy && active==null;
        rooms.Enabled=open.Enabled=fresh.Enabled=projects.Enabled=folder.Enabled=idle;
        manage.Enabled=vectors.Enabled=idle && project!=0;
        send.Enabled=!busy;
        send.Text=active==null ? "보내기" : "중지";
        send.BackColor=active==null ? Accent : Bad;
    }

    // 일반 대화는 프로젝트 ID 없이 전송한다.
    static object Key(int id) { return id==0 ? null : (object)id; }

    // 프로젝트 목록을 갱신하고 선택 변경 이벤트 없이 현재 프로젝트를 유지한다.
    void ShowProjects(Project[] items) {
        projects.BeginUpdate();
        projects.Items.Clear();
        projects.Items.Add(new Project { name="일반 대화 (파일 참고 안 함)" });
        foreach (var item in items) projects.Items.Add(item);
        projects.SelectedIndex=0;
        for (int i=1;i<projects.Items.Count;i++)
            if (((Project)projects.Items[i]).id==project) projects.SelectedIndex=i;
        projects.EndUpdate();
    }

    // 프로젝트 목록을 불러오며 실패해도 일반 대화는 계속 사용할 수 있게 한다.
    async Task LoadProjects() {
        try {
            var data=await Task.Run(()=>Call(new { action="projects" }));
            if (closing) return;
            if (data.error!=null) throw new Exception(data.error);
            ShowProjects(data.projects);
        } catch (Exception) { if (!closing) { ShowProjects(new Project[0]); indexed.Text="프로젝트 목록을 불러오지 못했습니다."; } }
    }

    // 선택한 프로젝트를 색인하고 해당 프로젝트의 대화방으로 전환한다.
    async Task SelectProject(int id, string path) {
        if (busy || active!=null || closing) return;
        if (id==project && path==null) return;
        if (id!=0 || path!=null) {
            busy=true;
            SetControls();
            indexed.ForeColor=Wait;
            indexed.Text="파일 색인 중…";
            try {
                var data=await Task.Run(()=>Call(path==null ? (object)new { action="index", project_id=id } : new { action="index", path }));
                if (closing) return;
                if (data.error!=null) throw new Exception(data.error);
                id=data.project_id;
                project=id;
                ShowProjects(data.projects);
                var warnings=new List<string>(data.failures ?? new string[0]);
                warnings.AddRange(data.document_skips ?? new string[0]);
                var failures=warnings.ToArray();
                indexed.ForeColor=data.files>0 && !data.truncated && failures.Length==0 ? Good : Wait;
                indexed.Text="색인 "+data.files+"개 · 갱신 "+data.updated+"개 · 삭제 "+data.removed+"개"
                    +(data.truncated ? " (한도 초과)" : "");
                if (failures.Length>0) {
                    int count=Math.Min(10, failures.Length);
                    MessageBox.Show(this, String.Join("\r\n", failures, 0, count)
                        +(count<failures.Length ? "\r\n외 "+(failures.Length-count)+"건" : ""),
                        "색인 실패 또는 제외 "+failures.Length+"건", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            } catch (Exception ex) {
                if (closing) return;
                indexed.ForeColor=Bad;
                indexed.Text="색인 실패";
                for (int i=0;i<projects.Items.Count;i++)
                    if (((Project)projects.Items[i]).id==project) projects.SelectedIndex=i;
                MessageBox.Show(this,ex.Message,"RA-Free");
                return;
            } finally {
                busy=false;
                if (!closing) SetControls();
            }
        } else {
            project=0;
            indexed.Text="";
        }
        rooms.Text="default";
        await Run(false);
    }

    // 프로젝트 폴더를 고르게 한 뒤 등록하고 색인한다.
    async Task AddFolder() {
        string path;
        using (var dialog=new FolderBrowserDialog { Description="AI가 참고할 프로젝트 폴더를 선택하세요. 파일은 이 PC에만 저장됩니다.", ShowNewFolderButton=false }) {
            if (dialog.ShowDialog(this)!=DialogResult.OK) return;
            path=dialog.SelectedPath;
        }
        await SelectProject(0,path);
    }

    // 채팅과 같은 중지 버튼을 사용하고 저장한 묶음의 진행률을 표시한다.
    async Task UpdateVectors() {
        if (busy || active!=null || closing || project==0) return;
        var worker=active=new Worker();
        SetControls();
        indexed.ForeColor=Wait;
        indexed.Text="벡터 준비 중…";
        try {
            await worker.Run(new { action="vectors", project_id=project }, item=>{
                if (closing) return;
                switch (item.type) {
                    case "INDEX_PROGRESS": indexed.Text="벡터 저장 "+item.done+" / "+item.total; break;
                    case "COMPLETED":
                        indexed.ForeColor=Good;
                        indexed.Text=item.done==0 ? "벡터 최신 상태" : "벡터 "+item.done+"개 갱신 완료";
                        break;
                    case "CANCELLED": indexed.Text="갱신 중지 · 다시 실행하면 이어서 처리"; break;
                    case "ERROR":
                        indexed.ForeColor=Bad;
                        indexed.Text="벡터 갱신 실패";
                        MessageBox.Show(this,item.message+"\n"+item.request_id,"벡터 갱신");
                        break;
                }
            });
        } catch (Exception ex) {
            if (!closing) indexed.Text=worker.Forced ? "갱신 중지" : "갱신 실패 "+Report(ex);
        } finally {
            active=null;
            if (!closing) SetControls();
        }
    }

    // 답변에 전달한 파일과 줄 번호를 번호순으로 표시한다.
    internal static string LinePrefix(string path) {
        switch (Path.GetExtension(path).ToLowerInvariant()) {
            case ".pdf": case ".docx": case ".hwp": case ".hwpx": return "추출문 ";
            default: return "";
        }
    }

    void ShowSources(Source[] sources) {
        var text=new StringBuilder("\n\n참고한 파일");
        if (sources==null) text.Append("   없음 (질문과 관련된 내용을 찾지 못했습니다)");
        else for (int i=0;i<sources.Length;i++) {
            string method=sources[i].method=="hybrid" ? "혼합" : sources[i].method=="vector" ? "의미" : "키워드";
            text.Append("\n  ["+(i+1)+"] "+sources[i].path+"   "+LinePrefix(sources[i].path)+sources[i].start+"~"+sources[i].end+"줄 · "+method);
            switch (sources[i].status) {
                case "changed": text.Append(" · 원문 변경 (답변 당시 줄 번호)"); break;
                case "missing": text.Append(" · 파일 없음"); break;
                case "unavailable": text.Append(" · 확인 불가"); break;
                case "unchanged": text.Append(" · 원문 일치"); break;
            }
        }
        log.Write(text.ToString(),Muted,false);
    }

    // 현재 단계와 화면 기준 경과 시간을 표시한다.
    void Tick() {
        status.Text=phase+"   "+(watch.ElapsedMilliseconds/1000.0).ToString("0.0")+"초"
            +(answer.Length>0 ? "   ·   "+answer.Length+"자" : "");
    }

    // 질문을 바로 표시하고 엔진이 보내는 답변 조각을 이어서 출력한다.
    async Task Send(string room, string question) {
        Append("나",question+"\n\n");
        Append("RA-Free","");
        input.Clear();
        answer.Clear();
        phase="요청 전달 중…";
        watch.Restart();
        clock.Start();
        var worker=active=new Worker();
        SetControls();
        Packet usage=null, last=null;
        int? first=null;
        long shown=0;
        string failure=null;
        Source[] sources=null;
        try {
            await worker.Run(new { action="stream", session=room, prompt=question, project_id=Key(project) }, item=>{
                if (closing) return;
                switch (item.type) {
                    case "START": phase="대화 구성 중…"; break;
                    case "CONTEXT_READY": sources=item.sources; phase="첫 응답 대기 중…"; break;
                    case "FIRST_TOKEN":
                        phase="답변 수신 중…";
                        first=item.elapsed_ms;
                        shown=watch.ElapsedMilliseconds;
                        if (!preparing) { retry.Visible=false; SetReady("준비 완료",Good); }
                        break;
                    case "DELTA":
                        answer.Append(item.content);
                        log.Write(item.content,Ink,false);
                        break;
                    case "USAGE": usage=item; phase="저장 중…"; break;
                    default: last=item; break;
                }
            });
            if (last!=null && last.type=="ERROR") failure=last.message+"\n["+last.code+" / "+last.request_id+"]";
        } catch (Exception ex) {
            if (!worker.Forced) failure=Report(ex);
        }
        clock.Stop();
        active=null;
        if (closing) return;
        SetControls();
        string gap=answer.Length>0 ? "\n" : "";
        string total=(watch.ElapsedMilliseconds/1000.0).ToString("0.0")+"초";
        if (failure==null && last!=null && last.type=="COMPLETED") {
            if (last.finish_reason=="length")
                log.Write("\n[출력 한도에 도달해 답변이 잘렸을 수 있습니다.]",Wait,false);
            if (project!=0) ShowSources(sources);
            log.Write("\n\n",Ink,false);
            if (!rooms.Items.Contains(room)) rooms.Items.Insert(0,room);
            usage=usage ?? new Packet();
            status.Text="저장 완료   ·   "+Show(usage.output_tokens,"토큰")+"   ·   "+Show(usage.tokens_per_second," tok/s")
                +"   ·   로딩 "+Show(usage.load_ms,"ms")+"   ·   첫 응답 "+Show(first,"ms")
                +" (화면 "+(shown/1000.0).ToString("0.0")+"초)   ·   전체 "+total;
            return;
        }
        if (input.TextLength==0) { input.Text=question; input.SelectionStart=input.TextLength; }
        if (failure!=null) {
            log.Write(gap+"[오류] "+failure+"\n\n",Bad,false);
            status.Text="처리 실패   ·   "+total;
        } else {
            log.Write(gap+(worker.Forced ? "[응답이 없어 강제로 중단됨]" : "[사용자가 중단함]")
                +" 이 답변은 다음 대화에 포함되지 않습니다.\n\n",Wait,false);
            status.Text="중단됨   ·   "+total;
        }
    }

    // 엔진이 제공하지 않은 통계는 줄표로 표시한다.
    static string Show(object value, string unit) { return value==null ? "—" : value+unit; }

    // 진행 중인 답변에 중지를 요청하고 종료 이벤트를 기다린다.
    async Task Stop() {
        var worker=active;
        if (worker==null) return;
        send.Enabled=false;
        phase="중지하는 중…";
        await worker.Cancel(10000);
    }

    // 마지막 답변을 Windows 줄바꿈으로 복사한다.
    void CopyAnswer() {
        if (answer.Length==0) { status.Text="복사할 답변이 없습니다."; return; }
        try {
            Clipboard.SetText(answer.ToString().Replace("\r\n","\n").Replace("\n",Environment.NewLine));
            status.Text="마지막 답변을 복사했습니다.";
        } catch (ExternalException) { status.Text="클립보드를 사용할 수 없습니다. 다시 시도하세요."; }
    }

    // 진단 로그 폴더를 파일 탐색기로 연다.
    void OpenLogs() {
        try {
            Directory.CreateDirectory(LogFolder);
            Process.Start("explorer.exe","\""+LogFolder+"\"");
        } catch (Exception) { status.Text="로그 폴더를 열 수 없습니다."; }
    }

    // 창을 닫으면 자신의 자식 프로세스만 정리하고 저장 중인 답변은 잠시 기다린다.
    protected override async void OnFormClosing(FormClosingEventArgs e) {
        base.OnFormClosing(e);
        if (e.Cancel || closing) return;
        closing=true;
        clock.Stop();
        SaveOpacity();
        if (warmup!=null) warmup.Disconnect();
        var worker=active;
        if (worker==null) return;
        if (e.CloseReason!=CloseReason.UserClosing) { worker.Disconnect(); return; }
        e.Cancel=true;
        Hide();
        await worker.Cancel(5000);
        await Task.WhenAny(worker.Ended,Task.Delay(5000));
        Application.Exit();
    }

    // 대화방 변경과 답변 생성을 창을 멈추지 않고 실행한다.
    async Task Run(bool sending) {
        if (busy || active!=null || closing) return;
        var room=rooms.Text.Trim();
        var question=input.Text.Trim();
        if (room.Length==0 || (sending && question.Length==0)) return;
        busy=true;
        SetControls();
        input.Enabled=false;
        bool loaded=false;
        try {
            if (current!=room || !sending) {
                status.Text="불러오는 중…";
                var data=await Task.Run(()=>Call(new { action="load", session=room, project_id=Key(project) }));
                if (closing) return;
                if (data.error!=null) throw new Exception(data.error);
                current=room;
                rooms.Items.Clear();
                rooms.Items.AddRange(data.rooms);
                rooms.Text=room;
                log.Clear();
                answer.Clear();
                foreach (var row in data.rows) {
                    Append("나",row.prompt+"\n\n");
                    Append("RA-Free",row.answer);
                    if (row.sources!=null && row.sources.Length>0) ShowSources(row.sources);
                    log.Write("\n\n",Muted,false);
                }
                if (data.rows.Length>0) answer.Append(data.rows[data.rows.Length-1].answer);
                status.Text=data.model;
            }
            loaded=true;
        } catch (Exception e) {
            if (closing) return;
            status.Text="처리 실패";
            MessageBox.Show(this,e.Message,"RA-Free");
        } finally {
            busy=false;
            if (!closing) {
                input.Enabled=true;
                SetControls();
                input.Focus();
            }
        }
        if (loaded && sending) await Send(room,question);
    }

    // 창 표시 설정은 대화 DB와 분리된 파일에 저장한다.
    static string OpacityFile { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory,@"data\desktop-opacity.txt"); } }

    // 저장된 불투명도를 50~100% 범위에서 읽고 없거나 잘못되면 95%를 사용한다.
    static int LoadOpacity() {
        int value;
        try { if (int.TryParse(File.ReadAllText(OpacityFile),out value)) return Math.Max(50,Math.Min(100,value)); }
        catch (Exception) { }
        return 95;
    }

    // 조절한 불투명도를 창 전체에 바로 적용한다.
    void ApplyOpacity() {
        Opacity=opacity.Value/100.0;
        percent.Text=opacity.Value+"%";
    }

    // 불투명도가 바뀐 경우에만 다음 실행을 위해 저장한다.
    void SaveOpacity() {
        try { if (LoadOpacity()!=opacity.Value) File.WriteAllText(OpacityFile,opacity.Value.ToString()); }
        catch (Exception) { /* 저장하지 못해도 창은 정상 종료한다. */ }
    }

    // 대화방 목록, 메시지, 입력창과 단축키를 구성한다.
    Chat() {
        Text="RA-Free   |   로컬 AI";
        StartPosition=FormStartPosition.CenterScreen;
        Font=new Font("Malgun Gothic",10);
        Size=new Size(950,740);
        MinimumSize=new Size(900,500);
        BackColor=Back;
        Padding=new Padding(18);
        var layout=new TableLayoutPanel { Dock=DockStyle.Fill,ColumnCount=2,RowCount=6 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,108));
        foreach (int h in new[]{40,44,0,30,28,84})
            layout.RowStyles.Add(h==0 ? new RowStyle(SizeType.Percent,100) : new RowStyle(SizeType.Absolute,h));
        bar.Controls.AddRange(new Control[]{new Label {Text="RA-Free", ForeColor=Ink,
            AutoSize=true,Margin=new Padding(0,7,12,0)},rooms,open,fresh,copy,logs,ready,retry});
        layout.Controls.Add(bar,0,0); layout.SetColumnSpan(bar,2);
        var files=new FlowLayoutPanel { Dock=DockStyle.Fill,WrapContents=false,Margin=bar.Margin };
        files.Controls.AddRange(new Control[]{new Label {Text="프로젝트",ForeColor=Ink,AutoSize=true,
            Margin=new Padding(0,7,8,0)},projects,folder,manage,vectors,indexed});
        layout.Controls.Add(files,0,1); layout.SetColumnSpan(files,2);
        layout.Controls.Add(log,0,2); layout.SetColumnSpan(log,2);
        var hint=new Label { Text="Enter 전송   ·   Shift + Enter 줄바꿈   ·   최근 100회 표시",ForeColor=Muted,AutoSize=true,Margin=new Padding(0,3,0,0) };
        status.Margin=new Padding(0,7,0,0);
        layout.Controls.Add(status,0,3); layout.SetColumnSpan(status,2);
        var foot=new TableLayoutPanel { Dock=DockStyle.Fill,ColumnCount=4,RowCount=1,Margin=new Padding(0) };
        foreach (int w in new[]{100,0,0,0}) foot.ColumnStyles.Add(w>0 ? new ColumnStyle(SizeType.Percent,w) : new ColumnStyle(SizeType.AutoSize));
        foot.Controls.Add(hint,0,0);
        foot.Controls.Add(new Label { Text="불투명도",ForeColor=Muted,AutoSize=true,Margin=new Padding(0,3,0,0) },1,0);
        foot.Controls.Add(opacity,2,0); foot.Controls.Add(percent,3,0);
        layout.Controls.Add(foot,0,4); layout.SetColumnSpan(foot,2);
        input.BackColor=Surface; input.ForeColor=Ink;
        opacity.Value=LoadOpacity();
        ApplyOpacity();
        opacity.ValueChanged+=(s,e)=>ApplyOpacity();
        layout.Controls.Add(input,0,5); layout.Controls.Add(send,1,5);
        Controls.Add(layout);
        foreach (var b in new[]{open,fresh,copy,logs,retry,folder,manage,vectors,send}) {
            b.FlatStyle=FlatStyle.Flat; b.FlatAppearance.BorderSize=0;
            b.ForeColor=b==send ? Color.White : Ink; b.BackColor=b==send ? Accent : Soft;
        }
        ShowProjects(new Project[0]);
        Shown+=async (s,e)=>{await Run(false);await LoadProjects();await Prepare();};
        projects.SelectionChangeCommitted+=async (s,e)=>await SelectProject(((Project)projects.SelectedItem).id,null);
        manage.Click+=async (s,e)=>{
            if (busy || active!=null || project==0) return;
            var selected=(Project)projects.SelectedItem;
            using (var dialog=new ProjectManager(project,selected.name,current)) {
                dialog.ShowDialog(this);
                if (dialog.Changed && !closing) {
                    indexed.Text="색인 정보 갱신 완료";
                    await LoadProjects();
                }
            }
        };
        vectors.Click+=async (s,e)=>await UpdateVectors();
        folder.Click+=async (s,e)=>await AddFolder();
        retry.Click+=async (s,e)=>await Prepare();
        copy.Click+=(s,e)=>CopyAnswer();
        logs.Click+=(s,e)=>OpenLogs();
        clock.Tick+=(s,e)=>Tick();
        open.Click+=async (s,e)=>await Run(false);
        fresh.Click+=(s,e)=>{rooms.Text="대화 "+DateTime.Now.ToString("yyMMdd HHmmssfff");log.Clear();answer.Clear();current="";status.Text="";input.Focus();};
        rooms.SelectionChangeCommitted+=async (s,e)=>await Run(false);
        send.Click+=async (s,e)=>{if(active!=null)await Stop();else await Run(true);};
        input.KeyDown+=async (s,e)=>{if(e.KeyCode==Keys.Enter && !e.Shift){e.SuppressKeyPress=true;await Run(true);}};
    }

    // 진단 모드에서는 창 구성과 DB 조회만 검증한다.
    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length==1 && args[0]=="--check") {
            try {
                using (var form=new Chat()) using (var manager=new ProjectManager(1,"check","default")) {
                    var data=Call(new { action="load", session="default" });
                    return data.error==null && data.rows!=null && form.Controls.Count>0 && manager.CheckView() ? 0 : 1;
                }
            } catch { return 2; }
        }
        Application.Run(new Chat());
        return 0;
    }
}
