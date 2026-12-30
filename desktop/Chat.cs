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
public class Turn { public long id; public string prompt, answer, model; public Source[] sources; }

// 채팅 창에서 선택할 수 있는 프로젝트. id가 0이면 일반 대화다.
public class Project {
    public int id, files;
    public string name;

    // 선택 목록에 이름과 색인된 파일 수를 표시한다.
    public override string ToString() { return id==0 ? name : name+(files>0 ? " ("+files+"개 파일)" : " (색인 전)"); }
}

// 답변에 참고한 파일과 줄 범위
public class Source { public string path, method, status; public int start, end; }
// Ollama에 설치된 모델과 선택 가능 여부
public class ModelInfo { public string name, parameters, reason; public long? size; public bool selectable, selected, coder; }
// 현재 모델의 토큰 한도와 메모리 배치
public class Limits { public string model; public int context, output; public int? max_context, gpu; public double scale; public bool measured; }
// API 키가 설정된 외부 모델과 전송 전 예상 비용, 누적 비용
public class External { public string provider, model; }
public class Estimate { public string model, content, notice, approval; public int history, input_tokens, output_limit; public double? max_cost; public Budget budget; }
// 외부 AI 월 예산과 이미 잡힌 금액
public class Budget { public double limit, committed; }
// 외부 모델 하나의 오늘과 이번 달 사용량
public class ModelSpending { public string model; public int today_requests, month_requests, unknown; public double today_cost, month_cost; public long month_input, month_output; }
public class Spending { public int today_requests, month_requests, requests, unknown, month_unknown, rejected, pending; public double today_cost, month_cost, cost, committed; public double? budget, remaining; public string checked_on; public ModelSpending[] models; }
// 모델이 사용할 수 있는 도구와 권한
public class ToolInfo { public string name, label, description, permission; public bool enabled; }
public class ToolList { public bool enabled; public ToolInfo[] tools; }
public class IndexedFile { public string path; public int chunks, vectors; }
public class Reply {
    public string root, content;
    public IndexedFile[] entries;
    public string[] excluded, document_skips;
    public string error, model, answer;
    public string[] rooms;
    public Turn[] rows;
    public Project[] projects;
    public ModelInfo[] models;
    public bool available;
    public Limits limits;
    public string provider;
    public External[] externals;
    public Estimate estimate;
    public Spending cost;
    public ToolList tools;
    public string message;
    public bool unchanged;
    public string target, encoding, approval, diff;
    public int project_id, files, updated, removed;
    public bool truncated;
    public string[] failures;
}

// Python 브리지가 한 줄씩 보내는 스트리밍 이벤트
public class Packet {
    public Estimate estimate;
    public string type, request_id, content, finish_reason, code, message, model, name, label, status, detail, diff;
    public Source[] sources;
    public long preview_id;
    public string proposal, approval, state, target, encoding;
    public long exit_code;
    public int done, total;
    public int? gpu;
    public double? cost;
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

    // 승인 응답은 검토 내용을 표시한 동일한 작업 프로세스에만 보낸다.
    public void Respond(string nonce, bool accepted) {
        lock (gate) {
            if (!cancelled && !finished)
                Write(new { action="approve_command", approval=nonce, approved=accepted });
        }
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
    readonly ComboBox models = new ComboBox { Width=200, DropDownStyle=ComboBoxStyle.DropDownList, Enabled=false,
        Margin=new Padding(0,0,10,0), AccessibleName="모델" };
    readonly Label indexed = new Label { AutoSize=true, ForeColor=Muted, Margin=new Padding(8,8,0,0) };
    readonly Timer clock = new Timer { Interval=200 };
    readonly Stopwatch watch = new Stopwatch();
    readonly StringBuilder answer = new StringBuilder();
    readonly TrackBar opacity = new TrackBar { Minimum=50, Maximum=100, Value=95, TickStyle=TickStyle.None,
        SmallChange=1, LargeChange=5, AutoSize=false, Size=new Size(130,24), Margin=new Padding(0,4,0,0), AccessibleName="창 불투명도" };
    readonly Label percent = new Label { AutoSize=true, ForeColor=Muted, Margin=new Padding(0,5,4,0) };
    // 연한 회색 화면의 배경, 버튼, 글자와 상태별 색상
    static readonly Color Back = Color.FromArgb(236,238,240), Surface = Color.FromArgb(250,250,251);
    static readonly Color Soft = Color.FromArgb(217,220,224), Accent = Color.FromArgb(92,101,112);
    static readonly Color Ink = Color.FromArgb(45,50,56), Muted = Color.FromArgb(92,99,107);
    static readonly Color Good = Color.FromArgb(39,116,72), Wait = Color.FromArgb(146,94,10), Bad = Color.FromArgb(176,48,48);
    int project;
    string current = "", phase = "", model = "", provider = "ollama";
    const string Outside = " (외부)";
    bool busy, preparing, again, closing;
    Worker active, warmup;
    readonly HashSet<string> suggested = new HashSet<string>();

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
        if (closing) return;
        if (preparing) { again=true; return; }
        preparing=true;
        try {
            // 준비 중에 모델이 바뀌었으면 새 모델을 한 번 더 준비한다.
            do { again=false; await PrepareOnce(); } while (again && !closing);
        } finally { preparing=false; }
    }

    // 현재 선택한 모델의 준비를 요청하고 결과를 표시한다.
    async Task PrepareOnce() {
        if (provider!="ollama") return;
        retry.Visible=false;
        SetReady("Ollama 준비 중…",Wait);
        try {
            warmup=new Worker();
            await warmup.Run(new { action="preload" }, item=>{
                if (closing || provider!="ollama") return;
                if (item.type=="MODEL_LOADING") SetReady("모델 로딩 중…",Wait);
                else if (item.type=="PRELOAD_READY") SetReady("준비 완료"+(item.gpu==null ? "" : " · GPU "+item.gpu+"%"),Good);
                else if (item.type=="PRELOAD_SKIPPED") SetReady("사전 로딩 생략",Muted);
                else if (item.type=="ERROR") PrepareFailed(item.message+"\n["+item.code+" / "+item.request_id+"]");
            });
        } catch (Exception ex) {
            if (!closing && provider=="ollama") PrepareFailed(Report(ex));
        }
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
        models.Enabled=idle && models.Items.Count>0;
        send.Enabled=!busy;
        send.Text=active==null ? "보내기" : "중지";
        send.BackColor=active==null ? Accent : Bad;
    }

    // 현재 모델을 목록에 표시하고 설치 목록에 없으면 임시 항목으로 보여준다.
    void SetModel(string name, string row) {
        model=name ?? "";
        row=row ?? (provider=="ollama" ? model : model+Outside);
        if (row.Length==0) { models.SelectedIndex=-1; return; }
        if (!models.Items.Contains(row)) models.Items.Insert(0,row);
        models.SelectedItem=row;
    }

    // 선택할 수 있는 모델만 목록에 넣는다. 사용할 수 없는 현재 모델도 확인할 수 있게 표시한다.
    void ShowModels(Reply data) {
        string row=null;
        provider=data.provider ?? "ollama";
        models.BeginUpdate();
        // 외부 모델을 고를 때는 Ollama를 조회하지 않으므로 기존 목록을 유지한다.
        if (data.models!=null) {
            models.Items.Clear();
            foreach (var item in data.models) {
                if (item.selectable) models.Items.Add(item.name);
                if (item.selected) row=item.name;
            }
            foreach (var item in data.externals) models.Items.Add(item.model+Outside);
        }
        SetModel(data.model,row);
        models.EndUpdate();
        SetControls();
    }

    // 시작할 때 설치 목록을 조용히 불러온다. 그사이 모델이 바뀌었거나 외부 모델을 쓰고 있으면 결과를 버린다.
    async Task LoadModels() {
        string before=model;
        try {
            var data=await Task.Run(()=>Call(new { action="models" }));
            if (!closing && !busy && provider=="ollama" && model==before && data.error==null) ShowModels(data);
        } catch (Exception) { /* 준비 실패 안내가 이미 표시되며 /model로 다시 조회할 수 있다. */ }
    }

    // 모델을 조회하거나 변경하고 바뀐 경우에만 새 모델을 준비한다.
    async Task ChangeModel(object request, bool list) {
        if (busy || active!=null || closing) return;
        busy=true;
        SetControls();
        status.Text="모델 확인 중…";
        string before=model, was=provider, shown=(string)models.SelectedItem;
        bool changed=false;
        try {
            var data=await Task.Run(()=>Call(request));
            if (closing) return;
            if (data.error!=null) throw new Exception(data.error);
            // 목록 조회는 사용 중인 외부 모델을 바꾸지 않는다.
            if (list && was!="ollama") { log.Write(ModelList(data)+"현재 외부 모델 "+before+" 사용 중\n\n",Muted,true); status.Text=before; return; }
            ShowModels(data);
            changed=model!=before || provider!=was;
            if (list) log.Write(ModelList(data),Muted,true);
            if (changed && provider==was) log.Write("[모델 변경] "+(before.Length==0 ? "없음" : before)+" → "+(model.Length==0 ? "없음" : model)
                +"   같은 대화를 이어서 사용합니다.\n\n",Good,true);
            else if (!list && !changed) log.Write("[모델] 이미 "+model+" 모델을 사용 중입니다.\n\n",Muted,true);
            if (!data.available) log.Write("[안내] 현재 모델을 사용할 수 없습니다. /model로 설치된 모델을 선택하세요.\n\n",Wait,true);
            status.Text=model;
        } catch (Exception ex) {
            if (closing) return;
            SetModel(before,shown);
            log.Write("[모델 변경 실패] "+ex.Message+"\n\n",Bad,true);
            status.Text="모델 변경 실패";
        } finally {
            busy=false;
            if (!closing) { SetControls(); input.Focus(); }
        }
        if (!changed) return;
        if (provider!=was) {
            // 로컬과 외부 대화방은 분리되어 있으므로 해당 대화 이력으로 바꾼다.
            await Run(false);
            if (closing) return;
            if (provider!="ollama") {
                SetReady("외부 AI 사용 중",Wait);
                retry.Visible=false;
                log.Write("[외부 AI] "+model+" 모델을 사용합니다. 질문마다 전송 내용과 예상 비용을 확인한 뒤 보냅니다.\n로컬 AI와 나눈 대화와 프로젝트 파일은 보내지 않습니다. 돌아가기: /model reset\n\n",Wait,true);
                return;
            }
            log.Write("[로컬 AI] "+model+" 모델로 돌아왔습니다. 외부 AI와 나눈 대화는 이어지지 않습니다.\n\n",Good,true);
        }
        await Prepare();
    }

    // 전송 전에 내용과 비용을 보여주고 승인하면 확인 번호를 반환한다. 취소하면 null이다.
    async Task<string> Confirm(string room, string question) {
        busy=true;
        SetControls();
        status.Text="전송 내용 확인 중…";
        try {
            var data=await Task.Run(()=>Call(new { action="estimate", provider, session=room, prompt=question, project_id=Key(project) }));
            if (closing) return null;
            if (data.error!=null) throw new Exception(data.error);
            using (var dialog=new ExternalConfirm(data.estimate))
                if (dialog.ShowDialog(this)==DialogResult.OK) return data.estimate.approval;
            status.Text="보내지 않았습니다.";
        } catch (Exception ex) {
            if (closing) return null;
            log.Write("[전송 준비 실패] "+ex.Message+"\n\n",Bad,true);
            status.Text="보내지 않았습니다.";
        } finally {
            busy=false;
            if (!closing) { SetControls(); input.Focus(); }
        }
        return null;
    }

    // 변경할 내용은 앱을 종료하거나 적용하면 버린다. 모델의 답변 문자열은 명령으로 해석하지 않는다.
    readonly Dictionary<long,string> proposals=new Dictionary<long,string>();
    bool savingEdit;

    async Task ApplyPreview(string value, bool restore=false) {
        long id=0;
        string proposal=null;
        bool list=restore && value=="";
        bool verify=false;
        if (project==0 || (!list && (!long.TryParse(value,out id) || id<1)) || (!restore && !proposals.TryGetValue(id,out proposal))) {
            if (restore) { log.Write("프로젝트를 선택하고 /undo 또는 /undo 번호를 입력하세요.\n\n",Wait,true); return; }
            log.Write("프로젝트를 선택하고 현재 실행 중 만든 변경안 번호를 입력하세요. 예) /apply 23\n\n",Wait,true);
            return;
        }
        int selected=project;
        busy=true;
        SetControls();
        status.Text="변경안과 원본 확인 중…";
        try {
            if (list) {
                var history=await Task.Run(()=>Call(new { action="recent_edits", project_id=selected }));
                if (closing || project!=selected) return;
                if (history.error!=null) throw new Exception(history.error);
                log.Write("[복원 후보 · 최근 30건]  /undo 번호로 검토\n"+history.message+"\n\n",Muted,true);
                return;
            }
            var review=await Task.Run(()=>Call(new { action=restore ? "review_restore" : "review_edit", project_id=selected, preview_id=id, proposal }));
            if (closing || selected!=project) return;
            if (review.error!=null) throw new Exception(review.error);
            if (String.IsNullOrEmpty(review.approval) || String.IsNullOrEmpty(review.diff) || String.IsNullOrEmpty(review.target))
                throw new Exception("변경안을 확인할 수 없습니다.");
            using (var dialog=new EditConfirm(id,review,restore)) {
                if (dialog.ShowDialog(this)!=DialogResult.OK) {
                    log.Write("[취소] 파일을 변경하지 않았습니다.\n\n",Muted,true);
                    return;
                }
                verify=dialog.VerifyAfter;
            }
            if (closing || selected!=project) return;
            savingEdit=true;
            status.Text=restore ? "백업 검증 및 복원, 재색인 중…" : "원본 재검사 및 저장, 재색인 중…";
            var result=await Task.Run(()=>Call(new { action=restore ? "apply_restore" : "apply_edit", project_id=selected, preview_id=id,
                                                    proposal, approval=review.approval, approved=true }));
            if (result.error!=null) throw new Exception(result.error);
            proposals.Remove(id);
            log.Write("[변경안 #"+id+"] "+result.message+(restore ? "" : "\n복원 검토  /undo "+id)+"\n\n",Good,true);
        } catch (Exception ex) {
            verify=false;
            if (!closing) log.Write("[변경안 확인 필요] "+ex.Message+"\n\n",Bad,true);
        } finally {
            savingEdit=busy=false;
            if (!closing) { status.Text="대기 중"; SetControls(); input.Focus(); }
        }
        if (verify && !closing && project==selected) await VerifyProject("test");
    }

    // 미리보기 번호만 전달한다. 기준 해시와 실제 경로는 DB에서 확인한다.
    async Task CheckPreview(string value) {
        long id;
        if (project==0 || !long.TryParse(value,out id) || id<=0) {
            log.Write("프로젝트를 선택하고 /check 변경안번호 를 입력하세요.\n\n",Wait,true);
            return;
        }
        int selected=project;
        try {
            var data=await Task.Run(()=>Call(new { action="check_preview", project_id=selected, preview_id=id }));
            if (closing || project!=selected) return;
            if (data.error!=null) throw new Exception(data.error);
            log.Write("[변경안 #"+id+(data.unchanged ? " 일치] " : " 검증 실패] ")+data.message+"\n\n",data.unchanged ? Good : Bad,true);
        } catch (Exception ex) { if (!closing) log.Write("[원본 검사 실패] "+ex.Message+"\n\n",Bad,true); }
    }

    // 도구 목록을 표시하거나 전체 또는 하나의 사용 여부를 바꾼다.
    async Task ToolCommand(string value) {
        var parts=value.Split(new[]{' ','\t'},StringSplitOptions.RemoveEmptyEntries);
        string mode=parts.Length==0 ? "" : parts[0].ToLowerInvariant();
        if (parts.Length>2 || (mode!="" && mode!="on" && mode!="off")) {
            log.Write("사용법: /tools   ·   /tools off   ·   /tools on   ·   하나만: /tools off calculate\n\n",Wait,true);
            return;
        }
        try {
            object request=mode=="" ? (object)new { action="tools" } : new { action="tools", enabled=mode=="on", name=parts.Length==2 ? parts[1] : null };
            var data=await Task.Run(()=>Call(request));
            if (closing) return;
            if (data.error!=null) throw new Exception(data.error);
            var text=new StringBuilder("로컬 모델이 쓰는 도구   ·   "+(data.tools.enabled ? "사용 중" : "모두 꺼짐")+"\n");
            foreach (var item in data.tools.tools)
                text.Append("  "+(data.tools.enabled && item.enabled ? "●" : "○")+" "+item.label+" ("+item.name+")   ·   "+item.permission+"\n      "+item.description+"\n");
            log.Write(text+"외부 AI에는 도구를 제공하지 않습니다. 도구를 지원하지 않는 모델은 평소처럼 답합니다.\n\n",Muted,true);
        } catch (Exception ex) { if (!closing) log.Write("[도구 설정 실패] "+ex.Message+"\n\n",Bad,true); }
    }

    // 월 예산을 조회하거나 변경한다. 잘못된 값은 저장하지 않는다.
    async Task BudgetCommand(string value) {
        double limit;
        if (value.Length==0) await ShowCost(new { action="cost" });
        else if (value.ToLowerInvariant()=="off") await ShowCost(new { action="budget", limit=(object)null });
        else if (double.TryParse(value.TrimStart('$'),System.Globalization.NumberStyles.AllowDecimalPoint,System.Globalization.CultureInfo.InvariantCulture,out limit))
            await ShowCost(new { action="budget", limit });
        else log.Write("사용법: /budget 금액(달러)   ·   예: /budget 5   ·   해제: /budget off\n\n",Wait,true);
    }

    // 모델별 오늘·이번 달 사용량과 추정 비용, 예산 현황을 표시한다.
    async Task ShowCost(object request) {
        try {
            var data=await Task.Run(()=>Call(request));
            if (closing) return;
            if (data.error!=null) throw new Exception(data.error);
            var item=data.cost;
            var text=new StringBuilder("외부 AI 사용량과 추정 비용\n");
            text.Append("  오늘     "+ExternalConfirm.Money(item.today_cost)+"   ("+item.today_requests+"회)\n");
            text.Append("  이번 달  "+ExternalConfirm.Money(item.month_cost)+"   ("+item.month_requests+"회)\n");
            text.Append("  전체     "+ExternalConfirm.Money(item.cost)+"   ("+item.requests+"회)\n");
            foreach (var row in item.models)
                text.Append("  · "+row.model+"   이번 달 "+row.month_requests+"회, 입력 "+row.month_input.ToString("N0")+" · 출력 "+row.month_output.ToString("N0")
                    +"토큰, "+ExternalConfirm.Money(row.month_cost)+"   (오늘 "+row.today_requests+"회)\n");
            if (item.unknown>0) text.Append("  비용을 알 수 없는 요청 "+item.unknown+"회는 위 금액에 없으며, 예산에는 최대 비용으로 잡습니다.\n");
            if (item.rejected>0) text.Append("  서버가 답변 전에 거절한 요청 "+item.rejected+"회 (비용 0으로 계산)\n");
            if (item.pending>0) text.Append("  진행 중인 요청 "+item.pending+"회\n");
            text.Append(item.budget==null ? "  월 예산  없음   ·   설정: /budget 5\n"
                : "  월 예산  $"+item.budget.Value.ToString("0.00")+"   ·   사용·예약 "+ExternalConfirm.Money(item.committed)+"   ·   남음 "+ExternalConfirm.Money(item.remaining.Value)+"\n");
            text.Append(item.checked_on+"에 확인한 공개 요금 기준입니다. 무료 등급은 청구되지 않으며, 실제 금액은 제공자 화면에서 확인하세요.\n\n");
            log.Write(text.ToString(),Muted,true);
        } catch (Exception ex) { if (!closing) log.Write("[비용 조회 실패] "+ex.Message+"\n\n",Bad,true); }
    }

    // 번호, 크기, 현재 선택과 제외 사유를 대화 화면용 글로 만든다.
    static string ModelList(Reply data) {
        var text=new StringBuilder("사용할 수 있는 모델\n");
        int number=0;
        foreach (var item in data.models) if (item.selectable)
            text.Append("  "+(++number)+". "+item.name+"   "+(item.parameters ?? "—")+" · "
                +(item.size==null ? "—" : (item.size.Value/1e9).ToString("0.0")+"GB")+(item.coder ? " · 코드용" : "")+(item.selected ? "   ← 사용 중" : "")+"\n");
        if (number==0) text.Append("  없음. ollama pull 명령으로 대화 모델을 먼저 설치하세요.\n");
        foreach (var item in data.models) if (!item.selectable) text.Append("  선택 불가  "+item.name+" ("+item.reason+")\n");
        foreach (var item in data.externals) text.Append("  외부  "+item.model+"   (/model "+item.provider+" · 전송 전 확인)\n");
        return text.Append("변경: /model 번호 또는 이름   ·   .env 기본값: /model reset\n\n").ToString();
    }

    // 토큰 한도를 조회하거나 변경하고 바뀐 경우 새 크기로 모델을 다시 준비한다.
    async Task ChangeLimit(object request, bool changing) {
        if (busy || active!=null || closing) return;
        busy=true;
        SetControls();
        status.Text="토큰 한도 확인 중…";
        bool done=false;
        try {
            var data=await Task.Run(()=>Call(request));
            if (closing) return;
            if (data.error!=null) throw new Exception(data.error);
            var item=data.limits;
            if (changing) log.Write("[한도 변경] 모델을 새 크기로 다시 준비합니다.\n",Good,true);
            log.Write(item.model+"\n  전체 한도  "+item.context.ToString("N0")+"토큰"
                +(item.max_context==null ? "" : "   (모델 최대 "+item.max_context.Value.ToString("N0")+")")
                +"\n  답변 한도  "+item.output.ToString("N0")+"토큰   ·   입력 공간  "+(item.context-item.output).ToString("N0")+"토큰"
                +"\n  토큰 보정  "+(item.measured ? "×"+item.scale.ToString("0.00")+" (실제 모델로 측정)" : "측정 전")
                +(changing || item.gpu==null ? "" : "\n  GPU 배치   "+item.gpu+"%   (100%에 가까울수록 빠름)")
                +"\n변경: /limit 전체 답변   ·   예: /limit 8192 1024   ·   기본값: /limit reset\n\n",Muted,true);
            if (changing && item.context>16384) log.Write("[안내] 한도가 크면 메모리를 많이 써서 PC가 느려질 수 있습니다. 준비에 실패하면 /limit reset을 입력하세요.\n\n",Wait,true);
            status.Text=model;
            done=true;
        } catch (Exception ex) {
            if (closing) return;
            log.Write("[한도 처리 실패] "+ex.Message+"\n\n",Bad,true);
            status.Text="한도 처리 실패";
        } finally {
            busy=false;
            if (!closing) { SetControls(); input.Focus(); }
        }
        if (done && changing) await Prepare();
    }

    // 한도 명령의 숫자를 해석하고 형식이 다르면 사용법을 표시한다.
    async Task LimitCommand(string value) {
        if (value.Length==0) { await ChangeLimit(new { action="limits" },false); return; }
        if (value.ToLowerInvariant()=="reset") { await ChangeLimit(new { action="limits", reset=true },true); return; }
        var parts=value.Replace(",","").Split(new[]{' ','\t'},StringSplitOptions.RemoveEmptyEntries);
        int context=0, output=0;
        if (parts.Length>2 || !int.TryParse(parts[0],out context) || (parts.Length==2 && !int.TryParse(parts[1],out output))) {
            log.Write("사용법: /limit 전체 답변   ·   예: /limit 8192 1024\n\n",Wait,true);
            return;
        }
        await ChangeLimit(parts.Length==1 ? (object)new { action="limits", context } : new { action="limits", context, output },true);
    }

    string lastFailure;
    int failureProject;

    // 명령 실행 결과는 채팅 이력에 저장하지 않고 실패 분석은 로컬 모델로만 요청한다.
    async Task VerifyProject(string kind, bool diagnose=false) {
        if (project==0) { log.Write("프로젝트를 먼저 선택하세요.\n\n",Wait,true); return; }
        if (!diagnose && kind!="test" && kind!="pytest" && kind!="check" && kind!="build" && kind!="desktop") {
            log.Write("/run test    unittest 실행\n/run pytest    pytest 실행\n/run check    Python 문법 검사\n/run build    Python 휠 빌드\n/run desktop    RA-Free Windows 앱 빌드\n\n",Muted,true);
            return;
        }
        if (diagnose && (failureProject!=project || String.IsNullOrEmpty(lastFailure))) {
            log.Write("이 프로젝트에서 분석할 실패 결과가 없습니다.\n\n",Wait,true);
            return;
        }
        var worker=active=new Worker();
        SetControls();
        status.Text=diagnose ? "로컬 분석 준비 중…" : "실행 정보 확인 중…";
        try {
            object request=diagnose ? (object)new { action="diagnose", project_id=project, content=lastFailure }
                                    : new { action="command", project_id=project, kind };
            await worker.Run(request, item=>{
                if (closing) return;
                switch (item.type) {
                    case "COMMAND_REVIEW":
                        if (diagnose || String.IsNullOrEmpty(item.approval)) throw new InvalidDataException();
                        var choice=MessageBox.Show(this,item.message+"\n\n이 명령을 실행하시겠습니까?",
                            "프로젝트 검증 · "+kind,MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2);
                        worker.Respond(item.approval,choice==DialogResult.Yes);
                        break;
                    case "START":
                        status.Text=diagnose ? "로컬 오류 분석 중…" : "검증 실행 중 · 최대 120초";
                        if (diagnose) log.Write("[로컬 분석 · "+item.model+"]\n",Muted,true);
                        else { lastFailure=null; log.Write("[실행] /run "+kind+"\n",Muted,true); }
                        break;
                    case "DELTA": log.Write(item.content,Ink,true); break;
                    case "COMPLETED":
                        if (diagnose) { log.Write("\n\n",Muted,true); break; }
                        bool passed=item.state=="passed" && item.exit_code==0;
                        string verdict=passed ? "성공" : item.state=="timeout" ? "시간 초과" :
                            item.state=="output_limit" ? "출력 제한 초과" : item.state=="no_tests" ? "실행된 테스트 없음" : "실패";
                        string summary=kind+" · "+verdict+" · 종료 코드 "+item.exit_code+" · "+item.elapsed_ms+" ms";
                        if (!String.IsNullOrEmpty(item.content)) log.Write(item.content.TrimEnd()+"\n",Ink,true);
                        if (!passed) {
                            failureProject=project;
                            lastFailure=summary+"\n"+item.content;
                        }
                        log.Write("["+summary+"]"+(passed ? "" : "\n/diagnose 로 마지막 실패를 로컬 모델로 분석")+"\n\n",passed ? Good : Bad,true);
                        break;
                    case "CANCELLED": log.Write("[취소] 작업을 중지했습니다.\n\n",Wait,true); break;
                    case "ERROR": log.Write("[오류] "+item.message+"\n\n",Bad,true); break;
                }
            });
        } catch (Exception ex) {
            if (!closing) log.Write(worker.Forced ? "[강제 중지]\n\n" : "[검증 통신 오류] "+Report(ex)+"\n\n",Bad,true);
        } finally {
            active=null;
            if (!closing) { status.Text="대기 중"; SetControls(); input.Focus(); }
        }
    }

    // 작업 전체를 같은 브리지에 유지한다. 승인마다 새로 받은 번호만 돌려준다.
    async Task AgentCommand(string name, string value) {
        long id=0;
        if (project==0 || provider!="ollama") {
            log.Write("프로젝트와 로컬 모델을 선택하세요.\n\n",Wait,true);
            return;
        }
        if ((name=="/resume" && (!long.TryParse(value,out id) || id<=0)) ||
            ((name=="/plan" || name=="/agent") && value=="")) {
            log.Write("사용법  /plan 목표  ·  /agent 파일명 줄번호 목표  ·  /tasks  ·  /resume 번호\n\n",Wait,true);
            return;
        }
        var worker=active=new Worker();
        SetControls();
        status.Text="작업 준비 중…";
        try {
            await worker.Run(new { action="agent", mode=name.Substring(1), project_id=project,
                session=rooms.Text.Trim(), goal=value, resume=id }, item=>{
                if (closing) return;
                if (item.type=="TASK") {
                    status.Text=item.state ?? "작업 목록";
                    log.Write(item.message+"\n",item.state=="FAILED" || item.state=="PARTIAL" ? Bad : Ink,true);
                } else if (item.type=="AGENT_REVIEW") {
                    bool ok=false;
                    if (item.name=="EXTERNAL" && item.estimate!=null) {
                        using (var dialog=new ExternalConfirm(item.estimate))
                            ok=dialog.ShowDialog(this)==DialogResult.OK;
                    } else if (item.name=="EDIT") {
                        var review=new Reply { target=item.target, encoding=item.encoding, diff=item.diff };
                        using (var dialog=new EditConfirm(item.preview_id,review,false,true))
                            ok=dialog.ShowDialog(this)==DialogResult.OK;
                    } else if (item.name=="PLAN" || item.name=="COMMAND") {
                        ok=MessageBox.Show(this,item.message,item.name=="PLAN" ? "계획 확인" : "검증 명령 실행",
                            MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)==DialogResult.Yes;
                    }
                    worker.Respond(item.approval,ok);
                } else if (item.type=="CANCELLED") log.Write("[작업 중지]\n\n",Wait,true);
                else if (item.type=="ERROR") log.Write("[작업 오류] "+item.message+"\n\n",Bad,true);
                else if (item.type=="COMPLETED") log.Write("\n",Muted,true);
            });
        } catch (Exception ex) {
            if (!closing) log.Write("작업 연결 종료 · /tasks로 상태 확인 "+Report(ex)+"\n",Bad,true);
        } finally {
            active=null;
            if (!closing) { SetControls(); status.Text="대기 중"; input.Focus(); }
        }
    }

    // 정해진 명령만 처리하고 나머지는 / 로 시작해도 질문으로 보낸다. 명령은 저장하지 않는다.
    async Task Submit() {
        if (busy || active!=null || closing) return;
        string text=input.Text.Trim();
        var parts=text.Split(new[]{' ','\t'},2,StringSplitOptions.RemoveEmptyEntries);
        string name=parts.Length==0 || text.Contains("\n") ? "" : parts[0].ToLowerInvariant();
        if (name!="/agent" && name!="/plan" && name!="/tasks" && name!="/resume" && name!="/run" && name!="/diagnose" && name!="/model" && name!="/models" && name!="/limit" && name!="/cost" && name!="/budget" && name!="/undo" && name!="/apply" && name!="/check" && name!="/tools" && name!="/help") { await Run(true); return; }
        string value=parts.Length>1 ? parts[1].Trim() : "";
        input.Clear();
        log.Write("> "+text+"\n",Muted,true);
        if (name=="/help") log.Write("  /model              모델 목록 보기\n  /model 번호·이름    모델 변경\n"
            +"  /model reset        .env 기본 모델로 되돌리기\n  /limit              토큰 한도 보기\n  /limit 8192 1024    전체·답변 한도 변경 (reset: 기본값)\n  /cost               외부 AI 사용량과 추정 비용 보기\n  /budget 5           외부 AI 월 예산을 5달러로 제한 (off: 해제)\n  /plan 목표         읽기 전용 계획\n  /agent 목표        계획·승인·수정·검증\n  /agent create 경로 [내용 지시]   새 파일 생성\n  /agent mkdir 경로   새 폴더 생성\n  /agent a.py 2줄, b.py 4줄 변경 목표   여러 파일 수정\n  /agent deps 경로    직접 참조 조회\n  /agent git          Git 상태 확인\n  /agent undo 번호    작업 단위 복원\n  /agent gemini 목표  외부 계획 승인 후 로컬 수정\n  /agent stats        작업 성능 요약\n  /tasks             프로젝트 작업 조회\n  /resume 번호       중단 작업 확인 및 재개\n  /run               테스트·검사·빌드 명령 목록\n  /diagnose          최근 실패를 로컬 모델로 분석\n  /undo [번호]        복원 목록 또는 지정한 변경안 복원 검토\n  /apply 번호         변경안 검토 후 승인하면 저장\n  /check 번호         변경안의 원본 변경 여부 검사\n  /tools              모델이 쓰는 도구 보기 (on, off, off 이름)\n  대화 이력은 최근 100회까지 표시합니다.\n\n",Muted,true);
        else if (name=="/cost") await ShowCost(new { action="cost" });
        else if (name=="/budget") await BudgetCommand(value);
        else if (name=="/agent" || name=="/plan" || name=="/tasks" || name=="/resume") await AgentCommand(name,value);
        else if (name=="/run") await VerifyProject(value.ToLowerInvariant());
        else if (name=="/diagnose") await VerifyProject("",true);
        else if (name=="/undo") await ApplyPreview(value,true);
        else if (name=="/apply") await ApplyPreview(value);
        else if (name=="/check") await CheckPreview(value);
        else if (name=="/tools") await ToolCommand(value);
        else if (name=="/limit" && provider!="ollama") log.Write("/limit는 로컬 모델에서 사용할 수 있습니다.\n\n",Wait,true);
        else if (name=="/limit") await LimitCommand(value);
        else if (value.Length==0) await ChangeModel(new { action="models" },true);
        else if (value.ToLowerInvariant()=="reset") await ChangeModel(new { action="models", reset=true },false);
        else await ChangeModel(new { action="models", model=value },false);
    }

    // 답변 제목에 사용한 모델을 함께 표시한다.
    static string Title(string name) { return String.IsNullOrEmpty(name) ? "RA-Free" : "RA-Free · "+name; }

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
            string method=sources[i].method=="hybrid" ? "혼합" : sources[i].method=="vector" ? "의미" : sources[i].method=="file" ? "직접 읽음" : "키워드";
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
    async Task Send(string room, string question, string approval) {
        bool outside=provider!="ollama";
        Append("나",question+"\n\n");
        Append(Title(model),"");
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
        Packet hint=null;
        try {
            await worker.Run(outside ? (object)new { action="external", provider, session=room, prompt=question, project_id=Key(project), approval }
                : new { action="stream", session=room, prompt=question, project_id=Key(project) }, item=>{
                if (closing) return;
                switch (item.type) {
                    case "START": phase="대화 구성 중…"; break;
                    case "CONTEXT_READY":
                        sources=item.sources;
                        phase=outside ? "외부 AI 응답 대기 중…" : "첫 응답 대기 중…";
                        // CLI나 API에서 모델을 바꾼 경우 실제로 답하는 모델을 알린다.
                        if (item.model!=null && item.model!=model) {
                            SetModel(item.model,null);
                            log.Write("[모델: "+model+"]\n",Muted,false);
                        }
                        break;
                    case "FIRST_TOKEN":
                        phase="답변 수신 중…";
                        first=item.elapsed_ms;
                        shown=watch.ElapsedMilliseconds;
                        if (!outside && !preparing && !ready.Text.StartsWith("준비 완료")) { retry.Visible=false; SetReady("준비 완료",Good); }
                        break;
                    case "DELTA":
                        answer.Append(item.content);
                        log.Write(item.content,Ink,false);
                        break;
                    case "TOOL":
                        // 도구 결과는 답변과 구분되는 색으로 한 줄씩 보여준다.
                        log.Write((answer.Length>0 && !answer.ToString().EndsWith("\n") ? "\n" : "")+"[도구] "+item.label+"  "+item.detail+"\n",item.status=="ok" ? Muted : Wait,false);
                        if (!String.IsNullOrEmpty(item.diff))
                            foreach (string line in item.diff.Split('\n'))
                                log.Write(line+"\n",line.StartsWith("+") ? Good : line.StartsWith("-") ? Bad : Muted,false);
                        if (item.preview_id>0 && item.proposal!=null && item.status=="ok") {
                            proposals[item.preview_id]=item.proposal;
                            log.Write("변경안 #"+item.preview_id+"  ·  원본 검사 /check "+item.preview_id+"  ·  검토 및 저장 /apply "+item.preview_id+"\n",Muted,false);
                        }
                        if (item.sources!=null) sources=item.sources;
                        phase="도구 결과로 답변 작성 중…";
                        break;
                    case "SUGGESTION": hint=item; break;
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
            if (project!=0 && outside) log.Write("\n\n프로젝트 파일은 외부 AI에 보내지 않았습니다.",Muted,false);
            else if (project!=0) ShowSources(sources);
            log.Write("\n\n",Ink,false);
            // 같은 추천은 창을 여는 동안 한 번만 보여준다.
            if (hint!=null && suggested.Add(model+"|"+hint.model+"|"+hint.message))
                log.Write("[모델 추천] "+hint.message+"\n바꾸려면 /model "+hint.model+"\n\n",Muted,false);
            if (!rooms.Items.Contains(room)) rooms.Items.Insert(0,room);
            usage=usage ?? new Packet();
            if (outside) {
                status.Text="저장 완료   ·   입력 "+Show(usage.input_tokens,"토큰")+"   ·   출력 "+Show(usage.output_tokens,"토큰")
                    +"   ·   추정 비용 "+(usage.cost==null ? "—" : ExternalConfirm.Money(usage.cost.Value))+"   ·   첫 응답 "+Show(first,"ms")+"   ·   전체 "+total;
                return;
            }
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
                +" 이 답변은 다음 대화에 포함되지 않습니다."+(outside ? " 이미 보낸 내용은 취소되지 않으며 비용이 발생할 수 있습니다." : "")+"\n\n",Wait,false);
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
        if (savingEdit && e.CloseReason==CloseReason.UserClosing) { e.Cancel=true; return; }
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
                var data=await Task.Run(()=>Call(new { action="load", provider, session=room, project_id=Key(project) }));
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
                    Append(Title(row.model),row.answer);
                    if (row.sources!=null && row.sources.Length>0) ShowSources(row.sources);
                    log.Write("\n\n",Muted,false);
                }
                if (data.rows.Length>0) answer.Append(data.rows[data.rows.Length-1].answer);
                if (data.model!=model) SetModel(data.model,null);
                status.Text=model.Length==0 ? "모델 미설정 · /model로 선택하세요" : model;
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
        if (!loaded || !sending) return;
        string approval=null;
        if (provider!="ollama" && (approval=await Confirm(room,question))==null) return;
        await Send(room,question,approval);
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
        foreach (int h in new[]{40,44,0,30,34,84})
            layout.RowStyles.Add(h==0 ? new RowStyle(SizeType.Percent,100) : new RowStyle(SizeType.Absolute,h));
        bar.Controls.AddRange(new Control[]{new Label {Text="RA-Free", ForeColor=Ink,
            AutoSize=true,Margin=new Padding(0,7,12,0)},rooms,open,fresh,copy,logs,ready,retry});
        layout.Controls.Add(bar,0,0); layout.SetColumnSpan(bar,2);
        var files=new FlowLayoutPanel { Dock=DockStyle.Fill,WrapContents=false,Margin=bar.Margin };
        files.Controls.AddRange(new Control[]{new Label {Text="프로젝트",ForeColor=Ink,AutoSize=true,
            Margin=new Padding(0,7,8,0)},projects,folder,manage,vectors,indexed});
        layout.Controls.Add(files,0,1); layout.SetColumnSpan(files,2);
        layout.Controls.Add(log,0,2); layout.SetColumnSpan(log,2);
        var hint=new Label { Text="Enter 전송 · Shift+Enter 줄바꿈 · /help 명령",ForeColor=Muted,AutoSize=true,Margin=new Padding(0,5,0,0) };
        status.Margin=new Padding(0,7,0,0);
        layout.Controls.Add(status,0,3); layout.SetColumnSpan(status,2);
        var foot=new TableLayoutPanel { Dock=DockStyle.Fill,ColumnCount=6,RowCount=1,Margin=new Padding(0) };
        foreach (int w in new[]{0,0,100,0,0,0}) foot.ColumnStyles.Add(w>0 ? new ColumnStyle(SizeType.Percent,w) : new ColumnStyle(SizeType.AutoSize));
        foot.Controls.Add(new Label { Text="모델",ForeColor=Muted,AutoSize=true,Margin=new Padding(0,5,4,0) },0,0);
        foot.Controls.Add(models,1,0);
        foot.Controls.Add(hint,2,0);
        foot.Controls.Add(new Label { Text="불투명도",ForeColor=Muted,AutoSize=true,Margin=new Padding(0,5,0,0) },3,0);
        foot.Controls.Add(opacity,4,0); foot.Controls.Add(percent,5,0);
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
        Shown+=async (s,e)=>{await Run(false);await LoadProjects();await Prepare();await LoadModels();};
        models.SelectionChangeCommitted+=async (s,e)=>{
            var name=(string)models.SelectedItem;
            if (name!=null && name!=(provider=="ollama" ? model : model+Outside)) await ChangeModel(new { action="models", model=name },false);
        };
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
        send.Click+=async (s,e)=>{if(active!=null)await Stop();else await Submit();};
        input.KeyDown+=async (s,e)=>{if(e.KeyCode==Keys.Enter && !e.Shift){e.SuppressKeyPress=true;await Submit();}};
    }

    // 진단 모드에서는 창 구성과 DB 조회만 검증한다.
    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        if (args.Length==1 && args[0]=="--check") {
            try {
                using (var undo=new EditConfirm(1,new Reply { target="sample.txt", encoding="백업 원본 그대로", diff="@@ -1 +1 @@\n-after\n+before" },true))
                using (var edit=new EditConfirm(1,new Reply { target="sample.txt", encoding="utf-8", diff="@@ -1 +1 @@\n-before\n+after" }))
                using (new ExternalConfirm(new Estimate { model="check", content="" })) using (var form=new Chat()) using (var manager=new ProjectManager(1,"check","default")) {
                    var data=Call(new { action="load", session="default" });
                    return data.error==null && data.rows!=null && form.Controls.Count>0 && manager.CheckView()
                        && undo.Text.Contains("복원") && undo.ActiveControl==undo.CancelButton && undo.AcceptButton==null
                        && edit.CancelButton!=null && edit.ActiveControl==edit.CancelButton && edit.AcceptButton==null ? 0 : 1;
                }
            } catch { return 2; }
        }
        Application.Run(new Chat());
        return 0;
    }
}
