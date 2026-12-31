import argparse
from ra_free.diagnostics import event, trace
import os
import sys
import sqlite3
from sqlalchemy.exc import SQLAlchemyError
from ra_free.engine import DB, chat
from ra_free.paths import ENV
from ra_free.engine import stream_chat
from contextlib import closing
from ra_free.providers import PROVIDERS, settings


# 시스템 환경 변수를 유지하면서 .env의 누락된 설정을 불러온다.
def load_env():
    path = ENV
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() and not line.lstrip().startswith("#"):
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


# 답변과 섞이지 않도록 참고한 파일과 줄 번호를 오류 출력에 표시한다.
def print_sources(sources):
    for number, item in enumerate(sources or [], 1):
        method = {"hybrid": "혼합", "vector": "의미", "file": "직접 읽음"}.get(item.get("method"), "키워드")
        print(f"참고 [{number}] {item['path']}:{item['start']}-{item['end']} ({method})", file=sys.stderr)


# 설치된 로컬 모델을 표시하거나 선택을 저장·해제한다.
def run_models(args):
    from ra_free import model_registry as registry
    try:
        if args.use_model:
            print("선택한 모델", registry.select(DB, args.use_model))
        elif args.reset_model:
            print("사용할 모델", registry.reset(DB) or "없음 (.env의 OLLAMA_MODEL 설정 필요)")
        else:
            data = registry.overview(DB)
            for row in data["models"]:
                mark = "*" if row["selected"] else " "
                size = f"{row['size'] / 1e9:.1f}GB" if row["size"] else "-"
                print(mark, row["name"], row["parameters"] or "-", size, row["reason"] or "")
            origin = {"saved": "저장한 선택", "env": ".env"}.get(data["source"], "미설정")
            print("현재 모델", data["selected"] or "없음", f"({origin})")
            if data["selected"] and not data["available"]:
                print("현재 모델을 사용할 수 없습니다. 설치 여부를 확인하세요.", file=sys.stderr)
        return 0
    except SQLAlchemyError:
        print("대화 저장소 오류", file=sys.stderr)
    except (LookupError, ValueError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
    return 1


# 외부로 보낼 내용과 예상 비용을 보여주고 직접 y를 입력한 경우에만 전송 직전 검사를 반환한다.
def confirm_external(args):
    from ra_free import external
    # 자동 실행에서는 사용자가 내용을 확인할 수 없으므로 전송하지 않는다.
    if not sys.stdin.isatty():
        raise ValueError("외부 AI 전송은 터미널에서 직접 확인해야 합니다. 전송하지 않았습니다.")
    item = external.preview(DB, args.provider, args.session, args.prompt, args.project_id)
    limit = "요금 정보 없음" if item["max_cost"] is None else f"최대 약 ${item['max_cost']:.4f}"
    print(f"[외부 AI 전송 확인] {item['model']}\n\n{item['content']}\n\n예상 비용 {limit}"
          f" (입력 약 {item['input_tokens']}토큰, 출력 최대 {item['output_limit']}토큰)", file=sys.stderr)
    if item["notice"]:
        print(item["notice"], file=sys.stderr)
    print("외부로 전송할까요? [y/N] ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() != "y":
        print("보내지 않았습니다.", file=sys.stderr)
        return None
    return external.verify(item["approval"], args.project_id)


# 외부 AI가 보고한 사용량과 추정 비용을 표시한다.
def print_usage(inputs, outputs, spent):
    print(f"입력 {inputs}토큰, 출력 {outputs}토큰, 추정 비용 "
          + ("확인 필요" if spent is None else f"${spent:.6f}"), file=sys.stderr)


# 확인을 받은 질문을 외부 AI에 한 번 전송하고 완성된 답변을 표시한다.
def run_external(args):
    from ra_free.pricing import cost
    check = confirm_external(args)
    if check is None:
        return
    stats = {}
    print(chat(args.provider, args.session, args.prompt, DB, project_id=args.project_id,
               check=check, stats=stats))
    tokens = stats.get("input_tokens"), stats.get("output_tokens")
    print_usage(*tokens, cost(args.provider, settings(args.provider)[0], *tokens))


# 첫 조각부터 터미널에 바로 표시하며 Ctrl+C로 스트림을 닫는다.
def run_stream(args):
    try:
        check = None
        if args.provider != "ollama":
            check = confirm_external(args)
            if check is None:
                return 0
        with closing(stream_chat(args.provider, args.session, args.prompt, DB,
                                 project_id=args.project_id, check=check)) as events:
            sources = []
            for item in events:
                sources = item.get("sources", sources)
                if item["type"] == "DELTA":
                    print(item["content"], end="", flush=True)
                elif item["type"] == "TOOL":
                    print(f"[도구] {item['label']}: {item['detail']}", file=sys.stderr)
                    if item.get("diff"):
                        print(item["diff"], file=sys.stderr)
                        print(f"[변경안 #{item['preview_id']}]", file=sys.stderr)
                elif item["type"] == "USAGE" and "cost" in item:
                    print()
                    print_usage(item["input_tokens"], item["output_tokens"], item["cost"])
                elif item["type"] == "ERROR":
                    print(f"\n오류 {item['code']} / {item['request_id']}", file=sys.stderr)
                    return 1
                elif item["type"] == "COMPLETED":
                    print()
                    print_sources(sources)
                    if item["finish_reason"] == "length":
                        print("출력 한도에 도달했습니다.", file=sys.stderr)
        return 0
    except LookupError:
        print("등록되지 않은 프로젝트입니다.", file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print("대화 저장소 오류", file=sys.stderr)
        return 1
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n생성을 중단했습니다.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    with trace("config"):
        load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--preload", action="store_true", help="Ollama 모델 미리 로딩")
    parser.add_argument("--stream", action="store_true", help="실시간 답변 출력 (ollama, gemini)")
    parser.add_argument("--provider", choices=PROVIDERS, default=os.getenv("RA_PROVIDER", "ollama"))
    parser.add_argument("--session", default="default")
    parser.add_argument("--project-id", type=int)
    parser.add_argument("--index", metavar="폴더", help="프로젝트 폴더를 등록하고 파일 색인")
    chooser = parser.add_mutually_exclusive_group()
    chooser.add_argument("--models", action="store_true", help="설치된 로컬 모델과 현재 선택 표시")
    chooser.add_argument("--use-model", metavar="모델", help="대화에 사용할 로컬 모델 저장")
    chooser.add_argument("--reset-model", action="store_true", help="저장한 선택을 지우고 .env 모델 사용")
    parser.add_argument("prompt", nargs="?")
    args = parser.parse_args()
    if args.models or args.use_model is not None or args.reset_model:
        if args.prompt or args.serve or args.stream or args.preload or args.index:
            parser.error("모델 관리 옵션은 단독으로 실행하세요.")
        if args.use_model is not None and not args.use_model.strip():
            parser.error("모델 이름을 입력하세요.")
        sys.exit(run_models(args))
    if args.index:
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
                settings(name, DB)
                print(name, "설정됨 (연결 미확인)")
            except ValueError as error:
                print(name, error)
            except SQLAlchemyError:
                parser.exit(1, "대화 저장소 오류\n")
    else:
        try:
            if args.provider != "ollama":
                run_external(args)
            else:
                sources = []
                print(chat(args.provider, args.session, args.prompt, project_id=args.project_id, sources=sources))
                print_sources(sources)
        except LookupError:
            parser.exit(1, "등록되지 않은 프로젝트입니다.\n")
        except SQLAlchemyError:
            parser.exit(1, "대화 저장소 오류\n")
        except (ValueError, RuntimeError, OSError, sqlite3.Error) as error:
            parser.exit(1, str(error) + "\n")
