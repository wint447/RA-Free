using System;
using System.Drawing;
using System.Windows.Forms;

// 실제 저장할 경로와 비교 결과를 보여주고 명시적으로 승인할 때만 OK를 반환한다.
sealed class EditConfirm : Form {
    readonly CheckBox verify=new CheckBox { AutoSize=true, Margin=new Padding(4,10,14,0) };
    public bool VerifyAfter { get { return verify.Checked; } }

    public EditConfirm(long id, Reply review, bool restore=false, bool agent=false) {
        bool creating=agent && id==0;
        bool group=agent && id<0;
        Text=group ? (id==-1 ? "작업 복원 검토" : "여러 파일 변경 검토") : creating ? "새 파일 또는 폴더 생성 확인" : "변경안 #"+id+(restore ? "  ·  원본 복원 확인" : "  ·  파일 저장 확인");
        StartPosition=FormStartPosition.CenterParent;
        MinimizeBox=false;
        ShowInTaskbar=false;
        Font=new Font("Malgun Gothic",10);
        MinimumSize=new Size(640,420);
        ClientSize=new Size(830,560);
        BackColor=Color.White;
        Padding=new Padding(16);
        var layout=new TableLayoutPanel { Dock=DockStyle.Fill, ColumnCount=1, RowCount=5 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        foreach (int size in new[]{34,40,0,38,54})
            layout.RowStyles.Add(size==0 ? new RowStyle(SizeType.Percent,100) : new RowStyle(SizeType.Absolute,size));
        Controls.Add(layout);
        layout.Controls.Add(new Label { Text=(restore ? "복원 대상   ·   " : "저장 대상   ·   ")+review.encoding+"   ·   빨강은 삭제, 초록은 추가", Dock=DockStyle.Fill });
        layout.Controls.Add(new TextBox { ReadOnly=true, Text=review.target, Dock=DockStyle.Fill, BackColor=Color.White });
        var view=new RichTextBox { ReadOnly=true, DetectUrls=false, WordWrap=false, Dock=DockStyle.Fill,
            Font=new Font("Consolas",11), BackColor=Color.FromArgb(248,250,252), BorderStyle=BorderStyle.FixedSingle };
        foreach (string line in review.diff.Split('\n')) {
            view.SelectionColor=line.StartsWith("+") ? Color.DarkGreen : line.StartsWith("-") ? Color.Firebrick : Color.DarkSlateGray;
            view.AppendText(line+"\n");
        }
        view.Select(0,0);
        view.ScrollToCaret();
        layout.Controls.Add(view);
        verify.Text=(restore ? "복원" : "저장")+" 후 unittest 실행 승인 창 열기";
        if (agent) { verify.Text=group && id==-1 ? "변경 이후 수정된 파일은 복원할 수 없습니다." : creating ? "생성 후 경로와 내용을 확인합니다." : "저장 후 검증 실행은 별도로 승인합니다."; verify.Enabled=false; }
        layout.Controls.Add(verify);
        var bar=new FlowLayoutPanel { FlowDirection=FlowDirection.RightToLeft, Dock=DockStyle.Fill, Padding=new Padding(0,8,0,0) };
        var save=new Button { Text=(restore || id==-1) ? "승인하고 복원" : "승인하고 저장", Width=150, Height=36, DialogResult=DialogResult.OK, BackColor=Color.FromArgb(28,102,76), ForeColor=Color.White, FlatStyle=FlatStyle.Flat };
        var cancel=new Button { Text="취소", Width=95, Height=36, DialogResult=DialogResult.Cancel };
        bar.Controls.Add(save);
        bar.Controls.Add(cancel);
        bar.Controls.Add(new Label { Text=creating ? "생성 취소는 /agent undo 작업번호" : restore ? "현재 파일도 백업합니다." : "원본을 백업한 뒤 교체합니다.", AutoSize=true, Margin=new Padding(4,10,14,0) });
        layout.Controls.Add(bar);
        CancelButton=cancel;
        ActiveControl=cancel;
    }
}
