import argparse
from ra_free.diagnostics import event, trace
import os
import sys
import sqlite3
from sqlalchemy.exc import SQLAlchemyError
from ra_free.engine import ROOT, chat
from ra_free.engine import stream_chat
from contextlib import closing
from ra_free.providers import PROVIDERS, settings


# 시스템 환경 변수를 유지하면서 .env의 누락된 설정을 불러온다.
def load_env():
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() and not line.lstrip().startswith("#"):
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


# 답변과 섞이지 않도록 참고한 파일과 줄 번호를 오류 출력에 표시한다.
def print_sources(sources):
    for number, item in enumerate(sources or [], 1):
        method = {"hybrid": "혼합", "vector": "의미"}.get(item.get("method"), "키워드")
        print(f"참고 [{number}] {item['path']}:{item['start']}-{item['end']} ({method})", file=sys.stderr)


# 첫 조각부터 터미널에 바로 표시하며 Ctrl+C로 스트림을 닫는다.
def run_stream(args):
    try:
        with closing(stream_chat(args.provider, args.session, args.prompt,
                                 project_id=args.project_id)) as events:
            sources = []
            for item in events:
                sources = item.get("sources", sources)
                if item["type"] == "DELTA":
                    print(item["content"], end="", flush=True)
                elif item["type"] == "ERROR":
                    print(f"\n오류 {item['code']} / {item['request_id']}", file=sys.stderr)
                    return 1
                elif item["type"] == "COMPLETED":
                    print()
                    print_sources(sources)
                    if item["finish_reason"] == "length":
                        print("출력 한도에 도달했습니다.", file=sys.stderr)
        return 0
    except KeyboardInterrupt:
        print("\n생성을 중단했습니다.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    with trace("config"):
        load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--preload", action="store_true", help="Ollama 모델 미리 로딩")
    parser.add_argument("--stream", action="store_true", help="Ollama 실시간 답변 출력")
    parser.add_argument("--provider", choices=PROVIDERS, default=os.getenv("RA_PROVIDER", "ollama"))
    parser.add_argument("--session", default="default")
    parser.add_argument("--project-id", type=int)
    parser.add_argument("--index", metavar="폴더", help="프로젝트 폴더를 등록하고 파일 색인")
    parser.add_argument("prompt", nargs="?")
    args = parser.parse_args()
    if args.index:
        from ra_free.database import DB
        from ra_free.rag import index as rag
        try:
            key = rag.register(DB, os.path.abspath(args.index))
            print("project_id", key, rag.refresh(DB, key))
        except ValueError as exc:
            parser.exit(1, str(exc) + "\n")
        except (OSError, SQLAlchemyError):
            parser.exit(1, "색인하지 못했습니다. 오류 로그를 확인하세요.\n")
        sys.exit(0)
    if args.preload:
        from ra_free.ollama_config import preload
        from ra_free.database import DB
        try:
            print(preload(DB))
        except (ValueError, RuntimeError, SQLAlchemyError) as exc:
            parser.exit(1, "사전 로딩 실패. Ollama와 설정, 오류 로그를 확인하세요.\n")
        if not args.serve and args.prompt is None:
            sys.exit(0)
    if args.stream:
        if args.serve or not args.prompt:
            parser.error("--stream은 질문과 함께 단독 모드로 실행하세요.")
        sys.exit(run_stream(args))
    if args.serve:
        import uvicorn
        from ra_free.api import create_app
        event("server.start")
        try:
            uvicorn.run(create_app(), host="127.0.0.1", port=8000, access_log=False)
        except BaseException as exc:
            event("server.failed", code="SERVER_START", exc=exc)
            raise
        else:
            event("server.done")
    elif args.prompt is None:
        print("Python", sys.version.split()[0], "SQLite", sqlite3.sqlite_version)
        print("기본 제공자", args.provider)
        for name in PROVIDERS:
            try:
                settings(name)
                print(name, "설정됨 (연결 미확인)")
            except ValueError as error:
                print(name, error)
    else:
        try:
            sources = []
            print(chat(args.provider, args.session, args.prompt, project_id=args.project_id, sources=sources))
            print_sources(sources)
        except LookupError:
            parser.exit(1, "등록되지 않은 프로젝트입니다.\n")
        except SQLAlchemyError:
            parser.exit(1, "대화 저장소 오류\n")
        except (ValueError, RuntimeError, OSError, sqlite3.Error) as error:
            parser.exit(1, str(error) + "\n")
