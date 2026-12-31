using System;
using System.Text.RegularExpressions;

// 사용자 입력에서 명시적인 단일 생성 요청만 골라낸다. 모델의 답변에는 적용하지 않는다.
public static class PetRequest {
    const string PathPart=@"(?:""(?<path>[^""\r\n]+)""|(?<path>[^\s""]+?))";
    const string Verb=@"(?:만들어\s*(?:줘|주세요)|생성\s*(?:해\s*(?:줘|주세요)|해주세요)?|만들기)";
    static readonly Regex Command=new Regex(@"^/agent\s+(?<kind>create|mkdir)\s+"+PathPart+@"(?:\s+(?<body>.+))?$",RegexOptions.Singleline);
    static readonly Regex Natural=new Regex(@"^"+PathPart+@"(?:\s*(?<kind>폴더|디렉토리|디렉터리|파일))?(?:을|를)?\s*"+Verb+@"(?:[.!]\s*|\s+|$)(?<body>.*)$",RegexOptions.Singleline);
    // 경로와 줄 범위는 모델이 제안하지 않고 사용자 입력에서만 가져온다.
    static readonly Regex Edit=new Regex(@"^(?:/agent\s+)?"+PathPart+@"(?:\s*파일)?(?:의|에서)?\s+(?<start>[0-9]{1,7})\s*(?:번\s*째\s*)?(?:줄\s*)?(?:(?:~|-|부터|에서)\s*(?<end>[0-9]{1,7})\s*(?:번\s*째\s*)?)?줄(?<body>.*)$",RegexOptions.Singleline);
    static readonly Regex Change=new Regex(@"(?:수정|변경|교체|바꿔|고쳐|삭제)(?:해)?\s*(?:줘|주세요|해줘|해주세요|해|하기|[.!]|$)");
    // 명시적인 수정 부탁만 탐색으로 보낸다. 방법·위치 질문은 일반 대화를 유지한다.
    static readonly Regex Locate=new Regex(@"(?:고쳐|바꿔|(?:수정|변경|교체|개선|해결|리팩터링|리팩토링)해)\s*(?:줘|주세요|주십시오)[.!?]*$");
    // 주제만 주어지면 단순한 이름을 제안한다. 실제 경로와 내용은 별도로 승인한다.
    static readonly Regex WriteText=new Regex(
        @"^(?<topic>.+?)\s+(?<file>(?:[^\s""<>|]+)?\.txt|txt|텍스트)(?:\s*파일)?(?:로|으로|에|을|를)?\s*(?:작성해|써|만들어|생성해|저장해)\s*(?:줘|주세요|주십시오)[.!?]*$",
        RegexOptions.IgnoreCase);
    static string TextGoal(Match match) {
        string topic=match.Groups["topic"].Value.Trim();
        string file=match.Groups["file"].Value;
        if(Regex.IsMatch(topic,@"(?i)\.txt\b|/run\b|[\r\n]")) return "";
        if(!file.EndsWith(".txt",StringComparison.OrdinalIgnoreCase) || file.Length==4) {
            var title=Regex.Match(topic,@"^(?<name>[가-힣a-zA-Z0-9_-]{1,40})(?:에\s*대(?:한|해|해서)|에\s*관한)");
            file=(title.Success ? title.Groups["name"].Value : "새 글")+".txt";
        }
        return "create \""+file+"\" "+topic+" 작성";
    }
    public const string Help="파일 하나를 지정하세요. 수정 예) src/hello.py 2줄을 hello로 변경해줘. 예) src/hello.py 만들어줘. 인사 함수 작성 또는 \"회의 자료\" 폴더 만들어줘";

    // null은 일반 채팅, 빈 문자열은 경로를 다시 물어볼 요청이다.
    public static string Parse(string question) {
        string text=question.Trim();
        var edit=Edit.Match(text);
        if(edit.Success && Change.IsMatch(edit.Groups["body"].Value)) {
            string name=edit.Groups["path"].Value;
            string bodyText=edit.Groups["body"].Value.Trim();
            if(!Regex.IsMatch(name,@"\.[a-zA-Z][a-zA-Z0-9]{0,9}$") || name.Contains(",") ||
                Regex.IsMatch(bodyText,@"[0-9]+\s*(번\s*째\s*)?줄|/run\b")) return "";
            int first=int.Parse(edit.Groups["start"].Value);
            int end=edit.Groups["end"].Success ? int.Parse(edit.Groups["end"].Value) : first;
            if(first<1 || end<first || end-first>=200) return "";
            return "pet-edit \""+name+"\" "+first+" "+end+" "+bodyText;
        }
        if(!edit.Success && Change.IsMatch(text) && Regex.IsMatch(text,@"\.\w+\s*.*[0-9]+\s*줄")) return "";
        if(!edit.Success && !text.StartsWith("/agent create ") && !text.StartsWith("/agent mkdir ") &&
            (Locate.IsMatch(text) || text.StartsWith("/fix "))) {
            if(Regex.IsMatch(text,@"\d+\s*(?:번째\s*)?줄|/run\b")) return "";
            return "pet-find "+(text.StartsWith("/fix ") ? text.Substring(5).Trim() : text);
        }
        var match=Command.Match(text);
        bool explicitCommand=match.Success;
        if(!explicitCommand) {
            if(Regex.IsMatch(text,@"^/agent\s+(create|mkdir)\b")) return "";
            if(Regex.IsMatch(text,@"만드는\s*방법|생성하는\s*(방법|법)|만들어\s*주는\s*(함수|코드)|생성\s*방법")) return null;
            var writing=WriteText.Match(text);
            if(writing.Success) return TextGoal(writing);
            match=Natural.Match(text);
            if(!match.Success) return Regex.IsMatch(text,@"(?:파일|폴더|디렉터리|\.\w+).*(?:"+Verb+@")") ? "" : null;
        }
        string path=match.Groups["path"].Value.Trim();
        string kind=match.Groups["kind"].Value;
        string body=match.Groups["body"].Value.Trim();
        bool folder=kind=="mkdir" || kind=="폴더" || kind.StartsWith("디렉");
        if(path.Length==0 || path.Contains(",") || Regex.IsMatch(path,@"^(파일|폴더|디렉토리|디렉터리)$")) return "";
        if(!folder && !Regex.IsMatch(path,@"\.[\w-]+$"))
            return !explicitCommand && kind=="" && !path.Contains(".") ? null : "";
        if(folder && body!="") return "";
        return (folder ? "mkdir " : "create ")+"\""+path+"\""+(body=="" ? "" : " "+body);
    }
}
