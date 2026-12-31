using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Markup;
using Microsoft.Win32;
using Forms = System.Windows.Forms;

// 사용자에게 그대로 보여줄 수 있는 설치 오류
sealed class SetupError : Exception { public SetupError(string message) : base(message) {} }

// Windows 바로가기를 한글 경로까지 안전하게 만들고 읽는다.
static class Shortcut {
    [ComImport,Guid("00021401-0000-0000-C000-000000000046")] class ShellLink {}
    [ComImport,InterfaceType(ComInterfaceType.InterfaceIsIUnknown),Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLinkW {
        void GetPath([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder file,int size,IntPtr data,uint flags);
        void GetIDList(out IntPtr list);
        void SetIDList(IntPtr list);
        void GetDescription([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder text,int size);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
        void GetWorkingDirectory([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder folder,int size);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string folder);
        void GetArguments([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder text,int size);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string text);
        void GetHotkey(out short key);
        void SetHotkey(short key);
        void GetShowCmd(out int show);
        void SetShowCmd(int show);
        void GetIconLocation([Out,MarshalAs(UnmanagedType.LPWStr)] StringBuilder file,int size,out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string file,int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string file,uint reserved);
        void Resolve(IntPtr window,uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
    }

    // 실행 파일을 가리키는 바로가기를 저장한다.
    public static void Create(string file,string target) {
        Directory.CreateDirectory(Path.GetDirectoryName(file));
        var link=(IShellLinkW)new ShellLink();
        try {
            link.SetPath(target);
            link.SetWorkingDirectory(Path.GetDirectoryName(target));
            link.SetDescription("AIPet");
            ((IPersistFile)link).Save(file,true);
        } finally { Marshal.ReleaseComObject(link); }
    }

    // 바로가기가 가리키는 실행 파일을 읽는다. 읽을 수 없으면 빈 값이다.
    public static string Target(string file) {
        if(!File.Exists(file)) return "";
        var link=(IShellLinkW)new ShellLink();
        try {
            ((IPersistFile)link).Load(file,0);
            var path=new StringBuilder(1024);
            link.GetPath(path,path.Capacity,IntPtr.Zero,4);
            return path.ToString();
        } catch(COMException) { return ""; } finally { Marshal.ReleaseComObject(link); }
    }
}

// 설치에 쓰는 위치를 모은다. 시험용 root를 주면 실제 바로가기와 등록 정보를 건드리지 않는다.
sealed class Places {
    public readonly string Program, Data, StartLink, DesktopLink, AppKey, RunKey, Root;

    // 현재 사용자의 기본 위치 또는 시험 폴더 아래의 위치를 정한다.
    public Places(string root) {
        Root=root;
        string local=root==null ? Folder(Environment.SpecialFolder.LocalApplicationData) : root;
        Program=Path.Combine(local,@"Programs\AIPet");
        Data=Path.Combine(local,"AIPet");
        StartLink=Path.Combine(root==null ? Folder(Environment.SpecialFolder.Programs) : Path.Combine(root,"start"),"AIPet.lnk");
        DesktopLink=Path.Combine(root==null ? Folder(Environment.SpecialFolder.DesktopDirectory) : Path.Combine(root,"desktop"),"AIPet.lnk");
        string hive=root==null ? @"Software\Microsoft\Windows\CurrentVersion" : @"Software\AIPet-Test\"+Path.GetFileName(root);
        AppKey=hive+@"\Uninstall\AIPet";
        RunKey=hive+@"\Run";
    }

    // Windows가 알려주는 사용자 폴더를 읽는다.
    static string Folder(Environment.SpecialFolder name) { return Environment.GetFolderPath(name); }
}

// 설치 화면에서 고른 내용
sealed class Choice {
    public string Folder, Import;
    public bool StartMenu=true, Desktop=true, Login;
}

// 화면과 무관하게 설치, 업데이트, 복구와 제거를 처리한다. 바꾸기 전에 모두 검사하고 실패하면 되돌린다.
sealed class Installer {
    const string Pending="AIPet.pending";
    const string List="AIPet.files", Mark="AIPet.version", Kept="AIPet.snapshot", Mode="AIPet.mode", Exe="AIPet.exe";
    public readonly Places Places;
    public readonly string Version;
    public bool RegistrationFailed { get; private set; }
    readonly Action<string> report;

    // 이 실행 파일에 담긴 버전과 진행 안내를 받을 곳을 준비한다.
    public Installer(Places places,Action<string> progress) {
        Places=places;
        report=progress;
        Version=Resource("version");
    }

    // 설치할 프로그램 파일을 담고 있는지 확인한다. 없으면 제거용 실행 파일이다.
    public static bool HasPayload { get { return Assembly.GetExecutingAssembly().GetManifestResourceNames().Contains("payload"); } }

    // 실행 파일에 넣어 둔 짧은 글을 읽는다.
    static string Resource(string name) {
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream(name)) {
            if(stream==null) return "";
            using(var reader=new StreamReader(stream,Encoding.UTF8)) return reader.ReadToEnd().Trim();
        }
    }

    // Windows에 등록된 설치 위치를 읽는다.
    public string Registered() {
        using(var key=Registry.CurrentUser.OpenSubKey(Places.AppKey)) return key==null ? null : key.GetValue("InstallLocation") as string;
    }

    // 설치판 폴더인지 확인한다. 포터블판이나 관계없는 폴더를 지우거나 바꾸지 않게 한다.
    public static bool Owned(string folder) {
        string mode=Path.Combine(folder,Mode);
        return File.Exists(mode) && File.Exists(Path.Combine(folder,List)) && File.ReadAllText(mode).Trim()=="installed";
    }

    // 폴더에 설치된 버전을 읽는다.
    public static string VersionOf(string folder) {
        string file=Path.Combine(folder,Mark);
        return File.Exists(file) ? File.ReadAllText(file).Trim() : "";
    }

    // 업데이트 직전 버전을 보관하는 폴더
    public static string Previous(string folder) { return folder+".previous"; }

    // 저장된 대화가 있는지 확인한다.
    public bool HasData { get { return File.Exists(Path.Combine(Places.Data,"ra_free.db")); } }

    // 현재 바로가기와 자동 시작 상태를 읽어 업데이트 뒤에도 유지한다.
    public Choice Current(string folder) {
        string exe=Path.Combine(folder,Exe);
        using(var run=Registry.CurrentUser.OpenSubKey(Places.RunKey))
            return new Choice { Folder=folder,StartMenu=Same(Shortcut.Target(Places.StartLink),exe),Desktop=Same(Shortcut.Target(Places.DesktopLink),exe),
                Login=run!=null && Same(run.GetValue("AIPet") as string,"\""+exe+"\"") };
    }

    // 대소문자를 무시하고 경로를 비교한다.
    static bool Same(string a,string b) { return String.Equals(a,b,StringComparison.OrdinalIgnoreCase); }

    // 폴더가 다른 폴더의 안쪽이거나 같은지 확인한다.
    static bool Inside(string path,string folder) {
        return (path.TrimEnd('\\')+"\\").StartsWith(folder.TrimEnd('\\')+"\\",StringComparison.OrdinalIgnoreCase);
    }

    // 사용자가 입력한 설치 위치를 정리하고 위험한 위치는 거절한다.
    string Checked(string folder) {
        string full;
        try {
            if(String.IsNullOrWhiteSpace(folder) || !Path.IsPathRooted(folder)) throw new ArgumentException();
            full=Path.GetFullPath(folder.Trim()).TrimEnd('\\');
        } catch(Exception) { throw new SetupError("설치 위치를 드라이브 이름부터 입력하세요."); }
        if(full.Length<=3 || full.StartsWith(@"\\")) throw new SetupError("드라이브 바로 아래나 네트워크 위치에는 설치할 수 없습니다. 하위 폴더를 고르세요.");
        if(full.Length>120) throw new SetupError("설치 위치의 경로가 너무 깁니다. 더 짧은 위치를 고르세요.");
        if(Inside(full,Places.Data) || Inside(Places.Data,full)) throw new SetupError("대화를 저장하는 폴더와 다른 위치를 고르세요.");
        if(File.Exists(full) || Directory.Exists(full) && !Owned(full) && Directory.EnumerateFileSystemEntries(full).Any())
            throw new SetupError("다른 파일이 들어 있는 폴더입니다. 비어 있는 폴더를 고르세요.");
        return full;
    }

    // 폴더 안의 AIPet이나 내장 Python이 실행 중인지 확인한다.
    static bool Running(string folder) {
        bool found=false;
        foreach(string name in new[]{"AIPet","python","ollama","llama-server","AIPet-Uninstall"}) foreach(var process in Process.GetProcessesByName(name)) using(process) {
            try { if(process.Id!=Process.GetCurrentProcess().Id && Inside(process.MainModule.FileName,folder)) found=true; }
            catch(Exception) { /* 권한이 없거나 방금 끝난 프로세스는 이 사용자의 설치판이 아니다. */ }
        }
        return found;
    }

    // 실행 중이면 정상 종료를 요청한다. 답변이나 저장 중이면 강제로 끝내지 않고 중단한다.
    void Quiet(string folder) {
        if(!Running(folder)) return;
        report("실행 중인 AIPet을 종료하는 중…");
        try {
            using(var quit=EventWaitHandle.OpenExisting(@"Local\AIPet-Quit-"+Places.Data.ToLowerInvariant().Replace('\\','/'))) quit.Set();
        } catch(WaitHandleCannotBeOpenedException) {} catch(UnauthorizedAccessException) {}
        for(int i=0;i<60;i++) {
            if(!Running(folder)) return;
            Thread.Sleep(250);
        }
        throw new SetupError("AIPet이 답변이나 작업을 진행 중입니다. 끝난 뒤 다시 시도하거나 AIPet을 직접 종료하세요.");
    }

    // 검사 프로그램이 잠시 파일을 잡고 있을 수 있으므로 짧게 다시 시도한다.
    static void Move(string from,string to) {
        for(int i=0;;i++) {
            try { Directory.Move(from,to); return; }
            catch(IOException) { if(i==12) throw new SetupError("폴더를 바꿀 수 없습니다. 열려 있는 파일이나 창을 닫고 다시 시도하세요.\n"+from); }
            catch(UnauthorizedAccessException) { if(i==12) throw new SetupError("폴더를 바꿀 권한이 없거나 사용 중입니다.\n"+from); }
            Thread.Sleep(250);
        }
    }

    // 새 버전의 파일을 해시로 확인하고 임시 폴더에 푼다. 설치한 파일 목록도 남긴다.
    void Unpack(string folder) {
        report("프로그램 파일을 푸는 중…");
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("payload")) {
            using(var hash=SHA256.Create())
                if(BitConverter.ToString(hash.ComputeHash(stream)).Replace("-","")!=Resource("digest").ToUpperInvariant())
                    throw new SetupError("설치 파일이 손상됐습니다. 설치 파일을 다시 받으세요.");
            stream.Position=0;
            using(var zip=new ZipArchive(stream,ZipArchiveMode.Read)) {
                long size=zip.Entries.Sum(x=>x.Length);
                Space(folder,size+50000000);
                var names=new List<string>();
                foreach(var entry in zip.Entries) {
                    string name=entry.FullName.Substring(entry.FullName.IndexOf('/')+1).Replace('/','\\');
                    string place=Path.GetFullPath(Path.Combine(folder,name));
                    if(name.Length==0 || !Inside(place,folder)) throw new SetupError("설치 파일의 내용이 올바르지 않습니다.");
                    Directory.CreateDirectory(Path.GetDirectoryName(place));
                    entry.ExtractToFile(place);
                    names.Add(name);
                }
                names.AddRange(new[]{Mark,Kept,List,Pending});
                File.WriteAllText(Path.Combine(folder,Mark),Version);
                File.WriteAllLines(Path.Combine(folder,List),names,new UTF8Encoding(false));
            }
        }
    }

    // 필요한 공간이 없으면 아무것도 바꾸기 전에 알린다.
    public static void Space(string folder,long need) {
        long free=new DriveInfo(Path.GetPathRoot(folder)).AvailableFreeSpace;
        if(free<need) throw new SetupError(Path.GetPathRoot(folder)+" 드라이브의 공간이 부족합니다. "+Megabytes(need)+"가 필요하지만 "+Megabytes(free)+"만 남았습니다.");
    }

    // 용량을 MB 단위로 표시한다.
    public static string Megabytes(long size) { return (size/1000000.0).ToString("#,0")+" MB"; }

    // 목록에 있는 파일만 지우고 사용자가 넣은 파일은 남긴다.
    static void Erase(string folder) {
        if(!Directory.Exists(folder)) return;
        string list=Path.Combine(folder,List);
        var folders=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach(string name in File.Exists(list) ? File.ReadAllLines(list) : new string[0]) {
            string file=Path.GetFullPath(Path.Combine(folder,name));
            if(!Inside(file,folder) || Same(name,List)) continue;
            if(File.Exists(file)) { File.SetAttributes(file,FileAttributes.Normal); File.Delete(file); }
            for(string parent=Path.GetDirectoryName(file);parent.Length>folder.Length;parent=Path.GetDirectoryName(parent)) folders.Add(parent);
        }
        foreach(string path in folders.OrderByDescending(x=>x.Length)) {
            string cache=Path.Combine(path,"__pycache__");
            if(Directory.Exists(cache)) {
                foreach(string file in Directory.GetFiles(cache,"*.pyc")) File.Delete(file);
                if(!Directory.EnumerateFileSystemEntries(cache).Any()) Directory.Delete(cache);
            }
            if(Directory.Exists(path) && !Directory.EnumerateFileSystemEntries(path).Any()) Directory.Delete(path);
        }
        if(File.Exists(list)) File.Delete(list);
        if(!Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
    }

    // 이전 보관본이나 풀다 만 폴더를 치운다. 모르는 파일이 남으면 이름을 바꿔 보존한다.
    static void Clear(string folder) {
        Erase(folder);
        if(Directory.Exists(folder)) Move(folder,folder+"-"+DateTime.Now.ToString("yyyyMMddHHmmss"));
    }

    // 지정한 폴더의 내장 Python으로 DB 작업을 하고 결과를 돌려준다. 실패하면 안내할 이유를 담는다.
    Dictionary<string,object> Data(string folder,string work,string argument,out int code) {
        var start=new ProcessStartInfo(Path.Combine(folder,@"runtime\python.exe"),"-X utf8 -B -m ra_free.maintenance "+work+(argument==null ? "" : " \""+argument+"\"")) {
            WorkingDirectory=Path.Combine(folder,"app"),UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8
        };
        start.EnvironmentVariables["RA_DATA_DIR"]=Places.Data;
        using(var child=Process.Start(start)) {
            var drain=child.StandardError.BaseStream.CopyToAsync(Stream.Null);
            string output=child.StandardOutput.ReadToEnd();
            child.WaitForExit();
            code=child.ExitCode;
            try { return new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(output) ?? new Dictionary<string,object>(); }
            catch(ArgumentException) { return new Dictionary<string,object>(); }
        }
    }

    // DB 작업이 실패하면 설치를 멈춘다.
    Dictionary<string,object> Data(string folder,string work,string argument=null) {
        int code;
        var result=Data(folder,work,argument,out code);
        if(code!=0) throw new SetupError(result.ContainsKey("error") ? (string)result["error"] : "데이터 확인에 실패했습니다.");
        return result;
    }

    // 새로 푼 프로그램의 화면과 구성 파일이 이 PC에서 열리는지 확인한다.
    void Probe(string folder) {
        report("새 프로그램을 검사하는 중…");
        var start=new ProcessStartInfo(Path.Combine(folder,Exe),"--check") { UseShellExecute=false,WorkingDirectory=folder };
        start.EnvironmentVariables["AIPET_DATA_DIR"]=Places.Data;
        using(var child=Process.Start(start)) {
            if(!child.WaitForExit(60000)) { child.Kill(); throw new SetupError("새 프로그램이 응답하지 않아 설치를 멈췄습니다."); }
            if(child.ExitCode!=0) throw new SetupError("새 프로그램이 이 PC에서 열리지 않아 설치를 멈췄습니다.");
        }
    }

    // 교체 직전 새 폴더에 복구 정보를 기록한다. 정상 검사 후 마지막으로 지운다.
    void Journal(string fresh,string target,string snapshot,Dictionary<string,object> before,Dictionary<string,object> trial) {
        string json=new JavaScriptSerializer().Serialize(new {
            fromVersion=VersionOf(target), toVersion=Version,
            schemaBefore=before==null ? null : before["revision"],
            schemaAfter=trial==null ? null : trial["head"],
            backup=snapshot==null ? "" : Path.GetFileName(snapshot)
        });
        if(snapshot!=null) File.WriteAllText(Path.Combine(snapshot,"versions.json"),json);
        using(var stream=new FileStream(Path.Combine(fresh,Pending),FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
            byte[] bytes=Encoding.UTF8.GetBytes(json);
            stream.Write(bytes,0,bytes.Length);
            stream.Flush(true);
        }
    }

    // 설치가 끊긴 상태에서는 원본 백업을 확인할 때까지 보관 폴더를 덮어쓰지 않는다.
    void Recover(string target,string previous,string fresh) {
        string journal=Path.Combine(target,Pending);
        if(!File.Exists(journal)) return;
        if(!Owned(target) || !Owned(previous)) throw new SetupError("복구할 이전 프로그램을 찾지 못했습니다. 보관 폴더를 확인하세요.");
        Quiet(target);
        string text=File.ReadAllText(journal);
        var data=new JavaScriptSerializer().Deserialize<Dictionary<string,string>>(text);
        if(data["fromVersion"]!=VersionOf(previous) || data["toVersion"]!=VersionOf(target))
            throw new SetupError("복구 기록과 설치된 버전이 다릅니다. 보관 폴더를 유지합니다.");
        string snapshot=null, name=data["backup"];
        if(name!="") {
            if(!name.StartsWith("update-") || name!=Path.GetFileName(name) || name.IndexOfAny(Path.GetInvalidFileNameChars())>=0)
                throw new SetupError("업데이트 백업 이름을 확인하세요.");
            snapshot=Path.Combine(Places.Data,"backups",name);
            if(!File.Exists(Path.Combine(snapshot,"ra_free.db")) ||
               File.ReadAllText(Path.Combine(snapshot,"versions.json"))!=text)
                throw new SetupError("업데이트 백업이 없거나 일치하지 않습니다.");
        }
        report("중단된 업데이트를 복구하고 있습니다…");
        Clear(fresh);
        Undo(target,previous,fresh,true,snapshot);
        Clear(fresh);
    }

    // 새로 설치하거나 업데이트한다. 폴더를 바꾸기 전의 실패는 기존 설치에 영향을 주지 않는다.
    public string Install(Choice choice) {
        string old=Registered(), target=Checked(choice.Folder), previous=Previous(target), fresh=target+".new";
        // 교체 도중 전원이 꺼져 프로그램 폴더만 없어진 경우 이전 버전부터 되살린다.
        if(!Directory.Exists(target) && Directory.Exists(previous) && Owned(previous)) Move(previous,target);
        if(old!=null && !Same(old.TrimEnd('\\'),target) && Owned(old))
            throw new SetupError("이미 다른 위치에 설치되어 있습니다. 먼저 제거하거나 같은 위치를 사용하세요.\n"+old);
        Recover(target,previous,fresh);
        bool update=Owned(target);
        Version now, next;
        if(update && System.Version.TryParse(VersionOf(target),out now) && System.Version.TryParse(Version,out next) && now>next)
            throw new SetupError("더 새로운 버전("+now+")이 설치되어 있습니다.");
        string source=choice.Import==null ? null : Portable(choice.Import);
        if(source!=null && HasData) throw new SetupError("이 PC에 저장된 대화가 이미 있어 포터블판을 가져올 수 없습니다.");
        if(source!=null && Running(Path.GetDirectoryName(source))) throw new SetupError("포터블판 AIPet이 실행 중입니다. 종료한 뒤 다시 시도하세요.");
        string snapshot=null, moved="";
        Dictionary<string,object> before=null,trial=null;
        bool created=!Directory.Exists(Places.Data), swapped=false;
        try {
            Clear(fresh);
            Directory.CreateDirectory(fresh);
            Unpack(fresh);
            Probe(fresh);
            if(update) Quiet(target);
            if(HasData) {
                report("대화 기록을 시험 변환하는 중…");
                long size=new FileInfo(Path.Combine(Places.Data,"ra_free.db")).Length;
                Space(Places.Data,size*3+50000000);
                before=Data(fresh,"check");
                trial=Data(fresh,"trial");
                report("대화 기록과 설정을 백업하는 중…");
                snapshot=(string)Data(fresh,"snapshot")["folder"];
            }
            report("프로그램을 교체하는 중…");
            if(update) {
                Journal(fresh,target,snapshot,before,trial);
                Clear(previous);
                Move(target,previous);
                try {
                    if(snapshot!=null) File.WriteAllText(Path.Combine(previous,Kept),snapshot);
                } catch { Move(previous,target); throw; }
            } else if(Directory.Exists(target)) Directory.Delete(target);
            try { Move(fresh,target); } catch(SetupError) { if(update) Move(previous,target); throw; }
            swapped=true;
            if(source!=null) {
                report("포터블판의 대화를 가져오는 중…");
                var rows=Data(target,"take",source);
                moved="\n가져온 내용: 대화 "+rows["sessions"]+"개, 메시지 "+rows["messages"]+"개, 기억 "+rows["memories"]+"개, 프로젝트 "+rows["projects"]+"개"+(true.Equals(rows["models"]) ? ", AI 모델" : "");
            }
            if(HasData) {
                Data(target,"upgrade");
                var checkedDB=Data(target,"check");
                if(!Object.Equals(checkedDB["revision"],checkedDB["head"]) ||
                   (trial!=null && !Object.Equals(checkedDB["revision"],trial["head"])))
                    throw new SetupError("시험한 DB 구조와 적용 결과가 다릅니다.");
            }
            if(update) {
                Probe(target);
                File.Delete(Path.Combine(target,Pending));
            }
        } catch(Exception ex) {
            if(swapped) Undo(target,previous,fresh,update,snapshot);
            try { Clear(fresh); } catch(Exception) { /* 다음 설치 때 다시 정리한다. */ }
            if(created && Directory.Exists(Places.Data) && !Directory.EnumerateFileSystemEntries(Places.Data).Any()) Directory.Delete(Places.Data);
            if(ex is SetupError) throw;
            if(ex is UnauthorizedAccessException) throw new SetupError("이 위치에 저장할 권한이 없습니다. 다른 폴더를 고르세요.");
            throw new SetupError("설치 중 문제가 생겨 이전 상태로 되돌렸습니다. ("+ex.GetType().Name+")");
        }
        report("바로가기와 제거 정보를 등록하는 중…");
        try { Register(target,choice); }
        catch(Exception ex) {
            RegistrationFailed=true;
            return "프로그램 파일은 설치했지만 Windows 등록이 끝나지 않았습니다. 계정 권한을 확인하고 같은 위치에 다시 설치하세요. ("+ex.GetType().Name+")"+moved;
        }
        return (update ? Version+" 버전으로 업데이트했습니다." : "AIPet을 설치했습니다.")+moved;
    }

    // 교체 뒤 실패하면 프로그램과 DB를 업데이트 전으로 돌린다.
    void Undo(string target,string previous,string fresh,bool update,string snapshot) {
        report("이전 버전으로 되돌리는 중…");
        if(update && snapshot!=null) {
            // 스키마가 같아도 실패한 작업이 내용을 바꿨을 수 있다.
            Data(previous,"restore",snapshot);
            Data(previous,"check");
        }
        Move(target,fresh);
        if(update) Move(previous,target);
    }

    // 고른 폴더에서 포터블판의 data 위치를 찾는다.
    public static string Portable(string folder) {
        foreach(string path in new[]{Path.Combine(folder,"data"),folder})
            if(File.Exists(Path.Combine(path,"ra_free.db")) && File.Exists(Path.Combine(Path.GetDirectoryName(path),Mode))) return path;
        throw new SetupError("포터블판 폴더가 아니거나 저장된 대화가 없습니다. AIPet.exe와 data가 함께 있는 폴더를 고르세요.");
    }

    // 바로가기, 자동 시작과 Windows 앱 목록을 선택에 맞춘다.
    void Register(string target,Choice choice) {
        string exe=Path.Combine(target,Exe), remove="\""+Path.Combine(target,"AIPet-Uninstall.exe")+"\""+(Places.Root==null ? "" : " \"/root="+Places.Root+"\"");
        Link(Places.StartLink,exe,choice.StartMenu);
        Link(Places.DesktopLink,exe,choice.Desktop);
        using(var key=Registry.CurrentUser.CreateSubKey(Places.RunKey)) {
            if(choice.Login) key.SetValue("AIPet","\""+exe+"\"");
            else if(Same(key.GetValue("AIPet") as string,"\""+exe+"\"")) key.DeleteValue("AIPet",false);
        }
        long size=File.ReadAllLines(Path.Combine(target,List)).Select(x=>new FileInfo(Path.Combine(target,x))).Where(x=>x.Exists).Sum(x=>x.Length);
        using(var key=Registry.CurrentUser.CreateSubKey(Places.AppKey)) {
            key.SetValue("DisplayName","AIPet");
            key.SetValue("DisplayVersion",VersionOf(target));
            key.SetValue("DisplayIcon",exe);
            key.SetValue("Publisher","RA-Free");
            key.SetValue("InstallLocation",target);
            key.SetValue("UninstallString",remove);
            key.SetValue("QuietUninstallString",remove+" /uninstall /silent");
            key.SetValue("EstimatedSize",(int)(size/1024),RegistryValueKind.DWord);
            key.SetValue("NoModify",1,RegistryValueKind.DWord);
            key.SetValue("NoRepair",1,RegistryValueKind.DWord);
        }
    }

    // 바로가기를 만들거나 이 설치판을 가리키는 것만 지운다.
    static void Link(string file,string exe,bool wanted) {
        if(wanted) Shortcut.Create(file,exe);
        else if(Same(Shortcut.Target(file),exe)) File.Delete(file);
    }

    // 보관한 이전 버전이 현재 대화를 읽을 수 있는지 확인한다. 읽지 못하면 업데이트 전 대화로 돌아가야 한다.
    public bool BackNeedsRestore(string target) {
        int code;
        if(!HasData) return false;
        Data(Previous(target),"check",null,out code);
        return code!=0;
    }

    // 보관한 이전 버전과 자리를 바꾼다. 지금 버전은 보관본으로 남는다.
    public string Back(string target) {
        string previous=Previous(target), hold=target+".swap", note=Path.Combine(previous,Kept);
        if(!Owned(previous)) throw new SetupError("보관된 이전 버전이 없습니다.");
        // 복구 기록이 보관본에 남으면 나중에 옛 백업으로 새 대화를 덮어쓸 수 있다.
        if(File.Exists(Path.Combine(target,Pending)) || File.Exists(Path.Combine(previous,Pending)))
            throw new SetupError("업데이트가 중간에 멈춘 상태입니다. 설치 파일을 다시 실행해 먼저 복구하세요.");
        Quiet(target);
        bool restore=BackNeedsRestore(target);
        string snapshot=File.Exists(note) ? File.ReadAllText(note).Trim() : "";
        if(restore && !File.Exists(Path.Combine(snapshot,"ra_free.db"))) throw new SetupError("이전 버전에 맞는 대화 백업이 없어 되돌리지 않았습니다.");
        var choice=Current(target);
        report("이전 버전으로 바꾸는 중…");
        Move(target,hold);
        try { Move(previous,target); } catch(SetupError) { Move(hold,target); throw; }
        try {
            if(restore) { report("업데이트 전 대화를 복원하는 중…"); Data(target,"restore",snapshot); }
        } catch(SetupError) { Move(target,previous); Move(hold,target); throw; }
        Move(hold,previous);
        Register(target,choice);
        return VersionOf(target)+" 버전으로 되돌렸습니다."+(restore ? "\n되돌리기 전 대화는 데이터 폴더의 backups에 보관했습니다." : "");
    }

    // 대화, 설정, 스킨, 로그, 백업과 내장 엔진으로 받은 모델처럼 AIPet이 만든 항목만 고른다.
    IEnumerable<string> Personal() {
        if(!Directory.Exists(Places.Data)) return new string[0];
        return Directory.EnumerateFileSystemEntries(Places.Data).Where(x=>{
            string name=Path.GetFileName(x).ToLowerInvariant();
            return name.StartsWith("ra_free.db") || name.StartsWith("aipet-") || name.StartsWith("restore-") || name.StartsWith("trial-") || name==".env" || name=="skins" || name=="logs" || name=="backups" || name=="models" || name=="ollama" || name=="updates" || name=="update-checked.txt";
        }).ToArray();
    }

    // 삭제할 사용자 데이터의 용량을 계산한다.
    public long PersonalSize() {
        return Personal().Sum(x=>File.Exists(x) ? new FileInfo(x).Length : new DirectoryInfo(x).EnumerateFiles("*",SearchOption.AllDirectories).Sum(y=>y.Length));
    }

    // 프로그램과 등록 정보를 지운다. 사용자 데이터는 명시적으로 고른 경우에만 지운다.
    public string Remove(string target,bool purge) {
        if(!Owned(target)) throw new SetupError("설치된 AIPet을 찾을 수 없습니다.");
        Quiet(target);
        report("프로그램을 제거하는 중…");
        // 사용 중인 파일이 있으면 일부만 지워지지 않도록 먼저 이름을 바꿔 본다.
        string gone=target+".removed";
        Clear(gone);
        Move(target,gone);
        string exe=Path.Combine(target,Exe);
        foreach(string link in new[]{Places.StartLink,Places.DesktopLink}) Link(link,exe,false);
        using(var key=Registry.CurrentUser.OpenSubKey(Places.RunKey,true))
            if(key!=null && Same(key.GetValue("AIPet") as string,"\""+exe+"\"")) key.DeleteValue("AIPet",false);
        Registry.CurrentUser.DeleteSubKeyTree(Places.AppKey,false);
        Erase(gone);
        if(Owned(Previous(target))) Erase(Previous(target));
        string left=Directory.Exists(gone) ? "\n직접 넣은 파일은 남겨 두었습니다: "+gone : "";
        if(!purge) return "AIPet을 제거했습니다. 대화와 설정은 남아 있어 다시 설치하면 이어집니다."+left;
        report("대화와 설정을 삭제하는 중…");
        foreach(string item in Personal()) if(File.Exists(item)) File.Delete(item); else Directory.Delete(item,true);
        if(Directory.Exists(Places.Data) && !Directory.EnumerateFileSystemEntries(Places.Data).Any()) Directory.Delete(Places.Data);
        return "AIPet과 저장된 대화, 설정을 모두 삭제했습니다."+left;
    }
}

// 설치와 제거 화면. 작업은 Installer에 맡기고 결과만 표시한다.
sealed class SetupWindow : Window {
    readonly FrameworkElement view;
    readonly Installer installer;
    readonly string target;
    readonly bool installing;
    bool busy, done;

    // 이름으로 화면 요소를 찾는다.
    T Find<T>(string name) where T : class { return (T)view.FindName(name); }

    // 설치 상태에 맞는 안내와 선택 항목을 표시한다.
    public SetupWindow(Places places,string folder,bool install) {
        installing=install;
        installer=new Installer(places,text=>Dispatcher.BeginInvoke(new Action(()=>Find<TextBlock>("Status").Text=text)));
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Setup.xaml")) view=(FrameworkElement)XamlReader.Load(stream);
        Content=view;
        SizeToContent=SizeToContent.WidthAndHeight;
        ResizeMode=ResizeMode.CanMinimize;
        WindowStartupLocation=WindowStartupLocation.CenterScreen;
        string found=folder ?? installer.Registered();
        target=found ?? places.Program;
        Title=(install ? "AIPet 설치 · " : "AIPet 제거 · ")+installer.Version;
        Find<UIElement>("InstallPage").Visibility=install ? Visibility.Visible : Visibility.Collapsed;
        Find<UIElement>("RemovePage").Visibility=install ? Visibility.Collapsed : Visibility.Visible;
        if(install) ShowInstall(places); else ShowRemove(places);
        Find<Button>("Main").Click+=async (s,e)=>await Work();
        Find<Button>("Leave").Click+=(s,e)=>Close();
        Closing+=(s,e)=>e.Cancel=busy;
    }

    // 처음 설치인지 업데이트인지 알리고 기존 선택을 채운다.
    void ShowInstall(Places places) {
        bool update=Directory.Exists(target) && Installer.Owned(target);
        string now=update ? Installer.VersionOf(target) : "";
        var choice=update ? installer.Current(target) : new Choice();
        Find<TextBlock>("Heading").Text=!update ? "AIPet "+installer.Version+" 설치" : now==installer.Version ? "AIPet 다시 설치" : "AIPet 업데이트";
        Find<TextBlock>("Lead").Text=!update ? "관리자 권한 없이 지금 로그인한 사용자에게만 설치합니다."
            : (now==installer.Version ? "설치된 "+now+" 버전의 파일을 새로 놓습니다." : now+" → "+installer.Version+" ·")+" 대화와 설정은 유지하고 바꾸기 전에 백업합니다.";
        Find<TextBox>("Folder").Text=target;
        Find<TextBox>("Folder").IsReadOnly=update;
        Find<Button>("Browse").IsEnabled=!update;
        Find<Button>("Browse").Click+=(s,e)=>Pick("Folder","AIPet을 설치할 위치를 고르세요. 그 안에 AIPet 폴더를 만듭니다.",true);
        Find<TextBlock>("DataNote").Text="대화와 설정은 "+places.Data+"에 따로 저장합니다."+(!update && installer.HasData ? " 이전에 남겨 둔 대화가 있어 이어서 사용합니다." : "");
        Find<CheckBox>("StartMenu").IsChecked=choice.StartMenu;
        Find<CheckBox>("Desktop").IsChecked=choice.Desktop;
        Find<CheckBox>("Login").IsChecked=choice.Login;
        Find<UIElement>("ImportCard").Visibility=installer.HasData ? Visibility.Collapsed : Visibility.Visible;
        var import=Find<CheckBox>("Import");
        import.Click+=(s,e)=>Find<UIElement>("ImportRow").IsEnabled=import.IsChecked==true;
        Find<Button>("ImportBrowse").Click+=(s,e)=>Pick("ImportFolder","AIPet.exe와 data가 있는 포터블판 폴더를 고르세요.",false);
        Find<Button>("Main").Content=update ? "업데이트" : "설치";
        if(update && now==installer.Version) Find<Button>("Main").Content="다시 설치";
    }

    // 제거 방법을 고르게 하고 기본은 데이터를 남기는 쪽으로 둔다.
    void ShowRemove(Places places) {
        string old=Installer.Previous(target);
        bool back=Directory.Exists(old) && Installer.Owned(old);
        Find<TextBlock>("Heading").Text="AIPet 제거";
        Find<TextBlock>("Lead").Text="설치 위치: "+target;
        Find<RadioButton>("Back").Visibility=back ? Visibility.Visible : Visibility.Collapsed;
        if(back) Find<RadioButton>("Back").Content="제거하지 않고 "+Installer.VersionOf(old)+" 버전으로 되돌리기";
        Find<RadioButton>("Keep").IsChecked=true;
        long size=installer.PersonalSize();
        Find<RadioButton>("Purge").Content="대화와 설정까지 모두 삭제하기 ("+Installer.Megabytes(size)+")";
        Find<TextBlock>("RemoveNote").Text="데이터 위치: "+places.Data+"\n모두 삭제하면 대화, 기억, 스킨, 로그, 파일 되돌리기용 백업과 AIPet이 받은 AI 모델까지 지웁니다. 등록했던 프로젝트 폴더와 따로 설치한 Ollama는 지우지 않습니다.";
        Find<Button>("Main").Content="계속";
    }

    // 폴더를 고른다. 설치 위치는 다른 파일과 섞이지 않게 AIPet 폴더를 붙인다.
    void Pick(string box,string text,bool own) {
        using(var dialog=new Forms.FolderBrowserDialog { Description=text }) {
            if(dialog.ShowDialog()!=Forms.DialogResult.OK) return;
            string path=dialog.SelectedPath;
            Find<TextBox>(box).Text=own && !Path.GetFileName(path).Equals("AIPet",StringComparison.OrdinalIgnoreCase) ? Path.Combine(path,"AIPet") : path;
        }
    }

    // 고른 작업을 확인받아 실행하고 실패하면 고쳐서 다시 시도할 수 있게 한다.
    async Task Work() {
        if(busy) return;
        if(done) { Launch(); Close(); return; }
        Func<string> job;
        if(installing) {
            var choice=new Choice { Folder=Find<TextBox>("Folder").Text,StartMenu=Find<CheckBox>("StartMenu").IsChecked==true,
                Desktop=Find<CheckBox>("Desktop").IsChecked==true,Login=Find<CheckBox>("Login").IsChecked==true };
            if(!installer.HasData && Find<CheckBox>("Import").IsChecked==true) choice.Import=Find<TextBox>("ImportFolder").Text;
            job=()=>installer.Install(choice);
        } else if(Find<RadioButton>("Back").IsChecked==true) {
            bool restore;
            try { restore=await Task.Run(()=>installer.BackNeedsRestore(target)); }
            catch(Exception ex) { Fail(ex); return; }
            if(restore && MessageBox.Show(this,"이전 버전은 지금의 대화 기록을 읽을 수 없습니다.\n업데이트 전 대화로 돌아가며, 그 뒤에 나눈 대화는 백업 폴더에만 남습니다. 계속할까요?",
                Title,MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            job=()=>installer.Back(target);
        } else {
            bool purge=Find<RadioButton>("Purge").IsChecked==true;
            if(purge && MessageBox.Show(this,"대화, 기억, 설정, 백업과 AIPet이 받은 AI 모델을 모두 삭제합니다. 되돌릴 수 없습니다. 계속할까요?",
                Title,MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            job=()=>installer.Remove(target,purge);
        }
        Lock(true);
        try {
            string text=await Task.Run(job);
            Lock(false);
            done=installing;
            Finish(text);
        } catch(Exception ex) { Lock(false); Fail(ex); }
    }

    // 작업 중에는 입력과 창 닫기를 막는다.
    void Lock(bool on) {
        busy=on;
        Find<UIElement>("InstallPage").IsEnabled=Find<UIElement>("RemovePage").IsEnabled=!on;
        Find<Button>("Main").IsEnabled=Find<Button>("Leave").IsEnabled=!on;
        Find<UIElement>("Bar").Visibility=on ? Visibility.Visible : Visibility.Hidden;
    }

    // 결과를 보여주고 다음에 누를 버튼만 남긴다.
    void Finish(string text) {
        Find<UIElement>("InstallPage").Visibility=Find<UIElement>("RemovePage").Visibility=Visibility.Collapsed;
        Find<UIElement>("Lead").Visibility=Visibility.Collapsed;
        Find<TextBlock>("Heading").Text=installer.RegistrationFailed ? "Windows 등록 실패" : "완료";
        Dispatcher.BeginInvoke(new Action(()=>Find<TextBlock>("Status").Text=text));
        Find<Button>("Main").Content="AIPet 실행";
        Find<Button>("Main").Visibility=done ? Visibility.Visible : Visibility.Collapsed;
        Find<Button>("Leave").Content="닫기";
    }

    // 알려진 이유는 그대로, 나머지는 종류만 보여준다.
    void Fail(Exception ex) {
        string text=ex is SetupError ? ex.Message : "작업에 실패했습니다. ("+ex.GetType().Name+")";
        Dispatcher.BeginInvoke(new Action(()=>Find<TextBlock>("Status").Text=text));
    }

    // 설치한 AIPet을 시작한다.
    void Launch() {
        string folder=installer.Registered() ?? Find<TextBox>("Folder").Text;
        try { using(Process.Start(new ProcessStartInfo(Path.Combine(folder,"AIPet.exe")) { UseShellExecute=true,WorkingDirectory=folder })) {} }
        catch(Exception) { MessageBox.Show(this,"AIPet을 시작하지 못했습니다. 시작 메뉴에서 실행하세요.",Title); }
    }
}

// 명령줄을 해석해 화면 또는 무인 작업을 시작한다.
static class Setup {
    // /이름=값 형식의 옵션을 읽는다.
    static string Option(string[] args,string name) {
        return args.Where(x=>x.StartsWith("/"+name+"=",StringComparison.OrdinalIgnoreCase)).Select(x=>x.Substring(name.Length+2)).FirstOrDefault();
    }

    // 제거 중인 폴더에서 실행 중이면 그 폴더를 바꿀 수 없으므로 임시 폴더의 사본으로 다시 시작한다.
    static bool Relocate(string[] args,string folder) {
        foreach(string file in Directory.GetFiles(Path.GetTempPath(),"AIPet-Uninstall-*.exe")) try { File.Delete(file); } catch(Exception) {}
        string self=Assembly.GetExecutingAssembly().Location, copy=Path.Combine(Path.GetTempPath(),"AIPet-Uninstall-"+Guid.NewGuid().ToString("N")+".exe");
        if(!String.Equals(Path.GetDirectoryName(self),folder,StringComparison.OrdinalIgnoreCase)) return false;
        try { Installer.Space(Path.GetTempPath(),new FileInfo(self).Length+1000000); }
        catch(SetupError ex) {
            if(!args.Contains("/silent")) MessageBox.Show(ex.Message,"AIPet");
            Environment.Exit(1);
        }
        File.Copy(self,copy);
        string line=String.Join(" ",args.Concat(new[]{"/dir="+folder}).Select(x=>"\""+x+"\""));
        using(Process.Start(new ProcessStartInfo(copy,line) { UseShellExecute=false,WorkingDirectory=Path.GetTempPath() })) {}
        return true;
    }

    // 한 번에 하나만 실행하고 무인 작업은 종료 코드와 기록 파일로 결과를 알린다.
    [STAThread]
    static int Main(string[] args) {
        bool silent=args.Contains("/silent"), install=Installer.HasPayload;
        string root=Option(args,"root"), folder=Option(args,"dir"), log=Option(args,"log");
        if(root!=null) root=Path.GetFullPath(root);
        var places=new Places(root);
        if(!install) {
            string home=Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            if(folder==null && Installer.Owned(home)) folder=home;
            if(folder!=null && Relocate(args.Where(x=>!x.StartsWith("/dir=")).ToArray(),folder)) return 0;
        }
        Environment.CurrentDirectory=Path.GetTempPath();
        bool first;
        using(var mutex=new Mutex(true,@"Local\AIPet-Setup"+(root==null ? "" : "-"+Path.GetFileName(root)),out first)) {
            // 임시 사본을 시작한 원래 프로세스는 곧 끝나므로 잠시 기다린다.
            if(!first && !mutex.WaitOne(3000)) {
                if(!silent) MessageBox.Show("AIPet 설치 또는 제거가 이미 실행 중입니다.","AIPet");
                return 4;
            }
            if(!silent) return new Application().Run(new SetupWindow(places,folder,install));
            string text;
            int code=0;
            try {
                var installer=new Installer(places,x=>{});
                string target=folder ?? installer.Registered() ?? places.Program;
                if(install) {
                    var choice=Installer.Owned(target) ? installer.Current(target) : new Choice();
                    choice.Folder=target;
                    choice.Import=Option(args,"import");
                    if(args.Contains("/autostart")) choice.Login=true;
                    if(args.Contains("/nodesktop")) choice.Desktop=false;
                    text=installer.Install(choice);
                    if(installer.RegistrationFailed) code=5;
                } else if(args.Contains("/rollback")) text=installer.Back(target);
                else if(args.Contains("/uninstall")) text=installer.Remove(target,args.Contains("/purge"));
                else throw new SetupError("/uninstall 또는 /rollback을 지정하세요.");
            } catch(SetupError ex) { text=ex.Message; code=1; }
            catch(Exception ex) { text="작업에 실패했습니다. ("+ex.GetType().Name+")"; code=1; }
            if(log!=null) File.WriteAllText(log,code+"\n"+text,new UTF8Encoding(false));
            return code;
        }
    }
}
