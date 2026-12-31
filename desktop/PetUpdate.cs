using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using Forms=System.Windows.Forms;

// 주소와 파일 이름은 목록에서 받지 않는다. 원격 목록은 빌드할 때 넣은 공개키로 검증한다.
public sealed class PetRelease {
    public string product, version, sha256, notes;
    public long size;
    public string FileName { get { return "AIPet-Setup-"+version+".exe"; } }
}

// 배포 목록 확인, 다운로드와 검증을 맡는다. 설치판에서만 동작한다.
static class PetUpdate {
    public static readonly Version Current=new Version(typeof(PetUpdate).Assembly.GetName().Version.ToString(3));
    static readonly string Preference=PetPaths.File("aipet-update.txt");
    static readonly string Disabled=PetPaths.File("aipet-no-update.txt");
    static readonly string Stamp=PetPaths.File("update-checked.txt");
    static readonly string[] Channel=ReadChannel();

    // 자동 확인이 켜져 있는지 알려준다.
    public static bool Enabled { get { return !File.Exists(Disabled); } }
    public static bool Fetching;
    public static event Action Changed;
    public static PetRelease Available;
    public static string Status="";

    // 빌드할 때 넣은 배포 주소와 공개키를 읽는다. 넣지 않았으면 빈 배열이다.
    static string[] ReadChannel() {
        using(var stream=typeof(PetUpdate).Assembly.GetManifestResourceStream("update-channel")) {
            if(stream==null) return new string[0];
            using(var input=new StreamReader(stream)) return input.ReadToEnd().Trim().Split('\n');
        }
    }

    // 기본 배포 주소가 들어 있는 빌드인지 알려준다.
    public static bool HasChannel { get { return Channel.Length==2; } }

    // 사용자가 고른 로컬 폴더를 먼저 쓰고 없으면 기본 배포 주소를 쓴다.
    public static string Source {
        get {
            if(File.Exists(Preference)) {
                string folder=File.ReadAllText(Preference).Trim();
                if(!Regex.IsMatch(folder,@"^[a-zA-Z]:\\")) throw new InvalidDataException("로컬 배포 폴더를 다시 선택하세요.");
                return folder;
            }
            return Channel.Length==2 ? Channel[0].Trim() : "";
        }
    }

    // 배포 폴더를 저장한다. null이면 선택을 지운다.
    public static void Configure(string folder) {
        if(folder==null) File.Delete(Preference);
        else {
            if(!Regex.IsMatch(folder,@"^[a-zA-Z]:\\") || !File.Exists(Path.Combine(folder,"release.json")))
                throw new InvalidDataException("release.json이 있는 로컬 배포 폴더를 선택하세요.");
            File.WriteAllText(Preference,folder);
        }
        Available=null;
        Status="";
        File.Delete(Stamp);
    }

    // 자동 확인을 켜거나 끈다.
    public static void Automatic(bool on) {
        if(on) File.Delete(Disabled); else File.WriteAllText(Disabled,"off");
    }

    // 다운로드 크기를 제한하고 취소하거나 응답이 중단되면 임시 파일을 폐기한다.
    static void Read(string source,string file,long max,Stream output,CancellationToken token,Action<int> progress) {
        HttpWebRequest request=null;
        HttpWebResponse response=null;
        try {
            Stream input;
            if(source.StartsWith("https://",StringComparison.OrdinalIgnoreCase)) {
                request=(HttpWebRequest)WebRequest.Create(new Uri(new Uri(source),file));
                request.AllowAutoRedirect=false;
                request.Timeout=request.ReadWriteTimeout=15000;
                request.CachePolicy=new System.Net.Cache.RequestCachePolicy(System.Net.Cache.RequestCacheLevel.NoCacheNoStore);
                response=(HttpWebResponse)request.GetResponse();
                if(response.StatusCode!=HttpStatusCode.OK || response.ContentLength>max) throw new InvalidDataException("배포 서버 응답이 올바르지 않습니다.");
                input=response.GetResponseStream();
            } else {
                if(new DriveInfo(Path.GetPathRoot(source)).DriveType==DriveType.Network)
                    throw new InvalidDataException("네트워크 드라이브는 사용할 수 없습니다.");
                input=File.OpenRead(Path.Combine(source,file));
            }
            using(input) {
                byte[] buffer=new byte[131072];
                long done=0;
                int count,last=-1;
                while((count=input.Read(buffer,0,buffer.Length))!=0) {
                    token.ThrowIfCancellationRequested();
                    done+=count;
                    if(done>max) throw new InvalidDataException("파일 크기가 안내와 다릅니다.");
                    output.Write(buffer,0,count);
                    int percent=(int)(100*done/max);
                    if(progress!=null && last!=percent) progress(last=percent);
                }
            }
        } finally { if(response!=null) response.Dispose(); }
    }

    // 목록과 서명처럼 작은 파일을 메모리로 읽는다.
    static byte[] Small(string source,string name,int limit) {
        using(var bytes=new MemoryStream()) {
            Read(source,name,limit,bytes,CancellationToken.None,null);
            return bytes.ToArray();
        }
    }

    // 서명과 형식을 검사하고 현재보다 새 버전일 때만 돌려준다.
    public static PetRelease Parse(byte[] json,string key,byte[] signature) {
        if(json.Length>32768) throw new InvalidDataException("업데이트 목록이 너무 큽니다.");
        if(key!=null) {
            using(var rsa=new RSACryptoServiceProvider(new CspParameters(24) { Flags=CspProviderFlags.CreateEphemeralKey })) {
                rsa.PersistKeyInCsp=false;
                rsa.FromXmlString(key);
                if(rsa.KeySize<2048 || !rsa.PublicOnly || !rsa.VerifyData(json,"SHA256",signature))
                    throw new InvalidDataException("업데이트 목록의 서명을 확인할 수 없습니다.");
            }
        }
        var r=new JavaScriptSerializer().Deserialize<PetRelease>(new UTF8Encoding(false,true).GetString(json));
        Version version;
        if(r==null || r.product!="AIPet" || !Regex.IsMatch(r.version ?? "",@"\A(0|[1-9]\d{0,4})(\.(0|[1-9]\d{0,4})){2}\z") ||
            !Version.TryParse(r.version,out version) || !Regex.IsMatch(r.sha256 ?? "",@"\A[0-9A-Fa-f]{64}\z") ||
            r.size<=0 || r.size>1073741824 || String.IsNullOrWhiteSpace(r.notes) || r.notes.Length>2000)
            throw new InvalidDataException("업데이트 목록 형식이 올바르지 않습니다.");
        return version>Current ? r : null;
    }

    // 배포 위치에서 목록을 읽는다. 원격 목록은 서명까지 확인한다.
    public static PetRelease Find(string source) {
        var data=Small(source,"release.json",32768);
        if(source.StartsWith("https://",StringComparison.OrdinalIgnoreCase)) {
            if(Channel.Length!=2 || Channel[0].Trim()!=source) throw new InvalidDataException("등록되지 않은 배포 서버입니다.");
            return Parse(data,Channel[1].Trim(),Small(source,"release.json.sig",1024));
        }
        return Parse(data,null,null);
    }

    // 설치를 마친 파일과 받다 만 임시 파일을 지운다. 이름이 다른 파일과 실행 중인 설치 파일은 남긴다.
    public static void Clean() {
        try {
            string folder=PetPaths.File("updates");
            if(!Directory.Exists(folder)) return;
            foreach(string file in Directory.GetFiles(folder,"*.exe")) {
                string name=Path.GetFileName(file);
                var match=Regex.Match(name,@"\AAIPet-Setup-(\d+\.\d+\.\d+)\.exe\z");
                Version version;
                bool used=match.Success && Version.TryParse(match.Groups[1].Value,out version) && version<=Current;
                if(!used && !Regex.IsMatch(name,@"\A[0-9a-f]{32}\.exe\z")) continue;
                try { File.Delete(file); } catch(IOException) {} catch(UnauthorizedAccessException) {}
            }
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
    }

    // 자동 확인은 목록만 읽는다. 오류가 나도 대화 시작에는 영향을 주지 않는다.
    public static async Task Check(bool auto,Action<string> notify) {
        if(!PetPaths.Installed || Fetching) return;
        if(auto) Clean();
        try {
            if(auto && (!Enabled || File.GetLastWriteTimeUtc(Stamp)>DateTime.UtcNow.AddDays(-1))) return;
            string source=Source;
            if(source=="") { Status="배포 폴더를 선택하세요."; return; }
            Fetching=true;
            Available=null;
            Status="새 버전 확인 중…";
            Signal();
            Available=await Task.Run(()=>Find(source));
            Status=Available==null ? "현재 설치된 버전이 최신입니다." : "새 버전 "+Available.version+" · "+Size(Available);
            File.WriteAllText(Stamp,DateTime.UtcNow.ToString("o"));
            if(auto && Available!=null && notify!=null) notify(Status);
        } catch(Exception e) { Status="확인 실패 · "+Error(e); }
        finally { Fetching=false; Signal(); }
    }

    // 열려 있는 설정 화면에 바뀐 상태를 알린다.
    static void Signal() { if(Changed!=null) Changed(); }

    // 경로나 원문 예외 대신 화면에 보여줄 안내를 고른다.
    public static string Error(Exception e) {
        if(e is InvalidDataException) return e.Message;
        if(e is OperationCanceledException) return "다운로드를 취소했습니다.";
        if(e is CryptographicException) return "서명을 확인하지 못했습니다.";
        return "연결 또는 폴더 권한을 확인하세요. 현재 버전은 유지됩니다.";
    }

    // 용량을 MB로 표시한다.
    public static string Size(PetRelease r) { return (r.size/1000000.0).ToString("0.0")+" MB"; }

    // 해시·크기·EXE 버전이 모두 맞아야 설치 화면으로 넘긴다.
    public static string Download(PetRelease r,string source,string folder,CancellationToken token,Action<int> progress) {
        Directory.CreateDirectory(folder);
        if(new DriveInfo(Path.GetPathRoot(folder)).AvailableFreeSpace<r.size+10485760)
            throw new InvalidDataException("업데이트를 받을 공간이 부족합니다.");
        string path=Path.Combine(folder,r.FileName);
        string temp=Path.Combine(folder,Guid.NewGuid().ToString("N")+".exe");
        try {
            using(var stream=new FileStream(temp,FileMode.CreateNew,FileAccess.ReadWrite,FileShare.None)) {
                Read(source,r.FileName,r.size,stream,token,progress);
                stream.Position=0;
                using(var hash=SHA256.Create())
                    if(stream.Length!=r.size || !String.Equals(BitConverter.ToString(hash.ComputeHash(stream)).Replace("-",""),r.sha256,StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("설치 파일 크기 또는 SHA-256이 다릅니다.");
            }
            var info=FileVersionInfo.GetVersionInfo(temp);
            if(info.FileVersion!=r.version+".0") throw new InvalidDataException("설치 파일 버전이 다릅니다.");
            token.ThrowIfCancellationRequested();
            if(File.Exists(path)) File.Replace(temp,path,null); else File.Move(temp,path);
            return path;
        } finally { if(File.Exists(temp)) File.Delete(temp); }
    }
}

// 설정 창의 프로그램 업데이트 화면
sealed partial class PetSettings {
    CancellationTokenSource updateCancel;
    Button findUpdate, applyUpdate, chooseFeed, resetFeed;
    CheckBox autoUpdate;
    TextBlock updateText;

    // 업데이트 화면의 버튼을 연결한다.
    void BindUpdates() {
        findUpdate=(Button)view.FindName("FindUpdate");
        applyUpdate=(Button)view.FindName("ApplyUpdate");
        chooseFeed=(Button)view.FindName("ChooseFeed");
        resetFeed=(Button)view.FindName("ResetFeed");
        autoUpdate=(CheckBox)view.FindName("AutoUpdate");
        updateText=(TextBlock)view.FindName("UpdateText");
        // 기본 주소가 없는 빌드에서는 고른 폴더를 지우는 동작만 한다.
        if(!PetUpdate.HasChannel) resetFeed.Content="폴더 선택 해제";
        ((TextBlock)view.FindName("Version")).Text="AIPet "+PetUpdate.Current;
        autoUpdate.IsChecked=PetUpdate.Enabled;
        autoUpdate.Click+=(s,e)=>{
            try { PetUpdate.Automatic(autoUpdate.IsChecked==true); }
            catch(Exception ex) { autoUpdate.IsChecked=PetUpdate.Enabled; updateText.Text=PetUpdate.Error(ex); }
        };
        findUpdate.Click+=async (s,e)=>await PetUpdate.Check(false,null);
        applyUpdate.Click+=async (s,e)=>await ApplyUpdate();
        chooseFeed.Click+=async (s,e)=>await SetFeed(true);
        resetFeed.Click+=async (s,e)=>await SetFeed(false);
        PetUpdate.Changed+=ShowUpdate;
        Closed+=(s,e)=>{ PetUpdate.Changed-=ShowUpdate; if(updateCancel!=null) updateCancel.Cancel(); };
        ShowUpdate();
    }

    // 배포 폴더를 고르거나 선택을 지운 뒤 바로 확인한다.
    async Task SetFeed(bool choose) {
        try {
            string folder=null;
            if(choose) {
                using(var dialog=new Forms.FolderBrowserDialog { Description="신뢰하는 release.json 배포 폴더를 선택하세요." }) {
                    if(dialog.ShowDialog()!=Forms.DialogResult.OK) return;
                    folder=dialog.SelectedPath;
                }
                if(MessageBox.Show(this,"직접 관리하는 배포 폴더만 선택하세요. 로컬 목록은 서명 검증 없이 사용합니다.\n"+folder,
                    "배포 폴더 신뢰",MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            }
            PetUpdate.Configure(folder);
            await PetUpdate.Check(false,null);
        } catch(Exception ex) { updateText.Text=PetUpdate.Error(ex); }
    }

    // 현재 상태에 맞게 버튼과 안내를 바꾼다.
    void ShowUpdate() {
        bool installed=PetPaths.Installed;
        bool ready=installed && !PetUpdate.Fetching;
        autoUpdate.IsEnabled=ready;
        chooseFeed.IsEnabled=findUpdate.IsEnabled=ready;
        resetFeed.IsEnabled=ready;
        applyUpdate.IsEnabled=updateCancel!=null || ready && PetUpdate.Available!=null;
        applyUpdate.Content=updateCancel!=null ? "취소" : "받기 및 설치";
        if(!installed) { updateText.Text="자동 업데이트는 설치판에서 지원합니다. 포터블판은 data 폴더를 보존한 뒤 새 ZIP으로 교체하세요."; return; }
        try {
            string source=PetUpdate.Source;
            updateText.Text=(source=="" ? "배포 주소 미설정" : source)+"\n"+PetUpdate.Status+
                (PetUpdate.Available==null ? "" : "\n"+PetUpdate.Available.notes);
        } catch(Exception ex) { updateText.Text=PetUpdate.Error(ex); }
    }

    // 승인받은 버전을 내려받아 검증하고 설치 화면을 연다. 받는 중에 누르면 취소한다.
    async Task ApplyUpdate() {
        if(updateCancel!=null) { updateCancel.Cancel(); return; }
        var r=PetUpdate.Available;
        if(r==null || PetUpdate.Fetching) return;
        try {
            string source=PetUpdate.Source;
            if(MessageBox.Show(this,PetUpdate.Current+" → "+r.version+" ("+PetUpdate.Size(r)+")\n"+source+"\n\n"+r.notes+
                "\n\n검증 후 설치 화면을 열까요? 설치 중 AIPet이 종료됩니다.","업데이트 확인",MessageBoxButton.YesNo,
                MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            PetUpdate.Fetching=true;
            updateCancel=new CancellationTokenSource();
            ShowUpdate();
            var token=updateCancel.Token;
            string file=await Task.Run(()=>PetUpdate.Download(r,source,PetPaths.File("updates"),token,
                n=>Dispatcher.BeginInvoke(new Action(()=>{ if(updateCancel!=null) updateText.Text="다운로드 및 검증 중 "+n+"%"; }))));
            token.ThrowIfCancellationRequested();
            if(Managing || PetSetup.Downloading || (AllowStorage!=null && !AllowStorage()))
                throw new InvalidDataException("진행 중인 작업을 마친 후 다시 시도하세요.");
            using(var locked=File.Open(file,FileMode.Open,FileAccess.Read,FileShare.Read))
            using(var sha=SHA256.Create()) {
                if(!String.Equals(BitConverter.ToString(sha.ComputeHash(locked)).Replace("-",""),r.sha256,StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("설치 직전 파일이 변경되어 중단했습니다.");
                using(Process.Start(new ProcessStartInfo(file,"/dir=\""+PetPaths.Program+"\"") {
                    UseShellExecute=false,WorkingDirectory=Path.GetDirectoryName(file) })) {}
            }
            PetUpdate.Status="설치 화면에서 업데이트를 진행하세요.";
        } catch(Exception ex) { PetUpdate.Status=PetUpdate.Error(ex); }
        finally {
            if(updateCancel!=null) updateCancel.Dispose();
            updateCancel=null;
            PetUpdate.Fetching=false;
            ShowUpdate();
        }
    }
}
