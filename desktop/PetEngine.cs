using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

// 말풍선에 필요한 대화, 단건 응답과 스트리밍 이벤트만 읽는다.
public class PetSource { public string path; public int start, end; }
public class PetTurn { public long id; public string prompt, answer; public PetSource[] sources; }
// 연결 진단 한 건의 상태와 안내
public class PetCheck { public string name, state, detail, code; }
public class PetReply { public PetSetupInfo setup; public string error, model, content; public string[] names; public PetCheck[] checks; public PetTurn[] rows; public PetProject[] projects; public PetMemory[] memories; public PetChat[] chats; public PetBackup[] backups; }
// 되돌릴 수 있는 대화 백업 한 건. state는 ok, newer, broken이다.
public class PetBackup {
    public string id, time, kind, state;
    public int chats, turns, memories;

    // 목록에서 시점과 내용을 구분할 수 있게 표시한다.
    public override string ToString() {
        return time+" · "+kind+" · "+(state=="broken" ? "읽을 수 없음" : state=="newer" ? "새 버전용" : "대화 "+chats+"개, 질문 "+turns+"개, 기억 "+memories+"개");
    }
}
// 저장된 기억 한 건과 적용 범위
public class PetMemory { public long id; public string content, owner; }
// 저장된 대화 한 건. 프로젝트가 없으면 project_id가 0이다.
public class PetChat { public long id; public int project_id, turns; public string title, provider, project, preview; }

// 선택할 수 있는 프로젝트. id가 0이면 파일을 보지 않는 일반 대화다.
public class PetProject {
    public int id, files;
    public string name, root;

    // 선택 목록에 이름과 색인된 파일 수를 표시한다.
    public override string ToString() { return id==0 ? name : name+(files>0 ? " ("+files+"개 파일)" : " (색인 전)"); }
}
// 엔진이 원문으로 확인한 변경 후보. 화면은 순번만 회신한다.
public class PetCandidate { public string path,reason,excerpt; public int start,end; }
public class PetPacket { public int project_id; public long done,total; public PetSetupInfo setup; public PetReport report; public PetCandidate[] candidates; public string type, request_id, content, code, message, finish_reason, label, detail; public long preview_id,task_id,question_id; public long? exit_code; public int elapsed_ms; public string name,approval,target,encoding,diff,state; public PetSource[] sources; }

// 요청 하나를 맡는 Python 자식 프로세스의 통신과 중지를 관리한다.
sealed class PetEngine {
    readonly object gate=new object();
    readonly TaskCompletionSource<bool> ended=new TaskCompletionSource<bool>();
    Process process;
    string requestId;
    bool cancelled, finished;

    // 정상 중지에 응답하지 않아 강제로 종료했는지 알려준다.
    public bool Forced { get; private set; }

    // 개발용 또는 배포판의 Python을 창 없이 실행하는 설정을 만든다.
    static ProcessStartInfo Python(string arguments) {
        var start=new ProcessStartInfo(PetPaths.Python,"-X utf8 desktop_bridge.py"+arguments) {
            WorkingDirectory=PetPaths.Engine,UseShellExecute=false,CreateNoWindow=true,StandardOutputEncoding=Encoding.UTF8,
            RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true
        };
        PetOllama.Apply(start);
        return start;
    }

    // 엔진이 답하기 전에 실패한 이유를 코드와 해결 방법으로 구분한다. 원문 예외와 경로는 넣지 않는다.
    public static string[] Fault(Exception ex) {
        string repair=PetPaths.Packaged ? "설치 파일을 같은 위치에 다시 실행하세요. 대화는 유지됩니다." : "프로젝트 폴더의 .venv와 desktop_bridge.py를 확인하세요.";
        if(PetPaths.Packaged && !PetPaths.Installed) repair="새 ZIP으로 교체하세요. data 폴더는 보존하세요.";
        if(!File.Exists(PetPaths.Python)) return new[]{"PYTHON_MISSING","Python 실행 파일이 없습니다. "+repair};
        if(!File.Exists(Path.Combine(PetPaths.Engine,"desktop_bridge.py"))) return new[]{"BRIDGE_MISSING","AI 처리 파일이 없습니다. "+repair};
        if(ex is System.ComponentModel.Win32Exception) return new[]{"PYTHON_BLOCKED","Windows나 보안 프로그램이 Python 실행을 막았습니다. 차단 기록을 확인하세요."};
        return new[]{"BRIDGE_ERROR","Python이 응답하지 않고 끝났습니다. AIPet을 다시 시작하고, 계속되면 "+repair};
    }

    // 요청을 UTF-8 JSON 한 줄로 전송한다.
    static void Write(Process child,object value) {
        var bytes=Encoding.UTF8.GetBytes(new JavaScriptSerializer { MaxJsonLength=32000000 }.Serialize(value)+"\n");
        child.StandardInput.BaseStream.Write(bytes,0,bytes.Length);
        child.StandardInput.BaseStream.Flush();
    }

    // 대화나 프로젝트 목록을 한 번에 조회하고 엔진 오류는 예외로 알린다.
    public static PetReply Call(object request) {
        PetOllama.Prepare(request);
        using(var child=Process.Start(Python(""))) {
            var drain=child.StandardError.BaseStream.CopyToAsync(Stream.Null);
            Write(child,request);
            child.StandardInput.Close();
            string output=child.StandardOutput.ReadToEnd();
            child.WaitForExit();
            var reply=new JavaScriptSerializer { MaxJsonLength=32000000 }.Deserialize<PetReply>(output);
            if(reply==null) throw new InvalidDataException();
            if(reply.error!=null) throw new InvalidOperationException(reply.error);
            return reply;
        }
    }

    // 요청을 보내고 종료 이벤트까지 호출한 스레드에서 순서대로 전달한다.
    public async Task Run(object request,Action<PetPacket> receive) {
        try {
            await Task.Run(()=>Start(request));
            var json=new JavaScriptSerializer { MaxJsonLength=32000000 };
            string line;
            while((line=await process.StandardOutput.ReadLineAsync())!=null) {
                var item=json.Deserialize<PetPacket>(line);
                if(item==null || item.type==null) throw new InvalidDataException();
                bool last=item.type=="COMPLETED" || item.type=="CANCELLED" || item.type=="ERROR"
                    || item.type=="PRELOAD_READY" || item.type=="PRELOAD_SKIPPED";
                lock(gate) {
                    if(item.type=="START") requestId=item.request_id;
                    if(last) finished=true;
                }
                receive(item);
                if(last) return;
            }
            throw new EndOfStreamException();
        } finally {
            var cleanup=Task.Run((Action)Release);
        }
    }

    // 표준 입력은 중지 요청을 위해 열어 두고 오류 출력은 저장하지 않고 비운다.
    void Start(object request) {
        PetOllama.Prepare(request);
        lock(gate) {
            process=Process.Start(Python(" --stream"));
            var drain=process.StandardError.BaseStream.CopyToAsync(Stream.Null);
            Write(process,request);
            if(cancelled) Write(process,new { action="cancel" });
        }
    }

    // 검토한 작업과 동일한 브리지에만 응답을 전달한다.
    public void Respond(string approval,bool accepted,int selection=-1) {
        lock(gate) {
            if(cancelled || finished || process==null) return;
            try { Write(process,new { action="approve_command",approval,approved=accepted,selection }); }
            catch(IOException) { Disconnect(); }
            catch(InvalidOperationException) { Disconnect(); }
        }
    }

    // 중지를 먼저 요청하고 제한 시간 안에 끝나지 않은 이 자식만 강제 종료한다.
    public async Task Cancel(int timeout) {
        await Task.Run(()=>{
            lock(gate) {
                if(cancelled || finished) return;
                cancelled=true;
                if(process==null) return;
                try { Write(process,requestId==null ? (object)new { action="cancel" } : new { action="cancel",request_id=requestId }); }
                catch(Exception) { /* 이미 종료된 자식은 Run에서 처리한다. */ }
            }
        });
        await Task.WhenAny(ended.Task,Task.Delay(timeout));
        lock(gate) {
            if(finished || process==null) return;
            try { if(!process.HasExited) { Forced=true; process.Kill(); } } catch(Exception) { }
        }
    }

    // 표준 입력을 닫아 앱이 종료됨을 알린다. 엔진은 이를 중지로 처리한다.
    public void Disconnect() {
        lock(gate) {
            cancelled=true;
            try { if(process!=null) process.StandardInput.Close(); } catch(Exception) { }
        }
    }

    // 파이프와 자식 프로세스를 정리한다.
    void Release() {
        try {
            lock(gate) finished=true;
            Disconnect();
            if(process!=null) {
                try { if(!process.WaitForExit(5000)) process.Kill(); } catch(Exception) { }
                process.Dispose();
            }
        } finally { ended.TrySetResult(true); }
    }
}
