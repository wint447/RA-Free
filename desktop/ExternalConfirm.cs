using System;
using System.Drawing;
using System.Windows.Forms;

// 외부 AI에 보낼 전체 내용과 예상 비용을 보여주고 전송 여부를 묻는다.
sealed class ExternalConfirm : Form {
    // 실수로 보내지 않도록 처음 선택과 Esc 키를 모두 취소로 둔다.
    public ExternalConfirm(Estimate item) {
        Text="외부 AI 전송 확인";
        StartPosition=FormStartPosition.CenterParent;
        Font=new Font("Malgun Gothic",10);
        ClientSize=new Size(680,560);
        MinimumSize=new Size(560,440);
        MinimizeBox=MaximizeBox=ShowInTaskbar=false;
        BackColor=Color.FromArgb(236,238,240);
        Padding=new Padding(16);
        var layout=new TableLayoutPanel { Dock=DockStyle.Fill, ColumnCount=1, RowCount=5 };
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        foreach (int height in new[]{30,item.budget==null ? 76 : 98,0,48,42})
            layout.RowStyles.Add(height==0 ? new RowStyle(SizeType.Percent,100) : new RowStyle(SizeType.Absolute,height));
        layout.Controls.Add(Line(item.model+" 모델로 인터넷을 통해 전송합니다.",Color.FromArgb(146,94,10),true),0,0);
        layout.Controls.Add(Line("보내는 내용   아래 전체 (기본 지침, 이 외부 대화방의 이전 대화 "+item.history+"회, 이번 질문)\n"
            +"보내지 않음   프로젝트 파일, 등록한 기억과 지침, 로컬 AI와 나눈 대화\n"
            +"예상 비용     "+Cost(item)
            +(item.budget==null ? "" : "\n이번 달 예산  $"+item.budget.limit.ToString("0.00")+" 중 "+Money(item.budget.committed)+" 사용·예약"),Color.FromArgb(45,50,56),false),0,1);
        layout.Controls.Add(new TextBox { Text=item.content.Replace("\r\n","\n").Replace("\n",Environment.NewLine), ReadOnly=true,
            Multiline=true, ScrollBars=ScrollBars.Vertical, Dock=DockStyle.Fill, TabStop=false,
            BackColor=Color.FromArgb(250,250,251), AccessibleName="전송할 내용" },0,2);
        layout.Controls.Add(Line(item.notice ?? "",Color.FromArgb(176,48,48),false),0,3);
        var bar=new FlowLayoutPanel { Dock=DockStyle.Fill, FlowDirection=FlowDirection.RightToLeft, Margin=Padding.Empty };
        var cancel=new Button { Text="취소", Width=96, Height=34, DialogResult=DialogResult.Cancel, TabIndex=0 };
        var send=new Button { Text="외부로 전송", Width=120, Height=34, DialogResult=DialogResult.OK, TabIndex=1 };
        foreach (var button in new[]{cancel,send}) {
            button.FlatStyle=FlatStyle.Flat;
            button.FlatAppearance.BorderSize=0;
            button.BackColor=button==send ? Color.FromArgb(92,101,112) : Color.FromArgb(217,220,224);
            button.ForeColor=button==send ? Color.White : Color.FromArgb(45,50,56);
        }
        bar.Controls.AddRange(new Control[]{cancel,send});
        layout.Controls.Add(bar,0,4);
        Controls.Add(layout);
        CancelButton=cancel;
        Shown+=(s,e)=>cancel.Focus();
    }

    // 여러 줄 안내 문구를 같은 모양으로 만든다.
    static Label Line(string text, Color color, bool bold) {
        var label=new Label { Text=text, Dock=DockStyle.Fill, ForeColor=color };
        if (bold) label.Font=new Font("Malgun Gothic",11,FontStyle.Bold);
        return label;
    }

    // 요금을 모르는 모델은 비용을 추측하지 않는다.
    static string Cost(Estimate item) {
        string tokens="입력 약 "+item.input_tokens.ToString("N0")+"토큰, 출력 최대 "+item.output_limit.ToString("N0")+"토큰";
        return (item.max_cost==null ? "요금 정보 없음" : "최대 약 "+Money(item.max_cost.Value))+"   ("+tokens+")";
    }

    // 작은 금액도 0으로 보이지 않게 소수점 넷째 자리까지 표시한다.
    internal static string Money(double value) { return value>0 && value<0.0001 ? "$0.0001 미만" : "$"+value.ToString("0.0000"); }
}
