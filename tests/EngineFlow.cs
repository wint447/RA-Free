using System;
using System.Diagnostics;
using System.Reflection;
using System.Threading;

// 배포 폴더의 AIPet.exe가 가진 엔진 관리자를 화면 없이 실행한다. 결과는 한 줄씩 출력한다.
class EngineFlow {
    static readonly Assembly app=Assembly.LoadFrom("AIPet.exe");
    static readonly Type manager=app.GetType("PetOllama"), link=app.GetType("PetEngine");

    // 엔진 관리자의 비공개 값을 읽는다.
    static object Read(string name) { return manager.GetField(name,BindingFlags.Static|BindingFlags.NonPublic).GetValue(null); }

    // 연결 진단을 요청하고 사용 중인 엔진을 출력한다.
    static Process Health() {
        dynamic reply=link.GetMethod("Call").Invoke(null,new object[]{new { action="health" }});
        var engine=(Process)Read("engine");
        Console.WriteLine("mode="+Read("mode")+" port="+Read("port")+" pid="+(engine==null ? 0 : engine.Id)+" "+reply.checks[0].name+"/"+reply.checks[0].state+"/"+reply.setup.state);
        return engine;
    }

    static bool argsVector(object request) {
        return (string)request.GetType().GetProperty("action").GetValue(request,null)=="vectors";
    }

    // 스트리밍 요청을 보내 답변과 종료 상태를 출력한다.
    static void Send(object request) {
        string answer="", last="";
        Action<object> read=x=>{ dynamic e=x; last=e.type; if(e.type=="COMPLETED" && argsVector(request)) answer="count="+e.done; if(e.type=="DELTA") answer+=e.content; if(e.type=="ERROR") answer+=e.code; };
        var run=link.GetMethod("Run");
        var handler=Delegate.CreateDelegate(run.GetParameters()[1].ParameterType,read.Target,read.Method);
        ((System.Threading.Tasks.Task)run.Invoke(Activator.CreateInstance(link),new[]{request,handler})).Wait();
        Console.WriteLine(last+" "+answer.Replace("\n"," "));
    }

    // 시험 이름에 따라 한 번 확인, 실제 대화, 반복 중단 또는 비정상 종료를 실행한다.
    static void Main(string[] args) {
        Console.OutputEncoding=new System.Text.UTF8Encoding(false);
        app.GetType("PetPaths").GetMethod("Prepare").Invoke(null,null);
        if(args[0]=="chat") {
            Send(new { action="preload",guide=true });
            Send(new { action="stream",session="AIPet",prompt="대한민국의 수도는 어디야? 도시 이름만 답해줘." });
        }
        var engine=Health();
        if(args[0]=="storage") {
            dynamic reply=link.GetMethod("Call").Invoke(null,new object[]{new { action="health" }});
            var manage=manager.GetMethod("Manage");
            foreach(string model in new[]{"qwen3:4b-instruct","qwen3-embedding:0.6b"})
                Console.WriteLine(manage.Invoke(null,new object[]{"check",null,model,reply.setup}));
            Console.WriteLine(manage.Invoke(null,new object[]{"copy",args[1],null,reply.setup}));
            Health();
        }
        if(args[0]=="storage-delete") {
            Send(new { action="reindex",path=args[1] });
            Send(new { action="vectors",project_id=1 });
            Send(new { action="vectors",project_id=1 });
            dynamic reply=link.GetMethod("Call").Invoke(null,new object[]{new { action="health" }});
            Console.WriteLine(manager.GetMethod("Manage").Invoke(null,new object[]{"delete",null,"qwen3-embedding:0.6b",reply.setup}));
            Health();
        }
        if(args[0]=="crash") for(int i=0;i<3;i++) {
            engine.Kill();
            engine.WaitForExit();
            engine=Health();
        }
        if(args[0]=="hang") Thread.Sleep(60000);
        manager.GetMethod("Stop").Invoke(null,null);
        Console.WriteLine("stopped");
    }
}
