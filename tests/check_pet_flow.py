"""Windows에서 빌드된 AIPet의 말풍선 승인과 복원을 임시 작업 폴더에서 검사한다."""
from pathlib import Path
import tempfile, os, sys, subprocess, shutil
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from ra_free.rag.index import register, refresh
from ra_free.database import db_engine
fw=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319"
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    p=Path(d)
    (p/'project').mkdir()
    project=register(p/'test.db',str(p/'project'))
    (p/'project.id').write_text(str(project))
    (p/'project/example.py').write_text("def login_user():\n    pass\n",encoding="utf8")
    refresh(p/'test.db',project)
    db_engine(p/'test.db').dispose()
    shutil.copy(root/'AIPet.exe',p)
    (p/'.venv/Scripts').mkdir(parents=True)
    shutil.copy(sys.executable,p/'.venv/Scripts/python.exe')
    shutil.copy(root/'.venv/pyvenv.cfg',p/'.venv')
    # 로컬 모델 호출만 고정하고 실제 브리지와 수정·복원 경로를 실행한다.
    (p/"desktop_bridge.py").write_text("""
import sys,os
from pathlib import Path
sys.path.insert(0,os.environ['PET_TEST_ROOT'])
import desktop_bridge as b
b.load_env=lambda:None
b.ensure_ollama=lambda *a,**kw:None
def vectors(req,emit,token,db):
    assert req["project_id"]>0
    emit(dict(type="START"))
    emit(dict(type="INDEX_PROGRESS",done=1,total=1))
    emit(dict(type="COMPLETED",done=1))
b.update_vectors=vectors
b.registry.suggest=lambda *a,**kw:None
import ra_free.engine as engine, ra_free.model_registry as registry
# models.txt가 있으면 첫 실행처럼 그 안에 적힌 모델만 설치된 것으로 본다.
def installed(*a,**kw):
    file=Path.cwd()/'models.txt'
    names=file.read_text('utf8').split() if file.exists() else ['demo:latest']
    return [dict(name=n,size=1,context_length=8192,capabilities=['tools'],selectable='embedding' not in n,reason=None) for n in names]
registry.installed=installed
b.preload=lambda db:dict(model='demo')
def pull(db,name,report,cancel):
    import time
    for i in range(1,101 if (Path.cwd()/'slow').exists() else 4):
        cancel.check(); report(i*10**7,3*10**9); time.sleep(.05)
    (Path.cwd()/'models.txt').write_text(name,'utf8')
    return registry.select(db,name)
b.model_setup.pull=pull
# 모델 서버에 연결하지 않고 받을 용량을 고정한다.
b.model_setup.environment.remote_files=lambda name:{'sha256:demo':3*10**9}
if "--stream" not in sys.argv:
    import json
    try:
        reply=b.handle(json.loads(sys.stdin.buffer.read()),Path.cwd()/"test.db")
    except ValueError as exc:
        reply=dict(error=str(exc))
    print(json.dumps(reply))
    sys.exit(0)
def model(name,context,cancel,messages,tools):
    if any('login_user' in str(m) for m in messages) and not any('sample.txt' in str(m) for m in messages):
        yield 'DELTA',dict(content='Example\\n```python\\n    hello()\\n```\\n~~~sql\\nSELECT 1;\\n~~~')
        yield 'USAGE',dict(input_tokens=20,output_tokens=10,finish_reason='stop')
        return
    if any(t['function']['name']=='preview_edit' for t in tools) and messages[-1]['role']!='tool':
        args=dict(path='sample.txt',start_line=2,end_line=2,replacement='count = 732')
        yield 'TOOL_CALLS',dict(calls=[dict(function=dict(name='preview_edit',arguments=args))])
    yield 'DELTA',dict(content='ok')
    yield 'USAGE',dict(input_tokens=20,output_tokens=10,finish_reason='stop')
engine.stream=model
b.serve_stream(0,sys.stdout.buffer,Path.cwd()/'test.db')
""",encoding="utf8")
    shutil.copy(root/'tests/PetFlow.cs',p)
    env=dict(os.environ,PET_TEST_ROOT=str(root),PYTHONPATH=str(root/'.venv/Lib/site-packages'),OLLAMA_MODEL='demo',DB_BACKEND='sqlite',OLLAMA_MODELS=str(p/'models'))
    subprocess.run([str(fw/'csc.exe'),'/nologo','/codepage:65001','/r:AIPet.exe','/r:System.Xaml.dll','/r:Microsoft.CSharp.dll','/r:System.Core.dll',*['/r:'+str(fw/'WPF'/name) for name in ['PresentationCore.dll','PresentationFramework.dll','WindowsBase.dll']],'PetFlow.cs'],cwd=p,check=True)
    subprocess.run([str(p/'PetFlow.exe')],cwd=p,env=env,timeout=90,check=True)