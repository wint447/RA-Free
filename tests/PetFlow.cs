using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;

// 격리한 임시 DB와 브리지를 사용해 사용자 클릭 순서대로 말풍선 생성을 검증한다.
class PetFlow {
    static Window bubble;
    static FieldInfo Field(string name) {
        return bubble.GetType().GetField(name, BindingFlags.Instance|BindingFlags.NonPublic);
    }
    static T Read<T>(string name) { return (T)Field(name).GetValue(bubble); }
    static void Check(bool ok,string msg) { if(!ok) throw new Exception(msg); }
    static void Click(Button b) { b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent)); }
    static async Task Wait(Func<bool> check,string step) {
        for(int i=0;i<350;i++) { if(check()) return; await Task.Delay(50); }
        throw new Exception("timeout "+step+" "+Read<TextBlock>("status").Text);
    }
    // 실제 검증 프로세스가 취소 전에는 실행되지 않고 승인 후에만 표식을 쓰는지 확인한다.
    static async Task VerifySaved(StackPanel messages) {
        Directory.CreateDirectory("project/tests");
        File.WriteAllText("project/tests/test_pet.py","import unittest\nfrom pathlib import Path\nclass Demo(unittest.TestCase):\n def test_pet(self):\n  Path('verified').touch()\n  print('run complete')\n");
        var bar=messages.Children.OfType<StackPanel>().Last(x=>x.Children.OfType<ComboBox>().Any());
        for(int i=0;i<2;i++) {
            Click((Button)bar.Children[1]);
            await Wait(()=>Read<StackPanel>("buttons")!=null,"command review");
            Click((Button)Read<StackPanel>("buttons").Children[1]);
            var dialog=Read<Window>("review");
            var grid=(Grid)dialog.Content;
            var detail=((TextBox)grid.FindName("Diff")).Text;
            Check(detail.Contains("unittest") && detail.Contains("sample.txt") && detail.Contains(Path.GetFullPath("project")),"command details");
            Check(!File.Exists("project/verified"),"no execution before consent");
            if(i==0) dialog.Close();
            else Click((Button)grid.FindName("Accept"));
            await Wait(()=>!Read<bool>("busy"),"command result");
            Check(File.Exists("project/verified")== (i==1),"command decision");
        }
        Check(Read<TextBlock>("status").Text.Contains("통과"),"pass status");
        Click(messages.Children.OfType<Button>().Last());
        var result=Application.Current.Windows.OfType<Window>().Single(w=>w.Title=="AIPet · 검증 결과");
        Check(((TextBox)((Grid)result.Content).FindName("Body")).Text.Contains("run complete"),"output");
        result.Close();
        Console.WriteLine("verification cancel / approve / report OK");
    }

    // 말풍선의 실시간 답변에서 코드·출처를 열고 변경된 원문을 차단하는지 확인한다.
    static async Task VerifyReader(StackPanel messages) {
        Read<TextBox>("input").Text="login_user";
        Click(Read<Button>("send"));
        await Wait(()=>!Read<bool>("busy"),"stream");
        var open=messages.Children.OfType<StackPanel>().SelectMany(x=>x.Children.OfType<Button>())
            .Last(b=>b.Content.ToString()=="크게 보기");
        Click(open);
        Click(open);
        var reader=Application.Current.Windows.OfType<Window>().Single(w=>w.Title=="AIPet · 답변 크게 보기");
        var grid=(Grid)reader.Content;
        var body=(TextBox)grid.FindName("Body");
        var sections=(ComboBox)grid.FindName("Sections");
        Check(body.IsReadOnly && body.Text.StartsWith("Example"),"answer");
        Check(sections.Items.Count>=5,"sections "+sections.Items.Count);
        sections.SelectedIndex=1;
        Check(body.Text.TrimEnd()=="    hello()","indent");
        sections.SelectedIndex=2;
        Check(body.Text.Trim()=="SELECT 1;","sql");
        ((TextBox)grid.FindName("Search")).Text="select";
        Click((Button)grid.FindName("Next"));
        Check(body.SelectedText=="SELECT" && ((Button)grid.FindName("CopySelection")).IsEnabled,"find");
        sections.SelectedIndex=3;
        Check(body.Text.Contains("example.py"),"source list");
        sections.SelectedIndex=4;
        await Wait(()=>body.Text.Length>0,"preview");
        Check(body.Text.Contains("def login_user"),"source "+body.Text);
        File.WriteAllText("project/example.py","new version");
        sections.SelectedIndex=0;
        sections.SelectedIndex=4;
        await Wait(()=>body.Text.Length>0,"changed preview");
        Check(!body.Text.Contains("new version") && body.Text.Contains("달라"),"changed source");
        reader.Close();
        Console.WriteLine("reader answer / code / search / source OK");
    }

    // 후보 목록에서 다른 파일을 건드리지 않고 선택한 위치만 수정한다.
    static async Task Locate() {
        Check(PetRequest.Parse("로그인 오류를 찾아서 고쳐줘").StartsWith("pet-find "),"locate request");
        Check(PetRequest.Parse("로그인 오류를 어디서 수정해야 하나요?")==null,"read only");
        Check(PetRequest.Parse("로그인 실패 코드를 찾아줘")==null,"search only");
        File.WriteAllText("project/second.py","count = 1");
        Read<TextBox>("input").Text="count 값을 찾아서 732로 변경해줘";
        Click(Read<Button>("send"));
        await Wait(()=>Read<StackPanel>("buttons")!=null,"locate");
        Click((Button)Read<StackPanel>("buttons").Children[1]);
        var grid=(Grid)Read<Window>("review").Content;
        var locations=(ComboBox)grid.FindName("Locations");
        var accept=(Button)grid.FindName("Accept");
        Check(!accept.IsEnabled && locations.Items.Count>=2,"choose one");
        locations.SelectedItem=locations.Items.Cast<string>().Single(x=>x.StartsWith("sample.txt"));
        Check(((TextBox)grid.FindName("Diff")).Text.Contains("count = 731"),"original");
        Click(accept);
        await Wait(()=>Read<StackPanel>("buttons")!=null,"diff after target");
        Click((Button)Read<StackPanel>("buttons").Children[1]);
        grid=(Grid)Read<Window>("review").Content;
        Check(File.ReadAllText("project/sample.txt").Contains("731"),"before save");
        Check(((TextBox)grid.FindName("After")).Text.Contains("732"),"proposal");
        Click((Button)grid.FindName("Accept"));
        await Wait(()=>!Read<bool>("busy"),"save");
        Check(File.ReadAllText("project/sample.txt").Contains("732"),"saved");
        Check(File.ReadAllText("project/second.py")=="count = 1","other untouched");
        Console.WriteLine("locate / select / review / save OK");
    }

    // 폴더 추가 뒤 새 프로젝트가 선택되고, 잘못된 폴더와 중지는 기존 선택을 유지하는지 확인한다.
    static async Task AddFolder(StackPanel messages) {
        Field("warmed").SetValue(bubble,true);
        Directory.CreateDirectory("추가 폴더");
        File.WriteAllText("추가 폴더/note.txt","hello");
        var register=bubble.GetType().GetMethod("Register",BindingFlags.Instance|BindingFlags.NonPublic);
        var add=(Button)Read<Grid>("view").FindName("AddFolder");
        int before=Read<int>("project");
        await (Task)register.Invoke(bubble,new object[]{Path.GetFullPath("없는 폴더")});
        Check(Read<int>("project")==before && Read<TextBlock>("status").Text=="폴더 추가 실패","missing folder");
        var work=(Task)register.Invoke(bubble,new object[]{Path.GetFullPath("추가 폴더")});
        Check(!add.IsEnabled && (string)Read<Button>("send").Content=="중지","locked");
        await work;
        int added=Read<int>("project");
        Check(added!=before && add.IsEnabled,"added");
        Check(Read<ComboBox>("projects").SelectedItem.ToString()=="추가 폴더 (1개 파일)","selected "+Read<ComboBox>("projects").SelectedItem);
        Check(messages.Children.OfType<TextBlock>().Last().Text.Contains("파일 1개"),"summary");
        Check(Read<Grid>("view").FindName("Vectors")==null,"no vector button in bubble");
        Directory.CreateDirectory("취소 폴더");
        work=(Task)register.Invoke(bubble,new object[]{Path.GetFullPath("취소 폴더")});
        Click(Read<Button>("send"));
        await work;
        Check(!Read<bool>("busy") && !Read<bool>("loading") && Read<Button>("send").IsEnabled,"stopped");
        Check(!messages.Children.OfType<TextBlock>().Last().Text.Contains("추가했습니다"),"cancel note");
        Console.WriteLine("add folder / wrong path / stop OK");
    }

    // 안내 화면에서 글자가 같은 버튼을 찾는다.
    static Button Find(Panel root,string text) {
        foreach(var item in root.Children.OfType<UIElement>()) {
            if(item is Button && (string)((Button)item).Content==text) return (Button)item;
            var found=item is Panel ? Find((Panel)item,text) : null;
            if(found!=null) return found;
        }
        return null;
    }

    // 모델이 없는 첫 실행에서 받기·중지·선택을 거치고, 고른 모델을 설정 창에서 바꾼다.
    static async Task FirstRun(StackPanel messages) {
        var warm=bubble.GetType().GetMethod("Warm",BindingFlags.Instance|BindingFlags.NonPublic);
        File.WriteAllText("models.txt","");
        File.WriteAllText("slow","");
        await (Task)warm.Invoke(bubble,null);
        Check(Read<TextBlock>("status").Text=="모델 설정 필요","setup status");
        var panel=Read<StackPanel>("setup");
        Read<TextBox>("input").Text="안녕";
        Click(Read<Button>("send"));
        Check(!Read<bool>("busy") && Read<TextBox>("input").Text=="안녕","blocked before setup");
        Check(panel.Children.OfType<TextBlock>().Any(x=>x.Text.Contains("약 3.0 GB")) && panel.Children.OfType<DockPanel>().Count()==5,"plan shown");
        Click(Find(panel,"나중에"));
        Check(panel.Children.OfType<DockPanel>().Count()==0 && messages.Children.Contains(panel),"later");
        Click(Find(panel,"준비 계속하기"));
        var get=Find(panel,"시작하기");
        Click(get);
        await Wait(()=>panel.Children.OfType<TextBlock>().Any(x=>x.Text.StartsWith("내려받는 중")),"progress");
        Click(get);
        await Wait(()=>(string)get.Content=="이어받기" && get.IsEnabled,"pull stop");
        Check(File.ReadAllText("models.txt")=="" && messages.Children.Contains(panel),"stopped");
        File.Delete("slow");
        Click(get);
        await Wait(()=>Read<StackPanel>("setup")==null && Read<TextBlock>("status").Text=="준비 완료","pull done");
        Check(!messages.Children.Contains(panel),"card closed");
        Console.WriteLine("first run download / stop / resume OK");

        File.WriteAllText("models.txt","a:1\nb:1\nqwen3-embedding:0.6b");
        await (Task)warm.Invoke(bubble,null);
        panel=Read<StackPanel>("setup");
        panel.Children.OfType<ComboBox>().Single().SelectedItem="b:1";
        Click(Find(panel,"이 모델 사용"));
        await Wait(()=>Read<StackPanel>("setup")==null && Read<TextBlock>("status").Text=="준비 완료","choose");
        var assembly=typeof(PetRequest).Assembly;
        var options=Activator.CreateInstance(assembly.GetType("PetOptions"),Path.GetFullPath("data"));
        var settings=(Window)Activator.CreateInstance(assembly.GetType("PetSettings"),options,(Action<string>)(x=>{}),(Action<int>)(x=>{}),(Action<string>)(x=>{}));
        settings.ShowActivated=false;
        settings.Show();
        var models=(ComboBox)((FrameworkElement)settings.Content).FindName("Models");
        await Wait(()=>models.IsEnabled && (string)models.SelectedItem=="b:1","settings shows choice");
        models.SelectedItem="a:1";
        await Wait(()=>!models.IsEnabled,"settings saving");
        await Wait(()=>models.IsEnabled,"settings saved");
        Check((string)models.SelectedItem=="a:1","settings change");
        var content=(FrameworkElement)settings.Content;
        Check(((TextBlock)content.FindName("Version")).Text.Contains(assembly.GetName().Version.ToString(3)),"update version");
        Check(!((Button)content.FindName("ApplyUpdate")).IsEnabled,"development update disabled");
        var vectors=(Button)content.FindName("Vectors");
        var vectorStatus=(TextBlock)content.FindName("VectorStatus");
        var projects=(ComboBox)content.FindName("VectorProjects");
        Check(projects.Items.Count>0,"settings project list");
        projects.SelectedIndex=0;
        int before=Read<int>("project");
        Click(vectors);
        await Wait(()=>vectorStatus.Text.Contains("갱신 완료"),"settings vectors");
        Check(Read<int>("project")==before,"chat unchanged");
        Console.WriteLine("settings vectors OK");
        await Backups(settings,content);
        settings.Close();
        await (Task)warm.Invoke(bubble,null);
        Check(Read<StackPanel>("setup")==null && Read<TextBlock>("status").Text=="준비 완료","choice kept");
        Console.WriteLine("first run choose / change in settings OK");
    }

    // 백업하고 모델을 바꾼 뒤 복원하면 그 시점의 선택으로 돌아가는지 버튼으로 확인한다.
    static async Task Backups(Window settings,FrameworkElement content) {
        bool reloaded=false;
        settings.GetType().GetField("Restored").SetValue(settings,(Action)(()=>reloaded=true));
        var status=(TextBlock)content.FindName("BackupStatus");
        var list=(ComboBox)content.FindName("Backups");
        var models=(ComboBox)content.FindName("Models");
        var ask=(Border)content.FindName("RestoreAsk");
        Check(((Border)content.FindName("BackupCard")).Visibility==Visibility.Visible && status.Text.Contains("아직 백업"),"no backups");
        Click((Button)content.FindName("SaveBackup"));
        await Wait(()=>status.Text.Contains("백업했습니다"),"backup saved");
        Check(list.Items.Count==1 && list.SelectedItem.ToString().Contains("직접 만든 백업"),"backup listed");
        await Wait(()=>models.IsEnabled,"before change");
        models.SelectedItem="b:1";
        await Wait(()=>!models.IsEnabled,"changing");
        await Wait(()=>models.IsEnabled && (string)models.SelectedItem=="b:1","changed");
        Click((Button)content.FindName("Restore"));
        Check(ask.Visibility==Visibility.Visible,"restore asks");
        Click((Button)content.FindName("RestoreNo"));
        Check(ask.Visibility==Visibility.Collapsed && !reloaded,"restore cancelled");
        Click((Button)content.FindName("Restore"));
        Click((Button)content.FindName("RestoreYes"));
        await Wait(()=>reloaded && models.IsEnabled && (string)models.SelectedItem=="a:1","restored");
        Check(status.Text.Contains("복원했습니다") && list.Items.Count==2,"restore kept current");
        var checks=(StackPanel)content.FindName("Checks");
        Click((Button)content.FindName("TryModel"));
        await Wait(()=>checks.Children.OfType<DockPanel>().Any(x=>((TextBlock)x.Children[1]).Text=="모델 실행" && ((TextBlock)x.Children[0]).Text=="정상"),"model run");
        Console.WriteLine("backup / cancel / restore / model check OK");
    }

    static async Task Flow() {
        Check(PetRequest.Parse("눈에 대한 글을 txt 파일로 작성해줘")=="create \"눈.txt\" 눈에 대한 글을 작성","topic");
        Check(PetRequest.Parse("눈에 대한 글을 docs/winter.txt로 써줘")=="create \"docs/winter.txt\" 눈에 대한 글을 작성","named");
        Check(PetRequest.Parse("눈에 대한 글을 txt 파일로 작성하는 방법 알려줘")==null,"how to write");
        Check(PetRequest.Parse("함수 만들어줘")==null,"normal");
        Check(PetRequest.Parse("작업.txt 만드는 방법 알려줘")==null,"howto");
        Check(PetRequest.Parse("폴더 만들어줘")=="","ambiguous");
        Check(PetRequest.Parse("docs/회의 폴더 만들어줘")=="mkdir \"docs/회의\"","folder");
        Check(PetRequest.Parse("src/hello.py 만들어줘. 인사 함수")=="create \"src/hello.py\" 인사 함수","prompt");
        Check(PetRequest.Parse("sample.txt 2번째 줄만 수정해줘")=="pet-edit \"sample.txt\" 2 2 만 수정해줘","single line");
        Check(PetRequest.Parse("\"회의 자료/a.txt\" 2~4줄 변경해줘")=="pet-edit \"회의 자료/a.txt\" 2 4 변경해줘","range");
        Check(PetRequest.Parse("a.txt 1줄 b.txt 2줄 삭제해줘")=="","multiple files");
        Check(PetRequest.Parse("sample.txt 2줄을 설명해줘")==null,"question");
        var target=Path.GetFullPath("project/회의 자료/a.txt");
        var app=Application.Current;
        var owner=new Window();
        var type=typeof(PetRequest).Assembly.GetType("Bubble");
        bubble=(Window)Activator.CreateInstance(type,owner);
        Field("project").SetValue(bubble,Int32.Parse(File.ReadAllText("project.id")));
        Field("loaded").SetValue(bubble,true);
        bubble.ShowActivated=false; bubble.Opacity=0; bubble.Show(); bubble.Hide();
        var messages=Read<StackPanel>("messages");
        for(int i=0;i<3;i++) {
            if(i<2) {
                Read<TextBox>("input").Text="\"회의 자료/a.txt\" 만들어줘";
                Click(Read<Button>("send"));
            } else Click(messages.Children.OfType<Button>().Last(b=>b.Content.ToString().StartsWith("되돌리기")));
            await Wait(()=>Read<StackPanel>("buttons")!=null,"plan");
            Check(File.Exists(target)==(i==2),"before plan");
            Click((Button)Read<StackPanel>("buttons").Children[1]);
            await Wait(()=>Read<StackPanel>("buttons")!=null,"review");
            var open=(Button)Read<StackPanel>("buttons").Children[1];
            Check((string)open.Content=="전체 내용 검토","review button");
            Click(open);
            var dialog=Read<Window>("review");
            Check(File.Exists(target)==(i==2),"before approve");
            if(i==0) dialog.Close();
            else Click((Button)((Grid)dialog.Content).FindName("Accept"));
            await Wait(()=>!Read<bool>("busy"),"finish");
            Check(File.Exists(target)==(i==1),"after action "+i);
            Console.WriteLine("step "+i+" OK");
        }
        Check(!Directory.Exists("project/회의 자료"),"undo folder");
        target=Path.GetFullPath("project/sample.txt");
        string original="first\r\ncount = 731\r\nlast\r\n";
        string changed=original.Replace("731","732");
        File.WriteAllText(target,original);
        for(int step=0;step<3;step++) {
            if(step<2) {
                Read<TextBox>("input").Text="sample.txt 2줄을 count = 732로 수정해줘";
                Click(Read<Button>("send"));
            } else Click(messages.Children.OfType<Button>().Last(b=>b.Content.ToString().StartsWith("되돌리기")));
            await Wait(()=>Read<StackPanel>("buttons")!=null,"edit plan");
            Click((Button)Read<StackPanel>("buttons").Children[1]);
            await Wait(()=>Read<StackPanel>("buttons")!=null,"edit diff");
            Click((Button)Read<StackPanel>("buttons").Children[1]);
            var window=Read<Window>("review");
            var grid=(Grid)window.Content;
            Check(((Grid)grid.FindName("Compare")).Visibility==Visibility.Visible,"comparison");
            var before=((TextBox)grid.FindName("Before")).Text.Trim();
            var after=((TextBox)grid.FindName("After")).Text.Trim();
            Check(before=="2  count = "+(step==2 ? "732":"731"),"old line");
            Check(after=="2  count = "+(step==2 ? "731":"732"),"new line");
            Check(File.ReadAllText(target)==(step==2 ? changed:original),"pending");
            if(step==0) Click((Button)grid.FindName("Reject"));
            else Click((Button)grid.FindName("Accept"));
            await Wait(()=>!Read<bool>("busy"),"edit finish");
            Check(File.ReadAllText(target)==(step==1 ? changed:original),"edit result");
            if(step==1) await VerifySaved(messages);
            Console.WriteLine("edit "+step+" OK");
        }
        await VerifyReader(messages);
        await Locate();
        await AddFolder(messages);
        await FirstRun(messages);
        await Records();
    }
    // 기억 관리 창에서 기억을 추가하고, 이전 대화를 이어 열고, 확인한 뒤에만 지우는지 검사한다.
    static async Task Records() {
        var type=typeof(PetRequest).Assembly.GetType("PetRecords");
        Task opened=null;
        Action changed=()=>bubble.GetType().GetMethod("Reload").Invoke(bubble,null);
        Action<int,string> open=(id,room)=>opened=(Task)bubble.GetType().GetMethod("Continue").Invoke(bubble,new object[]{id,room});
        var window=(Window)Activator.CreateInstance(type,changed,open);
        window.ShowActivated=false;
        window.Show();
        var view=(Grid)window.Content;
        Func<string,Button> button=name=>(Button)view.FindName(name);
        Func<string,ListBox> list=name=>(ListBox)view.FindName(name);
        var result=(TextBlock)view.FindName("Result");
        var confirm=(Border)view.FindName("Confirm");
        var tabs=(TabControl)view.FindName("Tabs");
        await Wait(()=>list("Chats").Items.Count>0 && result.Text=="","records loaded");
        Check(!button("DropChat").IsEnabled && !button("Open").IsEnabled,"nothing selected");
        Capture(view,"records-chat.png");

        tabs.SelectedIndex=1;
        ((TextBox)view.FindName("Note")).Text="답변은 짧게";
        Click(button("Add"));
        await Wait(()=>list("Memories").Items.Count==1 && result.Text.StartsWith("기억했습니다"),"memory added");
        Check(((TextBox)view.FindName("Note")).Text=="","note cleared");
        list("Memories").SelectedIndex=0;
        Click(button("DropMemory"));
        Check(confirm.Visibility==Visibility.Visible,"memory confirm");
        Capture(view,"records-memory.png");
        Click(button("No"));
        Check(confirm.Visibility==Visibility.Collapsed && list("Memories").Items.Count==1,"memory kept");
        Click(button("DropMemory"));
        Click(button("Yes"));
        await Wait(()=>list("Memories").Items.Count==0 && result.Text=="지웠습니다.","memory erased");

        tabs.SelectedIndex=0;
        int count=list("Chats").Items.Count;
        list("Chats").SelectedIndex=0;
        dynamic chat=((ListBoxItem)list("Chats").SelectedItem).Tag;
        string title=chat.title;
        // 검사용 캐릭터 창은 표시되지 않으므로 말풍선을 먼저 띄운다.
        bubble.Show();
        int owner=chat.project_id;
        Click(button("Open"));
        await opened;
        Check(bubble.IsVisible,"bubble shown");
        await Wait(()=>!Read<bool>("loading"),"continued");
        Check(Read<string>("room")==title && Read<int>("project")==owner && Read<StackPanel>("messages").Children.OfType<Border>().Any(),"chat continued ");
        Click(button("DropChat"));
        Click(button("Yes"));
        await Wait(()=>list("Chats").Items.Count==count-1 && result.Text=="지웠습니다.","chat erased");
        await Wait(()=>!Read<bool>("loading") && !Read<StackPanel>("messages").Children.OfType<Border>().Any(),"bubble cleared");

        tabs.SelectedIndex=2;
        var folder=list("Folders").Items.Cast<ListBoxItem>().Single(x=>((dynamic)x.Tag).name=="추가 폴더");
        await (Task)bubble.GetType().GetMethod("Continue").Invoke(bubble,new object[]{(int)((dynamic)folder.Tag).id,title});
        await Wait(()=>!Read<bool>("loading"),"folder selected");
        list("Folders").SelectedItem=folder;
        Click(button("DropProject"));
        Capture(view,"records-project.png");
        Click(button("Yes"));
        await Wait(()=>result.Text=="목록에서 뺐습니다.","project removed");
        await Wait(()=>!Read<bool>("loading") && Read<int>("project")==0 && Read<ComboBox>("projects").SelectedIndex==0,"general chat");
        Check(File.Exists("추가 폴더/note.txt"),"files untouched");
        window.Close();
        Console.WriteLine("records add / continue / erase / remove project OK");
    }

    // 확인용으로 화면을 그림 파일에 저장한다. 경로를 지정한 경우에만 동작한다.
    static void Capture(FrameworkElement view,string name) {
        string folder=Environment.GetEnvironmentVariable("PET_CAPTURE");
        if(folder==null) return;
        view.UpdateLayout();
        var image=new System.Windows.Media.Imaging.RenderTargetBitmap((int)view.ActualWidth,(int)view.ActualHeight,96,96,System.Windows.Media.PixelFormats.Pbgra32);
        image.Render(view);
        var encoder=new System.Windows.Media.Imaging.PngBitmapEncoder();
        encoder.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(image));
        using(var file=File.Create(Path.Combine(folder,name))) encoder.Save(file);
    }

    [STAThread]
    static int Main() {
        var app=new Application {ShutdownMode=ShutdownMode.OnExplicitShutdown};
        app.Startup+=async(s,e)=>{
            try { await Flow(); app.Shutdown(0); }
            catch(Exception ex) { Console.Error.WriteLine(ex); app.Shutdown(1); }
        };
        return app.Run();
    }
}