using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using Path = System.IO.Path;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

// 캐릭터의 상태를 움직임과 포즈로 보여준다. 개인 스킨은 그림을 바꾸지 않고 전체만 움직인다.
sealed class PetActor {
    const double Ground=157, Middle=74;
    readonly Canvas pet, body, basic;
    readonly string choice;
    readonly ScaleTransform stretch=new ScaleTransform(1,1,Middle,Ground);
    readonly RotateTransform tilt=new RotateTransform(0,Middle,Ground);
    readonly TranslateTransform lift=new TranslateTransform();
    readonly DispatcherTimer idle=new DispatcherTimer { Interval=TimeSpan.FromSeconds(6) };
    readonly DispatcherTimer back=new DispatcherTimer();
    readonly Random random=new Random();
    readonly string source;
    Image skin;
    DateTime touched=DateTime.Now;
    string mood="idle";
    int preview=-1;
    bool paused;
    static readonly string[] Sides={"LegNear","LegFar","SideArmNear","SideArmFar"};
    static readonly string[] Moods={"wave","think","talk","done","smile","sit","error"};

    // 그림과 저장한 캐릭터 선택을 읽고 전체 움직임의 기준점을 발밑에 둔다.
    public PetActor(Canvas view,string data) {
        pet=view;
        body=(Canvas)pet.FindName("Body");
        basic=(Canvas)pet.FindName("Basic");
        choice=Path.Combine(data,"aipet-character.txt");
        var all=new TransformGroup();
        all.Children.Add(stretch);
        all.Children.Add(tilt);
        all.Children.Add(lift);
        body.RenderTransform=all;
        source=Path.Combine(data,@"skins\AIPet.png");
        LoadSkin();
        bool useBasic=false;
        try { useBasic=File.Exists(choice) && File.ReadAllText(choice).Trim()=="basic"; }
        catch(IOException) {} catch(UnauthorizedAccessException) {}
        Show(useBasic);
        idle.Tick+=(s,e)=>Fidget();
        back.Tick+=(s,e)=>Next();
    }

    // 개인 스킨이 있어 캐릭터를 바꿀 수 있는지 알려준다.
    public bool HasSkin { get { return skin!=null; } }

    // 지금 보여주는 동작의 이름
    public string Mood { get { return mood; } }

    // 숨겨진 동안 모든 움직임과 타이머를 멈춰 CPU 사용을 줄인다.
    public void Pause() {
        Stop();
        paused=true;
        foreach(var part in new Animatable[]{stretch,tilt,lift,Turn("ArmL"),Turn("ArmR"),Turn("Head"),Foot("FootL"),Foot("FootR"),
            ((UIElement)pet.FindName("Eyes")).RenderTransform,((UIElement)pet.FindName("Upper")).RenderTransform})
            foreach(var property in new[]{ScaleTransform.ScaleYProperty,RotateTransform.AngleProperty,TranslateTransform.YProperty})
                if(property.OwnerType==part.GetType()) part.BeginAnimation(property,null);
        foreach(string name in Sides) Turn(name).BeginAnimation(RotateTransform.AngleProperty,null);
    }

    // 다시 표시되면 현재 대화 상태에 맞는 동작부터 이어간다.
    public void Resume(string next) { paused=false; preview=-1; Play(next); idle.Start(); }

    // 내장 캐릭터는 걷는 쪽을 보는 옆모습으로 바꿔 팔다리를 젓는다. 개인 스킨은 전체를 뒤뚱거리며 걷는다.
    public void Walk(bool right) {
        Play("walk");
        // 꼬리가 뒤로 가도록 오른쪽으로 걸을 때만 뒤집는다.
        ((ScaleTransform)((TransformGroup)basic.RenderTransform).Children[0]).ScaleX=right ? -1.1 : 1.1;
        ((TranslateTransform)((TransformGroup)basic.RenderTransform).Children[1]).X=right ? 142 : 6;
    }

    // 발을 드는 이동값을 반환한다.
    TranslateTransform Foot(string name) { return (TranslateTransform)((UIElement)pet.FindName(name)).RenderTransform; }

    // 화면이 표시된 뒤 대기 동작을 시작한다.
    public void Start() { Play("idle"); idle.Start(); }

    // 타이머를 멈춰 종료된 창을 움직이지 않게 한다.
    public void Stop() { idle.Stop(); back.Stop(); }

    // 개인 스킨은 로컬에서만 읽고 파일 잠금 없이 원본 비율과 투명도를 유지한다.
    void LoadSkin() {
        if(!File.Exists(source)) return;
        var bitmap=new BitmapImage();
        try {
            using(var input=File.OpenRead(source)) {
                bitmap.BeginInit();
                bitmap.CacheOption=BitmapCacheOption.OnLoad;
                bitmap.StreamSource=input;
                bitmap.DecodePixelWidth=320;
                bitmap.EndInit();
                bitmap.Freeze();
            }
        } catch(Exception) { return; }
        skin=new Image { Source=bitmap,Width=148,Height=160,Stretch=Stretch.Uniform };
        RenderOptions.SetBitmapScalingMode(skin,BitmapScalingMode.HighQuality);
        Canvas.SetTop(skin,4);
        body.Children.Add(skin);
    }

    // 내장 캐릭터와 개인 스킨 중 하나만 표시한다.
    void Show(bool useBasic) {
        basic.Visibility=useBasic || skin==null ? Visibility.Visible : Visibility.Hidden;
        if(skin!=null) skin.Visibility=useBasic ? Visibility.Hidden : Visibility.Visible;
    }

    // 캐릭터를 서로 바꾸고 다음 실행에도 쓰도록 저장한다. 실행 중에 넣은 이미지도 읽고, 없으면 false를 반환한다.
    public bool Switch() {
        if(skin==null) LoadSkin();
        if(skin==null) return false;
        bool useBasic=basic.Visibility!=Visibility.Visible;
        Show(useBasic);
        try { File.WriteAllText(choice,useBasic ? "basic" : "skin"); }
        catch(IOException) {} catch(UnauthorizedAccessException) {}
        Play("wave");
        return true;
    }

    // 캐릭터 선택을 지우고 처음 실행할 때의 모습으로 돌린다. 스킨 파일은 남긴다.
    public void Default() {
        try { File.Delete(choice); } catch(IOException) {} catch(UnauthorizedAccessException) {}
        LoadSkin();
        Show(false);
        Play("wave");
    }

    // 사용자가 만졌음을 기록하고 앉아 있으면 일어난다.
    public void Touch() { touched=DateTime.Now; if(mood=="sit") Play("idle"); }

    // 모든 동작을 차례로 보여준다.
    public void Preview() { preview=0; Play(Moods[0]); }

    // 대화 상태가 바뀌면 미리보기를 끝내고 해당 동작으로 바꾼다.
    public void React(string next) { preview=-1; touched=DateTime.Now; Play(next); }

    // 잠깐 보여준 동작이 끝나면 미리보기의 다음 동작이나 대기로 돌아간다.
    void Next() {
        back.Stop();
        if(preview>=0 && ++preview<Moods.Length) { Play(Moods[preview]); return; }
        preview=-1;
        Play("idle");
    }

    // 대기 중에 가끔 눈을 깜빡이거나 손을 흔들고 오래 쉬면 앉는다.
    void Fidget() {
        if(mood=="sit") { Blink(); return; }
        if(mood!="idle") return;
        if((DateTime.Now-touched).TotalSeconds>90) { Play("sit"); return; }
        int pick=random.Next(6);
        if(pick==0) Play("wave");
        else if(pick==1) Play("smile");
        else if(pick==2) Play("tilt");
        else Blink();
    }

    // 상태에 맞는 전체 움직임과 내장 캐릭터의 포즈를 적용한다.
    public void Play(string next) {
        mood=next;
        if(paused) return;
        back.Stop();
        Reset();
        double hold=0;
        switch(next) {
            case "review": Pose(15,-100,12,"eyes",false); Sway(tilt,RotateTransform.AngleProperty,-5,5,1.6); break;
            case "think": Pose(20,-128,9,"eyes",false); Sway(tilt,RotateTransform.AngleProperty,-3,3,1.1); break;
            case "talk":
                Pose(55,-55,0,"eyes",false);
                Sway(lift,TranslateTransform.YProperty,0,-6,0.32);
                Sway(stretch,ScaleTransform.ScaleYProperty,0.985,1.01,0.32);
                break;
            case "done": Pose(135,-135,0,"smile",false); Repeat(lift,TranslateTransform.YProperty,-10,0.22,3); hold=2.6; break;
            case "error": Pose(8,-8,-6,"sad",false); Repeat(tilt,RotateTransform.AngleProperty,3,0.08,5); hold=2.6; break;
            case "wave":
                Pose(22,-120,-4,"smile",false);
                if(basic.Visibility==Visibility.Visible) Sway(Turn("ArmR"),RotateTransform.AngleProperty,-105,-140,0.28);
                else Repeat(tilt,RotateTransform.AngleProperty,4,0.35,2);
                hold=2.2;
                break;
            case "smile": Pose(35,-35,5,"smile",false); Sway(lift,TranslateTransform.YProperty,0,-3,0.8); hold=2.2; break;
            case "tilt": Pose(22,-22,11,"eyes",false); To(tilt,RotateTransform.AngleProperty,3,0.4); hold=1.8; break;
            case "walk":
                Pose(22,-22,0,"eyes",false);
                Sway(lift,TranslateTransform.YProperty,0,-4,0.15);
                if(basic.Visibility!=Visibility.Visible) { Sway(tilt,RotateTransform.AngleProperty,-4,4,0.24); break; }
                See("Stand",false);
                See("Upper",false);
                See("Side",true);
                Sway(Turn("LegNear"),RotateTransform.AngleProperty,-20,20,0.3);
                Sway(Turn("LegFar"),RotateTransform.AngleProperty,20,-20,0.3);
                Sway(Turn("SideArmNear"),RotateTransform.AngleProperty,32,-32,0.3);
                Sway(Turn("SideArmFar"),RotateTransform.AngleProperty,-32,32,0.3);
                break;
            case "drag": Pose(120,-120,0,"eyes",false); Sway(tilt,RotateTransform.AngleProperty,-3,3,0.3); break;
            case "sit":
                Pose(12,-12,0,"eyes",true);
                Sway(stretch,ScaleTransform.ScaleYProperty,1,basic.Visibility==Visibility.Visible ? 0.985 : 0.97,1.8);
                if(preview>=0) hold=2.4;
                break;
            default: mood="idle"; Pose(22,-22,0,"eyes",false); Sway(lift,TranslateTransform.YProperty,0,-3,1.6); break;
        }
        if(preview>=0 && hold==0) hold=2.4;
        if(hold>0) { back.Interval=TimeSpan.FromSeconds(hold); back.Start(); }
    }

    // 이전 동작의 회전과 늘어남을 부드럽게 처음으로 되돌린다.
    void Reset() {
        To(tilt,RotateTransform.AngleProperty,0,0.2);
        To(stretch,ScaleTransform.ScaleYProperty,1,0.2);
        To(lift,TranslateTransform.YProperty,0,0.2);
        To(Foot("FootL"),TranslateTransform.YProperty,0,0.15);
        To(Foot("FootR"),TranslateTransform.YProperty,0,0.15);
        // 숨은 옆모습이 계속 움직이며 CPU를 쓰지 않게 멈춘다.
        foreach(string name in Sides) Turn(name).BeginAnimation(RotateTransform.AngleProperty,null);
    }

    // 내장 캐릭터의 팔과 고개 각도, 표정과 앉은 다리를 맞춘다.
    void Pose(double left,double right,double head,string face,bool sit) {
        To(Turn("ArmL"),RotateTransform.AngleProperty,left,0.3);
        To(Turn("ArmR"),RotateTransform.AngleProperty,right,0.3);
        To(Turn("Head"),RotateTransform.AngleProperty,head,0.3);
        See("Eyes",face=="eyes");
        See("Smile",face=="smile");
        See("Sad",face=="sad");
        See("Mouth",face!="sad");
        See("Stand",!sit);
        See("Upper",true);
        See("Side",false);
        See("Sit",sit);
        To(((UIElement)pet.FindName("Upper")).RenderTransform,TranslateTransform.YProperty,sit ? 7 : 0,0.25);
    }

    // 눈을 짧게 감았다 뜬다.
    void Blink() {
        Repeat(((UIElement)pet.FindName("Eyes")).RenderTransform,ScaleTransform.ScaleYProperty,0.1,0.09,1);
    }

    // 이름으로 찾은 부위의 회전을 반환한다.
    RotateTransform Turn(string name) { return (RotateTransform)((UIElement)pet.FindName(name)).RenderTransform; }

    // 이름으로 찾은 부위를 표시하거나 숨긴다.
    void See(string name,bool visible) { ((UIElement)pet.FindName(name)).Visibility=visible ? Visibility.Visible : Visibility.Hidden; }

    // 현재 값에서 목표 값까지 한 번 움직인다.
    static void To(Transform target,DependencyProperty property,double value,double seconds) {
        Begin(target,property,new DoubleAnimation(value,TimeSpan.FromSeconds(seconds)));
    }

    // 두 값 사이를 계속 오간다.
    static void Sway(Transform target,DependencyProperty property,double from,double to,double seconds) {
        Begin(target,property,new DoubleAnimation(from,to,TimeSpan.FromSeconds(seconds)) { AutoReverse=true,RepeatBehavior=RepeatBehavior.Forever });
    }

    // 정한 횟수만큼 갔다가 원래 값으로 돌아온다.
    static void Repeat(Transform target,DependencyProperty property,double to,double seconds,int count) {
        double rest=property==ScaleTransform.ScaleYProperty ? 1 : 0;
        Begin(target,property,new DoubleAnimation(rest,to,TimeSpan.FromSeconds(seconds)) { AutoReverse=true,RepeatBehavior=new RepeatBehavior(count) });
    }

    // 빠른 동작은 초당 30장, 숨쉬기처럼 느린 동작은 12장으로 제한해 CPU 사용을 줄인다.
    static void Begin(Transform target,DependencyProperty property,DoubleAnimation animation) {
        animation.EasingFunction=new SineEase { EasingMode=EasingMode.EaseInOut };
        Timeline.SetDesiredFrameRate(animation,animation.Duration.TimeSpan.TotalSeconds>=1.5 ? 12 : 30);
        target.BeginAnimation(property,animation);
    }
}
