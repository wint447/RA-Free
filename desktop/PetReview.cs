using System;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;

// 읽기 전용 전체 변경안을 표시한다. 승인 버튼을 누른 경우에만 동의로 처리한다.
sealed class PetReview : Window {
    public int Selection { get; private set; }
    public bool Accepted { get; private set; }

    // 줄 번호와 공백을 유지한다. 비교할 수 없는 형식은 원문으로 보여 주고 승인을 막는다.
    static bool Compare(Grid grid,string diff,bool undo) {
        string[] rows=(diff ?? "").Split('\n');
        if(rows.Length<4 || !rows[0].StartsWith("--- ") || !rows[1].StartsWith("+++ ")) return false;
        var range=Regex.Match(rows[2],@"^@@ -(\d+),(\d+) \+(\d+),(\d+) @@$");
        if(!range.Success) return false;
        int first=int.Parse(range.Groups[1].Value), oldCount=int.Parse(range.Groups[2].Value);
        int next=int.Parse(range.Groups[3].Value), newCount=int.Parse(range.Groups[4].Value);
        if(rows.Length!=3+oldCount+newCount) return false;
        var before=new StringBuilder();
        var after=new StringBuilder();
        for(int i=0;i<oldCount+newCount;i++) {
            bool old=i<oldCount;
            string row=rows[i+3];
            if(!row.StartsWith(old ? "-" : "+")) return false;
            (old ? before : after).AppendFormat("{0,4}  {1}\n",old ? first+i : next+i-oldCount,row.Substring(1));
        }
        ((TextBox)grid.FindName("Before")).Text=oldCount==0 ? "(빈 구간)" : before.ToString();
        ((TextBox)grid.FindName("After")).Text=newCount==0 ? "(선택한 줄 삭제)" : after.ToString();
        if(undo) ((TextBlock)grid.FindName("AfterTitle")).Text="복원할 내용";
        ((TextBox)grid.FindName("Diff")).Visibility=Visibility.Collapsed;
        ((Grid)grid.FindName("Compare")).Visibility=Visibility.Visible;
        return true;
    }

    public PetReview(PetPacket packet,bool undo,bool editing=false) {
        Title=undo ? "AIPet · 생성 되돌리기" : "AIPet · 생성 확인";
        Width=Math.Min(780,SystemParameters.WorkArea.Width);
        Height=Math.Min(570,SystemParameters.WorkArea.Height);
        WindowStartupLocation=WindowStartupLocation.CenterScreen;
        Grid grid;
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("Review.xaml"))
            grid=(Grid)XamlReader.Load(stream);
        Content=grid;
        ((TextBlock)grid.FindName("Summary")).Text=packet.encoding+(undo ? " · 아래 경로를 제거합니다" : " · 추가할 경로와 내용");
        ((TextBox)grid.FindName("Target")).Text=packet.target;
        ((TextBox)grid.FindName("Diff")).Text=packet.diff;
        var cancel=(Button)grid.FindName("Reject");
        var approve=(Button)grid.FindName("Accept");
        approve.Content=undo ? "승인하고 되돌리기" : "승인하고 생성";
        Selection=-1;
        if(packet.name=="TARGET") {
            Title="AIPet · 수정 위치 선택";
            ((TextBlock)grid.FindName("Summary")).Text=packet.message;
            ((TextBox)grid.FindName("Target")).Visibility=Visibility.Collapsed;
            ((StackPanel)grid.FindName("Candidates")).Visibility=Visibility.Visible;
            var locations=(ComboBox)grid.FindName("Locations");
            var reason=(TextBlock)grid.FindName("Reason");
            var excerpt=(TextBox)grid.FindName("Diff");
            approve.Content="이 구간으로 제안";
            approve.IsEnabled=false;
            foreach(var candidate in packet.candidates)
                locations.Items.Add(candidate.path+"   ·   "+candidate.start+"~"+candidate.end+"줄");
            locations.SelectionChanged+=(s,e)=>{
                Selection=locations.SelectedIndex;
                approve.IsEnabled=Selection>=0;
                if(Selection<0) return;
                var item=packet.candidates[Selection];
                reason.Text=item.path+"   ·   "+item.reason;
                excerpt.Text=item.excerpt;
                excerpt.ScrollToHome();
            };
            if(packet.candidates.Length==1) locations.SelectedIndex=0;
            else reason.Text="후보 "+packet.candidates.Length+"곳 중 하나를 선택해 원문을 확인하세요.";
        } else if(packet.type=="COMMAND_REVIEW") {
            Title="AIPet · 검증 실행 확인";
            ((TextBlock)grid.FindName("Summary")).Text="파일 저장과 별도로 실행을 승인하세요";
            ((TextBox)grid.FindName("Target")).Visibility=Visibility.Collapsed;
            var output=(TextBox)grid.FindName("Diff");
            output.Text=packet.message;
            output.TextWrapping=TextWrapping.Wrap;
            approve.Content="승인하고 실행";
        } else if(editing) {
            Title=undo ? "AIPet · 원본 복원" : "AIPet · 파일 수정";
            approve.Content=undo ? "승인하고 복원" : "승인하고 저장";
            approve.IsEnabled=Compare(grid,packet.diff,undo);
            var summary=(TextBlock)grid.FindName("Summary");
            summary.Text=approve.IsEnabled ? (undo ? "백업 원본으로 복원" : "변경 비교 · 원본 백업 후 저장 · "+packet.encoding)
                : "비교 내용을 확인할 수 없어 승인을 중단했습니다.";
            if(undo && approve.IsEnabled)
                ((TextBox)grid.FindName("Target")).Text=packet.target+"  ·  "+packet.diff.Split('\n')[0].Substring(4);
        }
        if(undo) approve.Background=System.Windows.Media.Brushes.Firebrick;
        approve.Click+=(s,e)=>{ Accepted=true; Close(); };
        cancel.Click+=(s,e)=>Close();
        PreviewKeyDown+=(s,e)=>{ if(e.Key==Key.Escape) { e.Handled=true; Close(); } };
        Loaded+=(s,e)=>cancel.Focus();
    }
}
