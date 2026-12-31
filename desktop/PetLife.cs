using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows;
using System.Windows.Threading;
using Forms = System.Windows.Forms;

// 설치판을 로그인할 때 자동으로 시작할지 현재 사용자 레지스트리에 저장한다.
static class PetLogin {
    const string Key=@"Software\Microsoft\Windows\CurrentVersion\Run";

    // 지금 실행한 설치판이 자동 시작에 등록되어 있는지 확인한다.
    public static bool On { get {
        try {
            using(var key=Microsoft.Win32.Registry.CurrentUser.OpenSubKey(Key))
                return key!=null && String.Equals(key.GetValue("AIPet") as string,Command,StringComparison.OrdinalIgnoreCase);
        } catch(System.Security.SecurityException) { return false; }
    } }

    // 공백이 있는 경로도 실행되도록 따옴표로 묶는다.
    static string Command { get { return "\""+Path.Combine(PetPaths.Program,"AIPet.exe")+"\""; } }

    // 자동 시작을 켜거나 끈다.
    public static void Set(bool on) {
        try {
            using(var key=Microsoft.Win32.Registry.CurrentUser.CreateSubKey(Key)) {
                if(on) key.SetValue("AIPet",Command); else key.DeleteValue("AIPet",false);
            }
        } catch(System.Security.SecurityException) {} catch(UnauthorizedAccessException) {}
    }
}

// 산책, 고정, 항상 위, 전체 화면 숨김과 크기를 PC별로 저장한다.
sealed class PetOptions {
    public static readonly int[] Sizes={75,100,125,150};
    readonly string path;
    readonly Dictionary<string,bool> values=new Dictionary<string,bool> {
        { "walk",false },{ "lock",false },{ "top",true },{ "fullscreen",true }
    };

    // 저장한 값 중 아는 항목만 읽고 나머지는 기본값을 쓴다.
    public PetOptions(string data) {
        Size=100;
        path=Path.Combine(data,"aipet-options.txt");
        try {
            if(!File.Exists(path)) return;
            foreach(string line in File.ReadAllLines(path)) {
                var parts=line.Split('=');
                int size;
                if(parts.Length==2 && parts[0].Trim()=="size" && int.TryParse(parts[1],out size) && Sizes.Contains(size)) Size=size;
                if(parts.Length==2 && values.ContainsKey(parts[0].Trim())) values[parts[0].Trim()]=parts[1].Trim()=="1";
            }
            if(values["lock"]) values["walk"]=false;
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
    }

    // 항목의 현재 사용 여부를 반환한다.
    public bool this[string name] { get { return values[name]; } }

    // 항목을 반대로 바꾸고 저장한다. 산책과 고정은 함께 켜지지 않는다.
    public void Flip(string name) {
        values[name]=!values[name];
        if(name=="walk" && values["walk"]) values["lock"]=false;
        if(name=="lock" && values["lock"]) values["walk"]=false;
        Save();
    }

    // 캐릭터 크기(%)
    public int Size { get; private set; }

    // 모든 항목을 기본값으로 되돌리고 저장한다.
    public void Reset() {
        foreach(string name in values.Keys.ToArray()) values[name]=name=="top" || name=="fullscreen";
        Size=100;
        Save();
    }

    // 고른 크기를 저장한다.
    public void Resize(int size) { Size=size; Save(); }

    // 모든 항목을 한 줄씩 저장한다. 실패해도 이번 실행에는 적용한다.
    void Save() {
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllLines(path,values.Select(x=>x.Key+"="+(x.Value ? "1" : "0")).Concat(new[]{"size="+Size}));
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
    }
}

// 지금 있는 모니터의 좌우 끝까지 걷고 높이는 놓은 자리 근처에서만 바꾼다. 저장한 위치는 바꾸지 않는다.
sealed class PetWalker {
    const double Near=160, Speed=70, Climb=80;
    readonly Window pet;
    readonly PetActor actor;
    readonly Func<bool> allowed;
    readonly Func<Rect> area;
    readonly DispatcherTimer rest=new DispatcherTimer(), step=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(33) };
    readonly Random random=new Random();
    double target, level, row=Double.NaN, reached;
    DateTime last;

    // 걸어도 되는 상태와 움직일 수 있는 화면 영역을 확인하는 방법을 받는다.
    public PetWalker(Window window,PetActor player,Func<bool> check,Func<Rect> bounds) {
        pet=window;
        actor=player;
        allowed=check;
        area=bounds;
        rest.Tick+=(s,e)=>{ rest.Stop(); if(!Go(Pick())) Rest(1.5); };
        step.Tick+=(s,e)=>Step();
    }

    // 지금 걷고 있는지 알려준다.
    public bool Walking { get { return step.IsEnabled; } }

    // 산책을 켜면 메뉴가 닫힌 뒤 바로 출발한다.
    public void Begin() { Rest(1); }

    // 다음 산책까지 잠시 쉰다.
    public void Wait() { Rest(3+random.Next(5)); }

    // 정한 시간이 지나면 다시 출발해 본다. 마우스나 다른 동작에 막히면 짧게 기다렸다가 반복한다.
    void Rest(double seconds) {
        rest.Stop();
        rest.Interval=TimeSpan.FromSeconds(seconds);
        rest.Start();
    }

    // 화면 안에서 걷는 것이 눈에 띌 만큼 떨어진 곳을 고른다.
    double Pick() {
        var space=area();
        double width=Math.Max(0,space.Width-pet.ActualWidth), x=space.Left+random.NextDouble()*width;
        if(Math.Abs(x-pet.Left)>=Near) return x;
        return pet.Left-space.Left>width/2 ? pet.Left-Near : pet.Left+Near;
    }

    // 산책 기능을 끄거나 창을 숨길 때 모두 멈춘다.
    public void Stop() { rest.Stop(); Halt(); }

    // 화면 안의 목표까지 걷기 시작한다. 걸을 수 없거나 너무 가까우면 시작하지 않는다.
    public bool Go(double x) {
        if(!allowed()) return false;
        var space=area();
        target=Math.Max(space.Left,Math.Min(space.Right-pet.ActualWidth,x));
        if(Math.Abs(target-pet.Left)<30) return false;
        // 사용자가 옮겼으면 그 높이를 새 기준으로 삼고 위아래로 조금만 벗어난다.
        if(Double.IsNaN(row) || Math.Abs(pet.Top-reached)>1) row=pet.Top;
        level=Math.Max(space.Top,Math.Min(space.Bottom-pet.ActualHeight,row+(random.NextDouble()*2-1)*Climb));
        reached=pet.Top;
        last=DateTime.Now;
        actor.Walk(target>pet.Left);
        step.Start();
        return true;
    }

    // 흐른 시간만큼 이동하고 도착하거나 상황이 바뀌면 멈춘다.
    void Step() {
        if(!allowed()) { Halt(); Wait(); return; }
        double distance=Speed*Math.Min(0.1,(DateTime.Now-last).TotalSeconds);
        last=DateTime.Now;
        double left=Math.Abs(target-pet.Left);
        if(left<=distance) { pet.Left=target; pet.Top=reached=level; Halt(); Wait(); return; }
        pet.Top=reached=pet.Top+(level-pet.Top)*distance/left;
        pet.Left+=target>pet.Left ? distance : -distance;
    }

    // 걸음만 멈추고 걷는 동작이었다면 대기 동작으로 돌아간다.
    public void Halt() {
        if(!step.IsEnabled) return;
        step.Stop();
        if(actor.Mood=="walk") actor.Play("idle");
    }
}

// 캐릭터가 있는 모니터에서 다른 앱이 전체 화면을 쓰는지 확인한다. 창 제목이나 내용은 읽지 않는다.
static class FullScreen {
    [StructLayout(LayoutKind.Sequential)] struct Box { public int left, top, right, bottom; }
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window,out Box box);
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr window,int index);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr window,StringBuilder text,int size);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window,out uint process);

    // 제목 표시줄이 없고 모니터 전체를 덮은 앞쪽 창만 전체 화면으로 본다. 바탕화면은 제외한다.
    public static bool Covers(Forms.Screen screen) {
        var window=GetForegroundWindow();
        Box box;
        uint owner;
        if(window==IntPtr.Zero || !GetWindowRect(window,out box)) return false;
        GetWindowThreadProcessId(window,out owner);
        using(var self=System.Diagnostics.Process.GetCurrentProcess()) if(owner==self.Id) return false;
        var name=new StringBuilder(64);
        GetClassName(window,name,name.Capacity);
        if(name.ToString()=="Progman" || name.ToString()=="WorkerW" || (GetWindowLong(window,-16) & 0xC00000)==0xC00000) return false;
        var b=screen.Bounds;
        return box.left<=b.Left && box.top<=b.Top && box.right>=b.Right && box.bottom>=b.Bottom;
    }
}
