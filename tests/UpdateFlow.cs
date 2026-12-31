using System;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;

// 설치된 사용자 데이터 대신 임시 폴더에서 자동 확인, 재확인 제한, 수동 확인을 검증한다.
class UpdateFlow {
    static Type updater=Assembly.LoadFrom("AIPet.exe").GetType("PetUpdate");
    static int count;
    static void Check(bool automatic) {
        Action<string> notify=message=>count++;
        ((Task)updater.GetMethod("Check").Invoke(null,new object[]{automatic,notify})).Wait();
    }
    static bool Found() { return updater.GetField("Available").GetValue(null)!=null; }
    static void Main() {
        var folder=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"feed");
        updater.GetMethod("Configure").Invoke(null,new object[]{folder});
        var updates=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"updates");
        Directory.CreateDirectory(updates);
        string temp=Guid.NewGuid().ToString("N")+".exe";
        foreach(var name in new[]{"AIPet-Setup-0.0.1.exe","AIPet-Setup-100.0.0.exe",temp,"other.exe"}) File.WriteAllText(Path.Combine(updates,name),"x");
        Check(true);
        if(count!=1 || !Found()) throw new Exception("first check");
        if(File.Exists(Path.Combine(updates,"AIPet-Setup-0.0.1.exe")) || File.Exists(Path.Combine(updates,temp))) throw new Exception("used setup kept");
        if(!File.Exists(Path.Combine(updates,"AIPet-Setup-100.0.0.exe")) || !File.Exists(Path.Combine(updates,"other.exe"))) throw new Exception("wrong file removed");
        File.Delete(Path.Combine(folder,"release.json"));
        Check(true);
        if(count!=1 || !Found()) throw new Exception("frequency limit");
        Check(false);
        if(Found()) throw new Exception("stale release");
        updater.GetMethod("Automatic").Invoke(null,new object[]{false});
        if((bool)updater.GetProperty("Enabled").GetValue(null,null)) throw new Exception("disable");
        Console.WriteLine("installed auto check, interval, manual refresh, opt-out and cleanup OK");
    }
}
