using System;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;

// 답변의 굵게, 코드, 제목과 목록만 서식으로 바꾼다. 나머지 기호는 원문대로 둔다.
static class PetMarkdown {
    static readonly Regex Inline=new Regex(@"`([^`\n]+)`|\*\*(?=\S)(.+?)(?<=\S)\*\*");
    static readonly Regex Heading=new Regex(@"^\s{0,3}#{1,6}\s+(.+?)\s*#*$");
    static readonly Regex Bullet=new Regex(@"^(\s*)[-*]\s+(.+)$");
    static readonly Regex Fence=new Regex(@"^\s*```");
    static readonly FontFamily Mono=new FontFamily("Consolas, Malgun Gothic");
    static readonly Brush Shade=Freeze("#D5DAE2"), Dark=Freeze("#1F2937"), Light=Freeze("#F3F4F6");

    // 여러 화면 요소가 함께 쓰는 고정 색상을 만든다.
    static Brush Freeze(string color) {
        var brush=(Brush)new BrushConverter().ConvertFromString(color);
        brush.Freeze();
        return brush;
    }

    // 서식이 있는 답변이면 선택 가능한 글상자를 만들고 일반 문장이면 null을 반환한다.
    public static RichTextBox Render(string text,double width) {
        var document=new FlowDocument { PagePadding=new Thickness(0),TextAlignment=TextAlignment.Left };
        var code=new StringBuilder();
        bool inside=false, styled=false;
        foreach(string line in text.Replace("\r\n","\n").Trim('\n').Split('\n')) {
            if(Fence.IsMatch(line)) {
                if(inside) AddCode(document,code);
                inside=!inside;
                styled=true;
                continue;
            }
            if(inside) { code.Append(line).Append('\n'); continue; }
            var block=new Paragraph { Margin=new Thickness(0,0,0,line.Trim().Length==0 ? 0 : 3) };
            var heading=Heading.Match(line);
            var bullet=Bullet.Match(line);
            if(heading.Success) {
                block.FontWeight=FontWeights.Bold;
                block.FontSize=14;
                block.Margin=new Thickness(0,4,0,4);
                AddText(block,heading.Groups[1].Value);
                styled=true;
            } else if(bullet.Success) {
                block.Margin=new Thickness(12+bullet.Groups[1].Length*4,0,0,3);
                block.TextIndent=-10;
                block.Inlines.Add(new Run("• "));
                AddText(block,bullet.Groups[2].Value);
                styled=true;
            } else if(AddText(block,line)) styled=true;
            document.Blocks.Add(block);
        }
        // 중지나 출력 한도로 닫히지 않은 코드도 빠뜨리지 않는다.
        if(inside) AddCode(document,code);
        if(!styled) return null;
        return new RichTextBox(document) {
            IsReadOnly=true,IsDocumentEnabled=false,BorderThickness=new Thickness(0),Background=Brushes.Transparent,
            Foreground=Dark,Padding=new Thickness(0),Width=width,FontFamily=new FontFamily("Malgun Gothic"),FontSize=13
        };
    }

    // 모아 둔 코드를 어두운 배경의 한 덩어리로 추가한다.
    static void AddCode(FlowDocument document,StringBuilder code) {
        document.Blocks.Add(new Paragraph(new Run(code.ToString().TrimEnd('\n'))) {
            FontFamily=Mono,FontSize=12,Background=Dark,Foreground=Light,Padding=new Thickness(8,6,8,6),Margin=new Thickness(0,3,0,6)
        });
        code.Clear();
    }

    // 한 줄의 굵게와 짧은 코드를 나누어 추가하고 서식이 있었는지 알려준다.
    static bool AddText(Paragraph block,string line) {
        int start=0;
        foreach(Match match in Inline.Matches(line)) {
            if(match.Index>start) block.Inlines.Add(new Run(line.Substring(start,match.Index-start)));
            block.Inlines.Add(match.Groups[1].Success ? new Run(match.Groups[1].Value) { FontFamily=Mono,Background=Shade }
                : new Run(match.Groups[2].Value) { FontWeight=FontWeights.Bold });
            start=match.Index+match.Length;
        }
        if(start<line.Length) block.Inlines.Add(new Run(line.Substring(start)));
        return start>0;
    }
}
