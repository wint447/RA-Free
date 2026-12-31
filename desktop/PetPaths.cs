using System;
using System.IO;

// 프로그램 폴더와 사용자 데이터 폴더를 한곳에서 정한다. AIPet.mode가 없으면 개발 환경이다.
static class PetPaths {
    public static readonly string Program=AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    static readonly string mode=ReadMode();

    // 배포판이면 묶어 둔 Python과 별도 데이터 폴더를 사용한다.
    public static bool Packaged { get { return mode!="dev"; } }

    // 설치 프로그램으로 설치한 배포판인지 알려준다.
    public static bool Installed { get { return mode=="installed"; } }

    // 대화, 화면 설정, 스킨, 백업을 저장하는 폴더. 설치 시험에서는 환경 변수로 다른 폴더를 지정한다.
    public static string Data { get {
        string other=Environment.GetEnvironmentVariable("AIPET_DATA_DIR");
        if(Installed && !String.IsNullOrEmpty(other) && Path.IsPathRooted(other)) return other;
        return Installed ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"AIPet")
            : Path.Combine(Program,"data");
    } }

    // 진단 로그 폴더
    public static string Logs { get { return Path.Combine(Packaged ? Data : Program,"logs"); } }

    // desktop_bridge.py가 있는 폴더
    public static string Engine { get { return Packaged ? Path.Combine(Program,"app") : Program; } }

    // 브리지를 실행할 Python
    public static string Python { get { return Path.Combine(Program,Packaged ? @"runtime\python.exe" : @".venv\Scripts\python.exe"); } }

    // 데이터 폴더 안의 파일 경로를 만든다.
    public static string File(string name) { return Path.Combine(Data,name); }

    // 설치 프로그램이 정상 종료를 요청할 때 쓰는 신호 이름. 이름 규칙은 packaging/Setup.cs와 같아야 한다.
    public static string QuitName { get { return @"Local\AIPet-Quit-"+Data.ToLowerInvariant().Replace('\\','/'); } }

    // 실행 파일 옆의 AIPet.mode에서 installed 또는 portable을 읽는다.
    static string ReadMode() {
        string file=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"AIPet.mode");
        try { return System.IO.File.Exists(file) ? System.IO.File.ReadAllText(file).Trim().ToLowerInvariant() : "dev"; }
        catch(IOException) { return "unknown"; } catch(UnauthorizedAccessException) { return "unknown"; }
    }

    // 엔진에 데이터 폴더를 알려주고, 저장할 수 없으면 시작 전에 이유를 돌려준다.
    public static string Prepare() {
        Environment.SetEnvironmentVariable("RA_DATA_DIR",Packaged ? Data : null);
        if(!Packaged) return null;
        if(mode!="installed" && mode!="portable") return "AIPet.mode 내용을 확인하세요. installed 또는 portable이어야 합니다.";
        try {
            Directory.CreateDirectory(Data);
            using(new FileStream(File("write-"+Guid.NewGuid().ToString("N")+".tmp"),FileMode.CreateNew,FileAccess.Write,FileShare.None,1,FileOptions.DeleteOnClose)) {}
            return null;
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
        return "데이터를 저장할 수 없는 폴더입니다. 쓰기 가능한 폴더로 옮긴 뒤 다시 실행하세요.\n"+Data;
    }
}
