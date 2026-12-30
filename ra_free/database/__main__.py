import argparse
from pathlib import Path
from . import DB, initialize, backup, backend

parser = argparse.ArgumentParser()
commands = parser.add_subparsers(required=True, dest="action")
commands.add_parser("init")
commands.add_parser("backup")
restore = commands.add_parser("restore")
restore.add_argument("source", type=Path)
restore.add_argument("target", type=Path)
args = parser.parse_args()
if args.action == "init":
    initialize()
    print("PostgreSQL public" if backend()=="postgresql" else DB)
elif args.action == "backup":
    print(backup())
else:
    if backend()=="postgresql":
        parser.error("PostgreSQL 복원은 별도 DB에서 pg_restore로 검증하세요.")
    print(backup(args.source, args.target))
