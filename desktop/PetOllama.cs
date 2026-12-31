using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32;

// 배포판이 사용할 Ollama를 정한다. 설치된 Ollama를 먼저 쓰고, 없을 때만 내장 엔진을 시작하고 종료한다.
static partial class PetOllama {
    static readonly object gate=new object();
    static readonly List<DateTime> crashes=new List<DateTime>();
    static readonly string[] Needs={"preload","stream","agent","pull","vectors","health","models"};
    static Process engine;
    static IntPtr job;
    static int port;
    static string mode="";
    static volatile bool closed;

    [StructLayout(LayoutKind.Sequential)] struct Basic {
        public long ProcessTime, JobTime; public uint Flags; public UIntPtr Smallest, Largest; public uint Active; public UIntPtr Affinity; public uint Priority, Scheduling;
    }
    [StructLayout(LayoutKind.Sequential)] struct Extended {
        public Basic Limits; public ulong A, B, C, D, E, F; public UIntPtr ProcessMemory, JobMemory, PeakProcess, PeakJob;
    }
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern IntPtr CreateJobObjectW(IntPtr security,string name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job,int kind,ref Extended info,int size);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll")] static extern bool TerminateJobObject(IntPtr job,uint code);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);

    // 배포판에 함께 넣은 엔진 실행 파일
    static string Own { get { return Path.Combine(PetPaths.Program,@"ollama\ollama.exe"); } }

    // 내장 엔진으로 받은 모델을 보관하는 폴더
    static string Models { get { return pending ?? Configured(); } }

    // Ollama의 기본 포트. 시험에서만 환경 변수로 바꾸며 그때는 설치된 Ollama를 시작하지 않는다.
    static int Usual { get { int value; return int.TryParse(Environment.GetEnvironmentVariable("AIPET_OLLAMA_PORT"),out value) ? value : 11434; } }

    // AI가 필요한 요청이면 엔진이 응답할 때까지 준비한다. 화면 스레드에서 부르지 않는다.
    public static void Prepare(object request) {
        if(!PetPaths.Packaged || closed) return;
        var action=request.GetType().GetProperty("action");
        if(action==null || !Needs.Contains(action.GetValue(request,null) as string)) return;
        lock(gate) if(!closed) Resolve();
    }

    // 정해진 포트와 상태를 Python 엔진에 전달한다. 주소는 항상 이 PC이므로 포트만 넘긴다.
    public static void Apply(ProcessStartInfo start) {
        if(!PetPaths.Packaged) return;
        var values=start.EnvironmentVariables;
        values["RA_OLLAMA_MODE"]=mode;
        values["RA_OLLAMA_PORT"]=(port==0 ? Usual : port).ToString();
        if(mode=="own") values["OLLAMA_MODELS"]=Models;
    }

    // 내장 엔진과 그 자식만 끝낸다. 설치된 Ollama는 그대로 둔다.
    public static void Stop() {
        closed=true;
        lock(gate) End();
    }

    // 쓰던 엔진이 살아 있으면 유지하고, 아니면 사용할 엔진을 다시 정한다.
    static void Resolve() {
        if(engine!=null) {
            for(int i=0;i<3 && !engine.HasExited;i++) if(Probe(port)) return;
            crashes.Add(DateTime.Now);
            End();
            Launch();
            return;
        }
        if(mode=="shared" && Probe(port)) return;
        // 내장 엔진으로 모델을 받아 둔 PC에서는 나중에 Ollama를 설치해도 받은 모델을 계속 쓴다.
        if(!File.Exists(Location) && (!File.Exists(Own) || !Downloaded())) {
            foreach(int item in new[]{Custom(),Usual}) if(item>0 && Share(item)) return;
            string app=Busy(Usual) || Environment.GetEnvironmentVariable("AIPET_OLLAMA_PORT")!=null ? null : Installed();
            if(app!=null && Open(app)) return;
        }
        if(File.Exists(Own)) Launch();
        else { mode=""; port=0; }
    }

    // 내장 엔진으로 받은 모델이 있는지 확인한다.
    static bool Downloaded() {
        string folder=Path.Combine(Models,"manifests");
        try { return Directory.Exists(folder) && Directory.EnumerateFiles(folder,"*",SearchOption.AllDirectories).Any(); }
        catch(IOException) { return false; } catch(UnauthorizedAccessException) { return false; }
    }

    // 응답하는 Ollama를 사용 대상으로 정한다.
    static bool Share(int item) {
        if(!Busy(item) || !Probe(item)) return false;
        port=item;
        mode="shared";
        return true;
    }

    // 사용자가 OLLAMA_HOST로 이 PC의 다른 포트를 정해 두었으면 그 포트를 읽는다.
    static int Custom() {
        var match=Regex.Match(Environment.GetEnvironmentVariable("OLLAMA_HOST") ?? "",@"^(?:http://)?(?:127\.0\.0\.1|localhost|0\.0\.0\.0)?:(\d{1,5})/?$");
        int value;
        return match.Success && int.TryParse(match.Groups[1].Value,out value) && value<65536 ? value : 0;
    }

    // 접속하지 않고 이 PC에서 사용 중인 포트인지 확인한다.
    static bool Busy(int item) { return IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners().Any(x=>x.Port==item); }

    // 포트를 연 프로그램이 실제 Ollama인지 버전 응답으로 확인한다.
    static bool Probe(int item) {
        try {
            var request=(HttpWebRequest)WebRequest.Create("http://127.0.0.1:"+item+"/api/version");
            request.Proxy=null;
            request.Timeout=request.ReadWriteTimeout=1500;
            request.AllowAutoRedirect=false;
            using(var response=(HttpWebResponse)request.GetResponse())
            using(var reader=new StreamReader(response.GetResponseStream())) {
                var text=new char[256];
                int size=reader.Read(text,0,text.Length);
                return response.StatusCode==HttpStatusCode.OK && Regex.IsMatch(new string(text,0,size),"\"version\"\\s*:\\s*\"");
            }
        } catch(WebException) { return false; } catch(IOException) { return false; }
    }

    // 기본 위치와 Windows 앱 목록에서 설치된 Ollama를 찾는다.
    static string Installed() {
        var folders=new List<string> { Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),@"Programs\Ollama") };
        foreach(var hive in new[]{Registry.CurrentUser,Registry.LocalMachine}) try {
            using(var root=hive.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall")) {
                if(root!=null) foreach(string name in root.GetSubKeyNames()) using(var key=root.OpenSubKey(name)) {
                    string folder=key==null ? null : key.GetValue("InstallLocation") as string;
                    if(!String.IsNullOrEmpty(folder) && (key.GetValue("DisplayName") as string ?? "").StartsWith("Ollama")) folders.Add(folder);
                }
            }
        } catch(System.Security.SecurityException) {}
        return folders.Select(x=>Path.Combine(x,"ollama app.exe")).FirstOrDefault(File.Exists);
    }

    // 설치된 Ollama를 평소처럼 시작하고 응답을 기다린다. 이 프로세스는 AIPet이 끝내지 않는다.
    static bool Open(string app) {
        try { using(Process.Start(new ProcessStartInfo(app) { UseShellExecute=true,WorkingDirectory=Path.GetDirectoryName(app),WindowStyle=ProcessWindowStyle.Hidden })) {} }
        catch(System.ComponentModel.Win32Exception) { return false; }
        for(var limit=DateTime.Now.AddSeconds(20);DateTime.Now<limit && !closed;Thread.Sleep(200)) if(Share(Usual)) return true;
        return false;
    }

    // 내장 엔진을 비어 있는 포트에서 시작한다. 5분 안에 세 번 멈추면 반복하지 않고 알린다.
    static void Launch() {
        mode="failed";
        port=0;
        crashes.RemoveAll(x=>x<DateTime.Now.AddMinutes(-5));
        if(crashes.Count>=3) return;
        foreach(int item in Enumerable.Range(Usual+1,20).Where(x=>x<65536 && !Busy(x)).Take(3).ToArray()) {
            if(closed) return;
            if(!Begin(item)) { End(); continue; }
            port=item;
            mode="own";
            return;
        }
    }

    // 엔진과 모델 실행 자식을 한 묶음으로 만들어 AIPet이 비정상 종료돼도 함께 끝나게 한다.
    static bool Begin(int item) {
        string home=PetPaths.File("ollama");
        try {
            Directory.CreateDirectory(home);
            if(File.Exists(Location) && pending==null && !Valid(Models)) return false;
            Directory.CreateDirectory(Models);
            var start=new ProcessStartInfo(Own,"serve") { UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=home,RedirectStandardOutput=true,RedirectStandardError=true };
            var values=start.EnvironmentVariables;
            foreach(string name in values.Keys.Cast<string>().Where(x=>x.StartsWith("ollama_",StringComparison.OrdinalIgnoreCase)
                || x.StartsWith("llama_arg_",StringComparison.OrdinalIgnoreCase)).ToArray()) values.Remove(name);
            values["OLLAMA_HOST"]="127.0.0.1:"+item;
            values["OLLAMA_MODELS"]=Models;
            values["OLLAMA_NO_CLOUD"]="1";
            values["OLLAMA_VULKAN"]="1";
            // 엔진이 만드는 키 파일이 설치된 Ollama의 사용자 폴더와 섞이지 않게 한다.
            values["USERPROFILE"]=home;
            job=CreateJobObjectW(IntPtr.Zero,null);
            var info=new Extended();
            info.Limits.Flags=0x2000;
            if(job==IntPtr.Zero || !SetInformationJobObject(job,9,ref info,Marshal.SizeOf(info))) return false;
            engine=Process.Start(start);
            if(!AssignProcessToJobObject(job,engine.Handle)) { engine.Kill(); return false; }
            var output=engine.StandardOutput.BaseStream.CopyToAsync(Stream.Null);
            var error=engine.StandardError.BaseStream.CopyToAsync(Stream.Null);
        } catch(System.ComponentModel.Win32Exception) { return false; }
        catch(IOException) { return false; } catch(UnauthorizedAccessException) { return false; }
        for(var limit=DateTime.Now.AddSeconds(30);DateTime.Now<limit && !closed;Thread.Sleep(150)) {
            if(engine.HasExited) return false;
            if(Busy(item) && Probe(item)) return true;
        }
        return false;
    }

    // 직접 시작한 엔진 묶음을 끝내고 핸들을 정리한다.
    static void End() {
        if(job!=IntPtr.Zero) { TerminateJobObject(job,1); CloseHandle(job); job=IntPtr.Zero; }
        if(engine!=null) { engine.WaitForExit(3000); engine.Dispose(); engine=null; }
    }
}
