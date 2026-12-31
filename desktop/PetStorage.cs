using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using Forms=System.Windows.Forms;

// 내장 엔진을 정지할 때와 모델 경로를 전환할 때 같은 잠금을 사용한다.
static partial class PetOllama {
    // 확인이 끝나지 않은 새 모델 폴더
    static string pending;

    // 사용자가 고른 모델 폴더를 적어 두는 파일
    static string Location { get { return PetPaths.File("aipet-model-location.txt"); } }

    // 기본 위치가 아닌 모델 폴더를 쓰는지 알려준다.
    public static bool CustomStorage { get { return File.Exists(Location); } }

    // 지금 설정된 모델 폴더를 돌려준다.
    static string Configured() {
        return CustomStorage ? File.ReadAllText(Location).Trim() : PetPaths.File("models");
    }

    // 연결이 끊긴 드라이브나 같은 이름의 다른 폴더를 새 저장소로 사용하지 않는다.
    static bool Valid(string path) {
        var name=Path.GetFileName(path);
        string marker=Path.Combine(path,".aipet-store");
        return Path.IsPathRooted(path) && name!=null && RegexName(name) && File.Exists(marker)
            && (File.GetAttributes(path)&FileAttributes.ReparsePoint)==0 && File.ReadAllText(marker)==name;
    }

    // AIPet이 만든 모델 폴더 이름인지 확인한다.
    static bool RegexName(string name) {
        return System.Text.RegularExpressions.Regex.IsMatch(name,@"^AIPet-models-[0-9a-f]{32}$");
    }

    // 새 모델을 불러온 뒤에만 설정 파일을 교체한다.
    static void SaveLocation(string path) {
        string tmp=Location+"."+Guid.NewGuid().ToString("N");
        try {
            File.WriteAllText(tmp,path);
            if(File.Exists(Location)) File.Replace(tmp,Location,null);
            else File.Move(tmp,Location);
        } finally { if(File.Exists(tmp)) File.Delete(tmp); }
    }

    // 모델 폴더 전환, 초기화와 삭제를 처리한다. 실패하면 이전 위치로 돌아간다.
    public static string Manage(string op,string parent,string model,PetSetupInfo info) {
        lock(gate) {
            if(!PetPaths.Packaged || closed) throw new InvalidOperationException("설치판 또는 포터블판에서 사용하세요.");
            if(op=="reset") {
                End();
                File.Delete(Location);
                mode=""; port=0;
                Resolve();
                return "기본 위치로 돌아갔습니다. 이전 모델 폴더는 유지했습니다.";
            }
            if(op!="new" && !info.own) throw new InvalidOperationException("내장 엔진에서만 사용할 수 있습니다.");
            if((mode=="own")!=info.own || (info.own && (!String.Equals(info.storage,Models,StringComparison.OrdinalIgnoreCase) || !Directory.Exists(Models) ||
                (CustomStorage && !Valid(Models)) || engine==null || engine.HasExited)))
                throw new InvalidOperationException("엔진 상태가 변경됐습니다. 다시 검사하세요.");
            if(op=="delete")
                return PetEngine.Call(new { action="model_storage",op,model,selected=info.model }).content;
            bool moving=op=="copy" || op=="new";
            var expected=info.own ? info.inventory.Select(x=>x.name).ToArray() : new string[0];
            End();
            bool committed=false;
            try {
                var reply=PetEngine.Call(new { action="model_storage",op,parent,model });
                if(!moving) return reply.content;
                pending=reply.content;
                if(!Valid(pending)) throw new InvalidOperationException("새 모델 폴더를 확인할 수 없습니다.");
                Launch();
                if(mode!="own") throw new InvalidOperationException("새 위치에서 내장 엔진을 시작할 수 없습니다.");
                PetEngine.Call(new { action="model_storage",op="verify",names=expected });
                SaveLocation(pending);
                committed=true;
                return "저장 위치를 변경했습니다.\n"+pending+(info.own ?
                    "\n\n기존 폴더는 보존했습니다. 새 위치에서 대화를 확인한 뒤 이전 복사본을 정리하세요.\n"+info.storage :
                    "\n기존 Ollama는 그대로 유지됩니다. 사용할 모델을 받아 주세요.");
            } catch(Exception ex) {
                if(moving && pending!=null && !committed)
                    throw new InvalidOperationException("이전 경로를 유지합니다. 사용하지 않는 복사본을 확인하세요.\n"+pending+"\n"+ex.Message);
                throw;
            } finally {
                pending=null;
                if(!committed) {
                    End();
                    mode=""; port=0;
                    Resolve();
                }
            }
        }
    }
}

sealed partial class PetSettings {
    public static bool Managing { get; private set; }
    public Func<bool> AllowStorage;

    public Func<int> CurrentProject;
    ComboBox vectorProjects;
    Button vectors;
    TextBlock vectorStatus;
    PetEngine indexing;
    bool vectorReady;

    void BindVectors() {
        vectorProjects=(ComboBox)view.FindName("VectorProjects");
        vectors=(Button)view.FindName("Vectors");
        vectorStatus=(TextBlock)view.FindName("VectorStatus");
        vectorProjects.SelectionChanged+=(s,e)=>VectorHint();
        vectors.Click+=async (s,e)=>await UpdateVectors();
    }

    void VectorHint() {
        var item=vectorProjects.SelectedItem as PetProject;
        vectors.IsEnabled=vectorReady && item!=null;
        vectorStatus.Text=!vectorReady ? "먼저 위에서 검색용 모델을 받으세요." :
            vectorProjects.Items.Count==0 ? "말풍선의 + 버튼으로 프로젝트를 먼저 등록하세요." :
            item==null ? "갱신할 프로젝트를 선택하세요." : "갱신 대상 · "+item.name+" (#"+item.id+")";
    }

    // 채팅방은 그대로 두고 설정에서만 갱신 대상을 선택한다.
    async Task RefreshVectors(PetSetupInfo info) {
        var selected=vectorProjects.SelectedItem as PetProject;
        int id=selected!=null ? selected.id : CurrentProject==null ? 0 : CurrentProject();
        vectorReady=info!=null && info.vectorReady;
        try {
            var rows=await Task.Run(()=>PetEngine.Call(new { action="projects" }).projects ?? new PetProject[0]);
            vectorProjects.ItemsSource=rows;
            vectorProjects.SelectedItem=rows.FirstOrDefault(p=>p.id==id) ?? (rows.Length==1 ? rows[0] : null);
            VectorHint();
        } catch(Exception) {
            vectors.IsEnabled=false;
            vectorStatus.Text="프로젝트 목록을 읽지 못했습니다. 다시 검사하세요.";
        }
    }

    // 선택한 프로젝트의 벡터를 갱신한다. 진행 중에 누르면 중지한다.
    async Task UpdateVectors() {
        if(indexing!=null) {
            vectors.IsEnabled=false;
            vectorStatus.Text="갱신을 중지하는 중…";
            await indexing.Cancel(10000);
            return;
        }
        var item=vectorProjects.SelectedItem as PetProject;
        if(item==null || !vectorReady) return;
        if(busy || Managing || PetSetup.Downloading || (AllowStorage!=null && !AllowStorage())) {
            vectorStatus.Text="현재 작업이 끝난 후 다시 시도하세요."; return;
        }
        Managing=true;
        models.IsEnabled=again.IsEnabled=vectorProjects.IsEnabled=setup.IsEnabled=false;
        vectors.Content="중지";
        var worker=indexing=new PetEngine();
        string message="갱신을 중단했습니다. 처리한 조각은 유지됩니다.";
        vectorStatus.Text=item.name+" · 변경된 파일 확인 중…";
        try {
            await worker.Run(new { action="vectors",project_id=item.id },x=>{
                if(x.type=="INDEX_PROGRESS") vectorStatus.Text=item.name+" · "+x.done+" / "+x.total+"개 처리";
                else if(x.type=="COMPLETED") message=item.name+" · 갱신 완료 · 새로 처리한 조각 "+x.done+"개";
                else if(x.type=="ERROR") message=Bubble.Detail(x);
            });
        } catch(Exception ex) { if(!worker.Forced) message=Bubble.Reason(ex); }
        finally {
            indexing=null;
            Managing=false;
            again.IsEnabled=vectorProjects.IsEnabled=setup.IsEnabled=vectors.IsEnabled=true;
            models.IsEnabled=models.Items.Count>0;
            vectors.Content="벡터 갱신";
            vectorStatus.Text=message;
        }
    }

    // 기존 Ollama에는 내장 전용 저장소 생성만 노출한다.
    void Storage(PetSetupInfo info) {
        var panel=(StackPanel)view.FindName("Storage");
        panel.Children.Clear();
        if(!PetPaths.Packaged || info==null) return;
        var line=new WrapPanel();
        panel.Children.Add(line);
        if(info.inventory!=null) {
            var move=new Button { Content=info.own ? "저장 위치 변경" : "내장 모델 폴더 선택" };
            move.Click+=async (s,e)=>{
                using(var picker=new Forms.FolderBrowserDialog { Description="선택한 폴더 아래에 새 AIPet 전용 모델 폴더를 만듭니다." }) {
                    if(picker.ShowDialog()!=Forms.DialogResult.OK) return;
                    await Manage(info,info.own ? "copy" : "new",picker.SelectedPath,null,
                        (info.own ? "기존 모델을 복사하고 검증 후 저장 위치를 변경할까요? 원본은 유지합니다." :
                         "기존 Ollama에서 독립된 내장 엔진으로 전환할까요? 대화 모델을 따로 받아야 합니다.")+"\n"+picker.SelectedPath);
                }
            };
            line.Children.Add(move);
        }
        if(PetOllama.CustomStorage) {
            var reset=new Button { Content="기본 위치로" };
            reset.Click+=async (s,e)=>await Manage(info,"reset",null,null,"저장 위치 설정을 초기화할까요? 다른 드라이브의 모델은 지우지 않습니다.");
            line.Children.Add(reset);
        }
        if(!info.own || info.inventory==null) return;
        var clean=new Button { Content="미완료 파일 정리" };
        clean.Click+=async (s,e)=>await Manage(info,"clean",null,null,"내장 엔진의 중단된 다운로드 조각을 모두 삭제할까요? 이어받을 수 없게 됩니다.");
        line.Children.Add(clean);
        foreach(var item in info.inventory.Where(x=>x.managed)) {
            var row=new WrapPanel { Margin=new Thickness(0,5,0,0) };
            row.Children.Add(new TextBlock { Text=item.name+"  ",VerticalAlignment=VerticalAlignment.Center });
            var check=new Button { Content="검사·복구" };
            check.Click+=async (s,e)=>await Manage(info,"check",null,item.name,
                item.name+"\n손상된 조각을 격리하고 필요할 때 인터넷에서 다시 받을까요? 데이터 요금이 발생할 수 있습니다.");
            var remove=new Button { Content="삭제" };
            remove.Click+=async (s,e)=>await Manage(info,"delete",null,item.name,
                item.name+(item.name==info.model ? "\n현재 대화 모델입니다. 삭제 후 대화하려면 모델을 다시 선택하거나 받아야 합니다." : "")+"\n내장 엔진에서 이 모델을 삭제할까요? 다시 사용하려면 다운로드가 필요합니다.");
            row.Children.Add(check);
            row.Children.Add(remove);
            panel.Children.Add(row);
        }
    }

    // 작업 중에는 다른 다운로드와 종료를 막고 결과에 맞게 목록을 다시 읽는다.
    async Task Manage(PetSetupInfo info,string op,string parent,string model,string question) {
        if(busy || Managing || PetSetup.Downloading || (AllowStorage!=null && !AllowStorage())) {
            result.Text="진행 중인 작업을 먼저 마치세요."; return;
        }
        if(MessageBox.Show(this,question,"모델 관리",MessageBoxButton.YesNo,
            MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
        if(busy || Managing || PetSetup.Downloading || (AllowStorage!=null && !AllowStorage())) return;
        Managing=true;
        view.IsEnabled=false;
        result.Text="모델 관리 중…";
        string message;
        try {
            message=await Task.Run(()=>PetOllama.Manage(op,parent,model,info));
            if(op=="check" && message=="복구 필요") {
                bool done=false;
                var worker=new PetEngine();
                await worker.Run(new { action="pull",model },x=>{
                    if(x.type=="PULL_PROGRESS") result.Text="복구 "+x.done*100/Math.Max(1,x.total)+"%";
                    if(x.type=="COMPLETED") done=true;
                });
                if(!done) throw new InvalidOperationException("복구가 중단됐습니다. 인터넷 연결과 저장 공간을 확인하고 다시 시도하세요.");
                message=await Task.Run(()=>PetOllama.Manage("check",null,model,info));
                if(message=="복구 필요") message="복구 후에도 손상이 확인됩니다.";
            }
        } catch(Exception ex) { message=ex.Message; }
        finally { Managing=false; view.IsEnabled=true; }
        PetSetup.Announce();
        MessageBox.Show(this,message,"모델 관리");
    }
}
